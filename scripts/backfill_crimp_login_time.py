# -*- coding: utf-8 -*-
"""一次性回填：wire_crimp_login 登录时间 UTC -> UTC+8。

背景：早期 get_utc8_time 在缺少 tzdata、且服务器时钟为 UTC 时，兜底退化为
datetime.now()，导致写入的是 UTC 却被前端按 UTC+8 展示，表现为「登录时间慢 8 小时」。
utils/time_utils.py 已修复写入逻辑；本脚本用于把已存错的历史数据统一 +8 小时。

用法：
  python scripts/backfill_crimp_login_time.py            # 干跑，只打印将变更的样本
  python scripts/backfill_crimp_login_time.py --apply    # 实际写入（带幂等标记，重复执行安全）
"""
import os
import sys

# 把项目根目录加入 sys.path，保证直接执行脚本即可导入项目模块
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import timedelta  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402

MARKER_KEY = 'backfill_wire_crimp_login_utc_to_utc8'
SHIFT_HOURS = 8


def main():
    apply_changes = '--apply' in sys.argv
    app = create_app()
    with app.app_context():
        from models.wire_crimp_login import WireCrimpLogin
        from models.system_setting import get_setting, set_setting

        # 幂等：已回填过则直接退出，避免重复 +8h 越偏越远
        if get_setting(MARKER_KEY):
            print(f'[SKIP] 已存在回填标记 {MARKER_KEY}，无需重复执行。')
            return

        rows = WireCrimpLogin.query.all()
        # 只处理有值的时间字段
        targets = [r for r in rows if r.created_at or r.updated_at]
        print(f'待处理记录数: {len(targets)} (总记录 {len(rows)})')

        if not targets:
            print('[OK] 没有需要回填的记录，写入标记后退出。')
            set_setting(MARKER_KEY, '1', 'wire_crimp_login 登录时间 UTC->UTC+8 回填')
            db.session.commit()
            return

        samples = targets[:3]
        for r in samples:
            old_c = r.created_at.strftime('%Y-%m-%d %H:%M:%S') if r.created_at else 'NULL'
            new_c = (r.created_at + timedelta(hours=SHIFT_HOURS)).strftime('%Y-%m-%d %H:%M:%S') \
                if r.created_at else 'NULL'
            print(f'  样本 id={r.id} 回路={r.circuit_no}  {old_c} -> {new_c}')

        if not apply_changes:
            print('[DRY-RUN] 未实际写入。确认无误后执行: python scripts/backfill_crimp_login_time.py --apply')
            return

        for r in targets:
            if r.created_at:
                r.created_at = r.created_at + timedelta(hours=SHIFT_HOURS)
            if r.updated_at:
                r.updated_at = r.updated_at + timedelta(hours=SHIFT_HOURS)
        set_setting(MARKER_KEY, '1', 'wire_crimp_login 登录时间 UTC->UTC+8 回填')
        db.session.commit()
        print(f'[DONE] 已回填 {len(targets)} 条记录（+{SHIFT_HOURS}h），并写入幂等标记。')


if __name__ == '__main__':
    main()
