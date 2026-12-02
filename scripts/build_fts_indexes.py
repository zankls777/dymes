#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""为 sub_list / usage_list 建立 FTS5 trigram 全文索引表，用于毫秒级子串模糊搜索。

根因背景：
  原始 routes.py 里 _FTS5_TABLES 已引用 sub_list_fts / usage_list_fts 两张虚拟表，
  但从未创建；FTS5 不存在时搜索回退到 INDEXED BY + LIKE '%xxx%'，前后通配让
  NOCASE 索引失效，百万行机械盘下被迫全表扫 → 8s 超时返回空页。

使用方式（在项目根目录执行）：
  python scripts/build_fts_indexes.py                        # 默认找 instance/app.db，幂等（已存在则跳过）
  python scripts/build_fts_indexes.py --rebuild              # 强制删除并重建
  python scripts/build_fts_indexes.py --table sub_list       # 只建 sub_list
  python scripts/build_fts_indexes.py --db /path/to/bom.db  # 指定数据库路径

安全说明：
  - 仅向 FTS5 虚拟表写入，不改主表 schema，不影响现有业务
  - 回填走分块 INSERT + 每块 commit，避免 WAL 爆内存
  - 结束后自动创建主表行级触发器，保证后续增删改同步到 FTS5
  - 执行前建议先备份数据库（脚本会提示）
