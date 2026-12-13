# -*- coding: utf-8 -*-
"""FTS5 trigram 全文索引的可复用工具。

背景
----
routes.py 的模糊搜索优先走 ``sub_list_fts`` / ``usage_list_fts`` 两张 FTS5 虚拟表
（毫秒级子串匹配），缺失时回退到 ``LIKE '%xxx%'`` 全表扫描。生产环境若未建出这两张表，
每次搜索都会先抛出 ``no such table`` 再兜底，既刷告警又拖慢查询。

本模块集中提供：
- ``is_fts5_supported``：探测当前 SQLite 是否真的可用 FTS5 + trigram（一次性缓存）。
- ``is_fts_ready``：判断某主表的 FTS 表是否已建且可用（带 TTL 缓存，避免重复探测）。
- ``create_fts_table`` / ``backfill_fts`` / ``create_fts_triggers``：建表、回填、触发器。
- ``ensure_fts5_indexes``：幂等地补建缺失的 FTS5 表（供启动后台线程与手动脚本共用）。

注意：FTS5 建表语句的选项关键字是 ``tokenize``（不是 ``tokenizer``），写错会导致
虚拟表创建直接失败、表永远建不出来——这也是历史上 FTS 表缺失的根因。
"""
import os
import time
import logging
import sqlite3
import threading

logger = logging.getLogger(__name__)

# 主表 → FTS5 虚拟表 的配置：被索引列、活跃行过滤条件
# id 列固定 UNINDEXED（trigram 不对主键建索引，省空间且匹配结果不依赖 id）
FTS_TABLE_CONFIGS = [
    {
        'fts': 'sub_list_fts',
        'main': 'sub_list',
        'cols': ['SubPno', 'EoKsc', 'VehicleType', 'SetCode', 'Circuit',
                 'Wire', 'WireCode', 'Color', 'SQ',
                 'Length_Cut', 'Length_Cut2',
                 'Tml1', 'Tml2', 'Rel1', 'Rel2',
                 'Seal1', 'Seal2', 'Remark1'],
        'active': 'deleted = 0 AND is_frozen = 0',
    },
    {
        'fts': 'usage_list_fts',
        'main': 'usage_list',
        'cols': ['SubPno', 'EoKsc', 'VehicleType',
                 'Comp_Kind', 'Detail_Kind', 'KscPno',
                 'Part_Name', 'Usage', 'Length'],
        'active': 'deleted = 0 AND is_frozen = 0',
    },
]
FTS_TABLE_BY_MAIN = {cfg['main']: cfg['fts'] for cfg in FTS_TABLE_CONFIGS}

# 进程内一次性缓存：FTS5 + trigram 是否可用
_support_known = False
_support_ok = False
_support_lock = threading.Lock()

# 主表名 -> (是否就绪, 探测时间戳)，带 TTL，避免每次搜索都查 sqlite_master
_ready_cache = {}
_ready_lock = threading.Lock()
_READY_TTL = 60.0  # 秒；补建后会主动失效，TTL 仅用于兜底刷新
_unavailable_logged = set()  # 已记录过「不可用」的主表，避免重复刷日志


def is_fts5_supported():
    """探测当前 SQLite 是否支持 FTS5 + trigram 分词器（结果进程内缓存）。"""
    global _support_known, _support_ok
    if _support_known:
        return _support_ok
    with _support_lock:
        if _support_known:
            return _support_ok
        ok = False
        try:
            con = sqlite3.connect(':memory:')
            try:
                # 用最小的 trigram 虚拟表验证：能创建即说明 FTS5 与 trigram 均可用
                con.execute("CREATE VIRTUAL TABLE _p USING fts5(x, tokenize='trigram')")
                con.execute("INSERT INTO _p VALUES('abc')")
                con.execute("SELECT rowid FROM _p WHERE _p MATCH 'ab'").fetchall()
                ok = True
            finally:
                con.close()
        except Exception as exc:
            logger.warning('FTS5/trigram 不可用，模糊搜索将回退 LIKE：%s', exc)
        _support_ok = ok
        _support_known = True
        return _support_ok


