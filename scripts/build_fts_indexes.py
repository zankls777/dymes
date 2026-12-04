#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""为 sub_list / usage_list 建立 FTS5 trigram 全文索引表（命令行入口）。

核心建表/回填/触发器逻辑已下沉到 utils/fts_index.py，本脚本只负责：
  - 定位数据库、解析命令行参数
  - 打印进度
  - 重建场景下收尾做一次 VACUUM

使用方式（在项目根目录执行）：
  python scripts/build_fts_indexes.py                        # 默认找 instance/app.db，幂等（已存在则跳过）
  python scripts/build_fts_indexes.py --rebuild              # 强制删除并重建
  python scripts/build_fts_indexes.py --table sub_list       # 只建 sub_list
  python scripts/build_fts_indexes.py --db /path/to/bom.db  # 指定数据库路径
  python scripts/build_fts_indexes.py --yes                  # 跳过确认（自动化场景）

安全说明：仅向 FTS5 虚拟表写入，不改主表 schema，不影响现有业务。
"""
import os
import sys
import time
import argparse

# 把项目根目录加入 sys.path，方便直接 python scripts/xxx.py 执行
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from utils import fts_index  # noqa: E402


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


def _print_progress(main, done, total):
    """回填进度回调：每 20000 行或完成时打印。"""
    if total == 0:
        print(f'  {main} 活跃行为 0，跳过回填')
        return
    if done % 20000 == 0 or done == total:
        pct = done * 100.0 / total
        print(f'    进度 {done:,}/{total:,} ({pct:5.1f}%)')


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

    if not args.yes:
        confirm = input('确认继续？(y/N): ').strip().lower()
        if confirm not in ('y', 'yes'):
            print('已取消')
            return

    target = None if args.table == 'all' else args.table

    # 先探测支持情况，给用户可读提示
    if not fts_index.is_fts5_supported():
        print('[错误] 当前 SQLite 不支持 FTS5/trigram，无法建立全文索引')
        sys.exit(1)

    # ensure_fts5_indexes 不暴露 on_progress，这里直接调用底层函数以打印回填进度
    t_total = time.time()
    con = fts_index._connect(db_path)
    try:
        for cfg in fts_index.FTS_TABLE_CONFIGS:
            if target is not None and cfg['main'] != target:
                continue
            main, fts = cfg['main'], cfg['fts']
            print(f'\n=== 处理 {main} → {fts} ===')
            exists = fts_index._table_exists(db_path, fts)
            if exists and not args.rebuild:
                print(f'  已存在且未指定 --rebuild，跳过（如需重建请加 --rebuild）')
                ok, fts_n, main_n = fts_index._verify(con, cfg)
                print(f'  校验: FTS {fts_n:,} vs 主表活跃 {main_n:,} 一致={ok}')
                continue
            if exists:
                print(f'  删除旧触发器与旧 FTS5 表...')
                fts_index._drop_triggers(con, main)
                con.execute(f'DROP TABLE IF EXISTS "{fts}"')
                con.execute(f'DROP TABLE IF EXISTS "{fts}_config"')
                con.commit()
            print(f'  创建 FTS5 trigram 虚拟表...')
            fts_index.create_fts_table(con, cfg)
            con.commit()
            print(f'  回填活跃行...')
            fts_index.backfill_fts(con, cfg, chunk=args.chunk, on_progress=_print_progress)
            print(f'  创建行级触发器（INSERT / DELETE / UPDATE）...')
            fts_index.create_fts_triggers(con, cfg)
            con.commit()
            ok, fts_n, main_n = fts_index._verify(con, cfg)
            print(f'  校验: FTS {fts_n:,} vs 主表活跃 {main_n:,} 一致={ok}')
            fts_index.invalidate_ready_cache(main)

        # 重建场景收尾做一次 VACUUM，整理 trigram 索引碎片
        if args.rebuild:
            any_fts = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name LIKE '%_fts%' LIMIT 1"
            ).fetchone()
            if any_fts:
                print('\nVACUUM 整理碎片（可能耗时较长）...')
                con.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                con.execute('VACUUM')
    finally:
        con.close()

    print(f'\n全部完成，耗时 {time.time() - t_total:.1f}s')


if __name__ == '__main__':
    main()