"""
import os
import sys
import time
import sqlite3
import argparse

# 把项目根目录加入 sys.path，方便直接 python scripts/xxx.py 执行
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


# FTS5 表定义：虚拟表名、主表名、rowid 列、被索引的字段
# id 用 UNINDEXED（trigram 不对主键建索引，省空间且匹配结果不依赖 id）
_TABLES = [
    {
        'fts':    'sub_list_fts',
        'main':   'sub_list',
        'cols':   ['SubPno', 'EoKsc', 'VehicleType', 'SetCode', 'Circuit',
                   'Wire', 'WireCode', 'Color', 'SQ',
                   'Length_Cut', 'Length_Cut2',
                   'Tml1', 'Tml2', 'Rel1', 'Rel2',
                   'Seal1', 'Seal2', 'Remark1'],
        'active': 'deleted = 0 AND is_frozen = 0',  # 仅回填活跃行
    },
    {
        'fts':    'usage_list_fts',
        'main':   'usage_list',
        'cols':   ['SubPno', 'EoKsc', 'VehicleType',
                   'Comp_Kind', 'Detail_Kind', 'KscPno',
                   'Part_Name', 'Usage', 'Length'],
        'active': 'deleted = 0 AND is_frozen = 0',
    },
]


def _find_default_db():
    """按常见约定自动定位项目使用的 SQLite 文件。"""
    # 优先级：instance/app.db > instance/bom3.db > instance/*.db 中最大的那个
    cand1 = os.path.join(_ROOT, 'instance', 'app.db')
    if os.path.exists(cand1):
        return cand1
    cand2 = os.path.join(_ROOT, 'instance', 'bom3.db')
    if os.path.exists(cand2):
        return cand2
    inst = os.path.join(_ROOT, 'instance')
    if os.path.isdir(inst):
        dbs = [os.path.join(inst, f) for f in os.listdir(inst) if f.endswith('.db')]
        if dbs:
            dbs.sort(key=lambda p: os.path.getsize(p), reverse=True)
            return dbs[0]
    return None


def _ensure_wal_mode(con):
    """开启 WAL + 调 page_size / mmap，让大数据库回填更快。"""
    cur = con.execute('PRAGMA journal_mode=WAL')
    mode = cur.fetchone()[0]
    print(f"  journal_mode: {mode}")
    con.execute('PRAGMA synchronous=NORMAL')
    con.execute('PRAGMA page_size=4096')
    db_size = os.path.getsize(con.execute('PRAGMA database_list').fetchone()[2])
    con.execute(f'PRAGMA mmap_size={min(db_size, 3 * 1024 ** 3)}')


def _fts_exists(con, fts_name):
    """查询 sqlite_master 确认 FTS5 虚拟表是否已存在。"""
    row = con.execute(
        "SELECT type FROM sqlite_master WHERE type='table' AND name=?", (fts_name,)
    ).fetchone()
    return row is not None


def _drop_triggers(con, main_name):
    """清理旧触发器（重建前必须先删，否则会因为 FTS5 表被 DROP 而悬空）。"""
    rows = con.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE ?",
        (f'fts_{main_name}_%',)
    ).fetchall()
    for (name,) in rows:
        con.execute(f'DROP TRIGGER IF EXISTS "{name}"')


def _create_fts_table(con, fts_name, cols):
    """创建 FTS5 trigram 虚拟表（id 用 UNINDEXED，其余列被索引）。"""
    col_ddl = ', '.join(['id UNINDEXED'] + cols)
    sql = f'CREATE VIRTUAL TABLE "{fts_name}" USING fts5({col_ddl}, tokenizer=\'trigram\')'
    con.execute(sql)


def _backfill(con, cfg, chunk):
    """分块把主表活跃行回填到 FTS5 表，带进度条。"""
    main = cfg['main']
    fts = cfg['fts']
    cols = cfg['cols']
    col_list_sql = ', '.join(cols)
    sel_sql = f'SELECT id, {col_list_sql} FROM "{main}" WHERE {cfg["active"]} ORDER BY id'
    ins_sql = (
        f'INSERT INTO "{fts}"(rowid, {col_list_sql}) '
        f'VALUES (:id, ' + ', '.join(f':{c}' for c in cols) + ')'
    )

    # 先查总数，用来算进度百分比
    total = con.execute(
        f'SELECT COUNT(*) FROM "{main}" WHERE {cfg["active"]}'
    ).fetchone()[0]
    if total == 0:
        print(f'  {main} 活跃行为 0，跳过回填')
        return 0

    print(f'  {main} 活跃行: {total:,} 行，分块: {chunk}，开始回填...')

    cur = con.execute(sel_sql)
    done = 0
    t0 = time.time()
    last_id = 0
    buf = []
    while True:
        rows = cur.fetchmany(chunk)
        if not rows:
            break
        for row in rows:
            record = dict(zip(['id'] + cols, row))
            buf.append(record)
            last_id = record['id']
        con.executemany(ins_sql, buf)
        con.commit()
        done += len(buf)
        buf.clear()
        # 每 20000 行或首次打印进度
        if done % 20000 == 0 or done == total:
            elapsed = time.time() - t0
            rate = done / elapsed if elapsed > 0 else 0
            pct = done * 100.0 / total
            eta = (total - done) / rate if rate > 0 else 0
            print(
                f'    进度 {done:,}/{total:,} ({pct:5.1f}%) '
                f'速度 {rate:,.0f}/s 剩余 {eta:.0f}s  '
                f'最后 id={last_id}'
            )
    cur.close()

    elapsed = time.time() - t0
    print(f'  回填完成，{elapsed:.1f}s')
    return done


def _create_triggers(con, main_name, fts_name, cols):
    """为已回填的 FTS5 表创建行级触发器，保证后续增删改同步。

    - INSERT: 新行写入 FTS5
    - DELETE: 从 FTS5 删除（按 rowid）
    - UPDATE OF 字段列表：增量删除旧值 + 插入新值
    """
    col_list_sql = ', '.join(cols)
    val_expr = ', '.join([f'NEW."{c}"' for c in cols])

    # INSERT
    con.execute(f'''
        CREATE TRIGGER fts_{main_name}_insert AFTER INSERT ON "{main_name}"
        WHEN (NEW.deleted = 0 AND NEW.is_frozen = 0)
        BEGIN
            INSERT INTO "{fts_name}"(rowid, {col_list_sql})
            VALUES (NEW.id, {val_expr});
        END
    ''')

    # DELETE
    con.execute(f'''
        CREATE TRIGGER fts_{main_name}_delete AFTER DELETE ON "{main_name}"
        BEGIN
            INSERT INTO "{fts_name}"("{fts_name}", rowid)
            VALUES ('delete', OLD.id);
        END
    ''')

    # UPDATE：仅当被索引字段、deleted、is_frozen 发生变化时触发
    update_cols_sql = ', '.join([f'"{c}"' for c in cols] + ['deleted', 'is_frozen'])
    con.execute(f'''
        CREATE TRIGGER fts_{main_name}_update AFTER UPDATE OF {update_cols_sql} ON "{main_name}"
        BEGIN
            INSERT INTO "{fts_name}"("{fts_name}", rowid) VALUES ('delete', OLD.id);
            INSERT INTO "{fts_name}"(rowid, {col_list_sql})
            SELECT NEW.id, {val_expr}
            WHERE (NEW.deleted = 0 AND NEW.is_frozen = 0);
        END
    ''')


def _verify(con, fts_name, main_name):
    """对比 FTS5 行数与主表活跃行数，验证触发器 + 回填正确。"""
    fts_total = con.execute(f'SELECT COUNT(*) FROM "{fts_name}"').fetchone()[0]
    main_active = con.execute(
        f'SELECT COUNT(*) FROM "{main_name}" WHERE deleted = 0 AND is_frozen = 0'
    ).fetchone()[0]
    ok = fts_total == main_active
    flag = '✅' if ok else '⚠️ '
    print(f'  {flag} {fts_name}: FTS {fts_total:,} vs 主表活跃 {main_active:,}')
    return ok


def main():
    parser = argparse.ArgumentParser(description='为 sub_list/usage_list 建 FTS5 trigram 索引')
    parser.add_argument('--db', default=None, help='SQLite 数据库路径（默认自动找 instance/app.db）')
    parser.add_argument('--table', choices=['sub_list', 'usage_list', 'all'], default='all')
    parser.add_argument('--chunk', type=int, default=5000, help='每块回填行数（默认 5000）')
    parser.add_argument('--rebuild', action='store_true', help='强制删除已有 FTS5 表后重建')
    parser.add_argument('--yes', action='store_true', help='跳过确认（自动化场景用）')
    args = parser.parse_args()

    db_path = args.db or _find_default_db()
    if not db_path or not os.path.exists(db_path):
        print(f'[错误] 找不到数据库：{db_path}')
        sys.exit(1)
    db_path = os.path.abspath(db_path)
    print(f'数据库: {db_path} ({os.path.getsize(db_path) / 1024 ** 3:.2f} GB)')

    # 生产环境里有 WAL 开销，脚本本身只读（回填写 FTS5 + 触发器，不碰业务表），安全但最好先提示
    if not args.yes:
        confirm = input('确认继续？(y/N): ').strip().lower()
        if confirm not in ('y', 'yes'):
            print('已取消')
            return

    target = args.table
    targets = [cfg for cfg in _TABLES
               if target == 'all' or cfg['main'] == target]
    if not targets:
        print('[错误] 无匹配的表')
        sys.exit(1)

    con = sqlite3.connect(db_path, timeout=600, isolation_level=None)  # 手动管理 commit
    try:
        _ensure_wal_mode(con)

        t_total = time.time()
        for cfg in targets:
            fts, main = cfg['fts'], cfg['main']
            cols = cfg['cols']
            print(f'\n=== 处理 {main} → {fts} ===')

            exists = _fts_exists(con, fts)
            if exists and not args.rebuild:
                print(f'  已存在且未指定 --rebuild，跳过（如需重建请加 --rebuild）')
                _verify(con, fts, main)
                continue

            if exists:
                print(f'  删除旧触发器与旧 FTS5 表...')
                _drop_triggers(con, main)
                con.execute(f'DROP TABLE IF EXISTS "{fts}"')
                con.execute(f'DROP TABLE IF EXISTS "{fts}_config"')  # trigram 附带表（如有）
                con.commit()

            print(f'  创建 FTS5 trigram 虚拟表...')
            _create_fts_table(con, fts, cols)
            con.commit()

            _backfill(con, cfg, args.chunk)

            print(f'  创建行级触发器（INSERT / DELETE / UPDATE）...')
            _create_triggers(con, main, fts, cols)
            con.commit()

            _verify(con, fts, main)

        # 最终做一次 VACUUM（仅在重建场景），否则 trigram 的索引碎片没意义
        if args.rebuild and con.execute(
                "SELECT type FROM sqlite_master WHERE type='table' AND name LIKE '%_fts%'"
        ).fetchall():
            print(f'\nVACUUM 整理碎片（可能耗时较长）...')
            con.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            con.execute('VACUUM')

        print(f'\n全部完成，耗时 {time.time() - t_total:.1f}s')
    finally:
        con.close()


if __name__ == '__main__':
    main()