def _table_exists(db_path, table_name):
    """查 sqlite_master 判断表（含虚拟表）是否存在。"""
    try:
        con = sqlite3.connect(db_path, timeout=30)
        try:
            row = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
                (table_name,),
            ).fetchone()
            return row is not None
        finally:
            con.close()
    except Exception as exc:
        logger.debug('查询 FTS 表是否存在失败: %s', exc)
        return False


def invalidate_ready_cache(table_name=None):
    """补建完成后调用，让路由层立即感知到新表可用。"""
    with _ready_lock:
        if table_name is None:
            _ready_cache.clear()
        else:
            _ready_cache.pop(table_name, None)


def is_fts_ready(db_path, table_name):
    """主表的 FTS5 索引是否就绪（已建且可用）；带 TTL 缓存，60 秒内不重复探测。"""
    fts_name = FTS_TABLE_BY_MAIN.get(table_name)
    if not fts_name:
        return False
    if not is_fts5_supported():
        _log_unavailable_once(table_name, 'SQLite 不支持 FTS5/trigram')
        return False
    now = time.time()
    cached = _ready_cache.get(table_name)
    if cached is not None and now - cached[1] < _READY_TTL:
        return cached[0]
    ok = _table_exists(db_path, fts_name)
    with _ready_lock:
        _ready_cache[table_name] = (ok, now)
    if not ok:
        _log_unavailable_once(table_name, f'{fts_name} 未创建')
    return ok


def _log_unavailable_once(table_name, reason):
    if table_name in _unavailable_logged:
        return
    with _ready_lock:
        if table_name in _unavailable_logged:
            return
        _unavailable_logged.add(table_name)
    # 仅记录一次 info，不刷 warning，避免搜索高频调用造成告警洪泛
    logger.info('[FTS] %s 模糊搜索暂走 LIKE 兜底（%s），后台将自动补建 FTS5 索引',
                table_name, reason)


# ---------------------------------------------------------------------------
# 建表 / 回填 / 触发器
# ---------------------------------------------------------------------------
def create_fts_table(con, cfg):
    """创建 FTS5 trigram 虚拟表（id UNINDEXED，其余列被索引）。"""
    col_ddl = ', '.join(['id UNINDEXED'] + cfg['cols'])
    # 关键字必须是 tokenize，不能写成 tokenizer（后者在标准 SQLite 上会被拒绝）
    sql = f"CREATE VIRTUAL TABLE \"{cfg['fts']}\" USING fts5({col_ddl}, tokenize='trigram')"
    con.execute(sql)


def _drop_triggers(con, main_name):
    """清理旧触发器（重建前必须先删，否则 FTS5 表被 DROP 后触发器悬空）。"""
    rows = con.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE ?",
        (f'fts_{main_name}_%',),
    ).fetchall()
    for (name,) in rows:
        con.execute(f'DROP TRIGGER IF EXISTS "{name}"')


def backfill_fts(con, cfg, chunk=5000, on_progress=None):
    """分块把主表活跃行回填到 FTS5 表，每块 commit 避免 WAL 爆内存。"""
    main, fts, cols = cfg['main'], cfg['fts'], cfg['cols']
    col_list_sql = ', '.join(cols)
    sel_sql = f'SELECT id, {col_list_sql} FROM "{main}" WHERE {cfg["active"]} ORDER BY id'
    ins_sql = (
        f'INSERT INTO "{fts}"(rowid, {col_list_sql}) '
        f'VALUES (:id, ' + ', '.join(f':{c}' for c in cols) + ')'
    )
    total = con.execute(f'SELECT COUNT(*) FROM "{main}" WHERE {cfg["active"]}').fetchone()[0]
    if total == 0:
        if on_progress:
            on_progress(main, 0, 0)
        return 0
    cur = con.execute(sel_sql)
    done = 0
    buf = []
    while True:
        rows = cur.fetchmany(chunk)
        if not rows:
            break
        for row in rows:
            buf.append(dict(zip(['id'] + cols, row)))
        con.executemany(ins_sql, buf)
        con.commit()
        done += len(buf)
        buf.clear()
        if on_progress:
            on_progress(main, done, total)
    cur.close()
    return done


