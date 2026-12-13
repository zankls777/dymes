"""运维脚本：恢复被误删的 usage_list FTS update 触发器。

问题背景：自动冻结服务的临时触发器移除逻辑存在缺陷，可能误删
fts_usage_list_update 触发器且未恢复，导致 FTS 同步失效。
本脚本检测并补齐缺失的 FTS 触发器（幂等，可重复执行）。
"""
import os
import sqlite3
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from utils.fts_index import FTS_TABLE_CONFIGS, create_fts_triggers

DB_PATH = os.path.join(BASE, 'instance', 'app.db')


def main():
    con = sqlite3.connect(DB_PATH)
    for cfg in FTS_TABLE_CONFIGS:
        main_table = cfg['main']
        existing = {
            row[0] for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name=?",
                (main_table,),
            ).fetchall()
        }
        expected = {
            f'fts_{main_table}_insert',
            f'fts_{main_table}_delete',
            f'fts_{main_table}_update',
        }
        missing = expected - existing
        if not missing:
            print(f'{main_table}: 触发器完整，无需恢复')
            continue

        print(f'{main_table}: 缺失触发器 {sorted(missing)}，开始恢复')
        # create_fts_triggers 会创建全部三个，需先移除已存在的避免冲突
        for name in existing & expected:
            con.execute(f'DROP TRIGGER IF EXISTS "{name}"')
        create_fts_triggers(con, cfg)
        con.commit()
        print(f'{main_table}: 触发器已恢复')

    con.close()


if __name__ == '__main__':
    main()