def create_fts_triggers(con, cfg):
    """创建行级触发器，保证主表后续增删改同步到 FTS5。"""
    main, fts, cols = cfg['main'], cfg['fts'], cfg['cols']
    col_list_sql = ', '.join(cols)
    val_expr = ', '.join([f'NEW."{c}"' for c in cols])

    con.execute(f'''
        CREATE TRIGGER fts_{main}_insert AFTER INSERT ON "{main}"
        WHEN (NEW.deleted = 0 AND NEW.is_frozen = 0)
        BEGIN
            INSERT INTO "{fts}"(rowid, {col_list_sql}) VALUES (NEW.id, {val_expr});
        END
    ''')
    con.execute(f'''
        CREATE TRIGGER fts_{main}_delete AFTER DELETE ON "{main}"
        BEGIN
            DELETE FROM "{fts}" WHERE rowid = OLD.id;
        END
    ''')
    # UPDATE：仅当被索引字段、deleted、is_frozen 变化时触发
    update_cols_sql = ', '.join([f'"{c}"' for c in cols] + ['deleted', 'is_frozen'])
    con.execute(f'''
        CREATE TRIGGER fts_{main}_update AFTER UPDATE OF {update_cols_sql} ON "{main}"
        BEGIN
            DELETE FROM "{fts}" WHERE rowid = OLD.id;
            INSERT INTO "{fts}"(rowid, {col_list_sql})
            SELECT NEW.id, {val_expr}
            WHERE (NEW.deleted = 0 AND NEW.is_frozen = 0);
        END
    ''')


def _verify(con, cfg):
    """对比 FTS5 行数与主表活跃行数，返回是否一致。"""
    fts_total = con.execute(f'SELECT COUNT(*) FROM "{cfg["fts"]}"').fetchone()[0]
    main_active = con.execute(
        f'SELECT COUNT(*) FROM "{cfg["main"]}" WHERE {cfg["active"]}'
    ).fetchone()[0]
    return fts_total == main_active, fts_total, main_active


def _connect(db_path):
    """打开独立连接并开启 WAL 相关 PRAGMA，回填更快、与业务并发更友好。"""
    con = sqlite3.connect(db_path, timeout=600, isolation_level=None)  # 手动管理 commit
    try:
        con.execute('PRAGMA journal_mode=WAL')
        con.execute('PRAGMA synchronous=NORMAL')
        con.execute('PRAGMA busy_timeout=30000')
    except Exception as exc:
        logger.debug('FTS 建库 PRAGMA 设置失败(非致命): %s', exc)
    return con


def upgrade_fts_triggers(db_path):
    """把旧版 FTS 触发器升级为容错版本。

    旧版 delete/update 触发器使用 ``INSERT INTO fts(fts,rowid) VALUES('delete', id)``，
    当 FTS 索引中缺少该 rowid（历史库常见）时会抛 ``SQL logic error``，导致业务 UPDATE
    整体回滚（冻结/解冻失败即由此引起）。新版改用 ``DELETE FROM fts WHERE rowid=id``，
    对缺失 rowid 是安全的空操作。本函数幂等：通过检测触发器定义是否含旧写法决定是否重建。
    """
    if not is_fts5_supported():
        return {}
    con = _connect(db_path)
    results = {}
    try:
        for cfg in FTS_TABLE_CONFIGS:
            main = cfg['main']
            rows = con.execute(
                "SELECT name, sql FROM sqlite_master "
                "WHERE type='trigger' AND tbl_name=?", (main,)
            ).fetchall()
            def _is_old(sql):
                return bool(sql) and "VALUES('delete'" in sql.replace(' ', '').replace('"', "'")

            old_style = any(_is_old(sql) for _, sql in rows)
            names = {name for name, _ in rows}
            expected = {f'fts_{main}_insert', f'fts_{main}_delete', f'fts_{main}_update'}
            if not old_style and expected.issubset(names):
                results[main] = 'ok'
                continue
            # 删除全部关联触发器后用当前定义重建（DDL 为自动提交，无需显式 commit）
            for name in names & expected:
                con.execute(f'DROP TRIGGER IF EXISTS "{name}"')
            create_fts_triggers(con, cfg)
            results[main] = 'upgraded'
            logger.info('[FTS] %s 触发器已升级为容错版本', main)
        return results
    finally:
        con.close()


def ensure_fts5_indexes(db_path, chunk=5000, rebuild=False, only=None):
    """幂等补建缺失的 FTS5 索引表。

    - only: 只处理指定主表（'sub_list' / 'usage_list'），None 表示全部；
    - rebuild: True 时删除已有 FTS5 表后重建；
    - 返回 {main: {'built': bool, 'rows': int, 'verified': bool}}。
    仅向 FTS5 虚拟表与触发器写入，不改主表 schema，不影响现有业务。
    """
    if not is_fts5_supported():
        logger.warning('[FTS] 当前 SQLite 不支持 FTS5/trigram，跳过索引补建')
        return {}

    targets = [c for c in FTS_TABLE_CONFIGS if only is None or c['main'] == only]
    if not targets:
        return {}

    con = _connect(db_path)
    results = {}
    try:
        for cfg in targets:
            main, fts = cfg['main'], cfg['fts']
            exists = _table_exists(db_path, fts)
            if exists and not rebuild:
                ok, fts_n, main_n = _verify(con, cfg)
                logger.info('[FTS] %s 已存在，跳过建表（FTS %s / 主表活跃 %s，一致=%s）',
                            fts, fts_n, main_n, ok)
                results[main] = {'built': False, 'rows': fts_n, 'verified': ok}
                invalidate_ready_cache(main)
                continue
            if exists:
                logger.info('[FTS] 重建 %s：删除旧触发器与旧 FTS5 表', fts)
                _drop_triggers(con, main)
                con.execute(f'DROP TABLE IF EXISTS "{fts}"')
                con.execute(f'DROP TABLE IF EXISTS "{fts}_config"')
                con.commit()
            t0 = time.time()
            logger.info('[FTS] 开始建表 + 回填 %s -> %s', main, fts)
            create_fts_table(con, cfg)
            con.commit()
            rows = backfill_fts(con, cfg, chunk=chunk)
            create_fts_triggers(con, cfg)
            con.commit()
            ok, fts_n, main_n = _verify(con, cfg)
            invalidate_ready_cache(main)
            logger.info('[FTS] %s 完成：回填 %s 行，FTS %s / 主表活跃 %s（一致=%s），耗时 %.1fs',
                        fts, rows, fts_n, main_n, ok, time.time() - t0)
            results[main] = {'built': True, 'rows': rows, 'verified': ok}
    finally:
        con.close()
    return results


def resolve_db_path(uri_or_path):
    """从 sqlite:/// URI 或裸路径解析出数据库文件绝对路径；非 sqlite 返回 None。"""
    if not uri_or_path:
        return None
    s = str(uri_or_path)
    if s.lower().startswith('sqlite'):
        # sqlite:///relative/path 或 sqlite:////abs/path
        body = s.split('://', 1)[-1].lstrip('/')
        if not body:
            return None
        path = body if os.path.isabs(body) else os.path.abspath(body)
    else:
        path = s if os.path.isabs(s) else os.path.abspath(s)
    return path
