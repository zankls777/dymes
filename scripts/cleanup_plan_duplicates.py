# -*- coding: utf-8 -*-
"""清理计划登录历史重复数据（按 LOT + 业体分组）。

背景：Excel 重复上传会让同一 (LOT, 业体) 出现多条计划记录，列表数量因此膨胀。
本脚本按修复后的判重口径清理：
  - 按 (LOT, 业体) 分组，每组保留 id 最小（最早）记录，删除其余；
  - 保留记录的计划数量按 --strategy 处理，默认 keep-first（不累加）；
  - 组内品番不一致时默认跳过并告警，加 --allow-mixed-pno 强制处理；
  - 不同业体的同 LOT 是合法的多业体场景，不合并。

默认 dry-run 只打印待清理数据，加 --apply 才写库。执行前请先备份数据库。

用法（在项目根目录执行）：
    python scripts/cleanup_plan_duplicates.py                        # 预演
    python scripts/cleanup_plan_duplicates.py --apply                # 实际清理
    python scripts/cleanup_plan_duplicates.py --apply --lot QZ17724Q # 只清理指定 LOT
    python scripts/cleanup_plan_duplicates.py --apply --strategy sum # 合并数量为合计
"""

import argparse
import os
import sys
from collections import defaultdict

# 脚本位于 scripts/，需把项目根目录加入 sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.plan_login import PlanLogin  # noqa: E402


def _group_duplicates(rows, allow_mixed_pno=False):
    """按 (LOT, 业体) 分组，返回 (重复组, 因品番不一致跳过的组)。

    空 LOT 不参与判重（与运行时口径一致），直接忽略。
    """
    groups = defaultdict(list)
    for rec in rows:
        lot = (rec.lot_no or '').strip()
        if not lot:
            continue
        key = (lot, (rec.customer or '').strip())
        groups[key].append(rec)

    dups, skipped = {}, {}
    for key, items in groups.items():
        if len(items) < 2:
            continue
        pnos = {(rec.pno or '').strip() for rec in items}
        if len(pnos) > 1 and not allow_mixed_pno:
            skipped[key] = items
        else:
            dups[key] = items
    return dups, skipped


def _keep_qty(items, strategy):
    """计算保留记录的计划数量。"""
    qtys = [int(rec.plan_qty or 0) for rec in items]
    if strategy == 'sum':
        return sum(qtys)
    if strategy == 'max':
        return max(qtys)
    return qtys[0]


def _describe(items):
    """返回一组记录的简要文本，便于预演时核对。"""
    return '; '.join(
        'id=%s qty=%s pno=%s status=%s date=%s updated=%s'
        % (rec.id, rec.plan_qty, rec.pno, rec.status,
           rec.plan_date, rec.updated_at)
        for rec in items
    )


def main():
    parser = argparse.ArgumentParser(description='清理计划登录历史重复数据')
    parser.add_argument('--apply', action='store_true',
                        help='实际写库；缺省为 dry-run 只打印')
    parser.add_argument('--lot', default='', help='只处理指定 LOT')
    parser.add_argument('--customer', default='', help='只处理指定业体')
    parser.add_argument('--strategy', choices=['keep-first', 'max', 'sum'],
                        default='keep-first',
                        help='保留记录的计划数量口径，默认 keep-first（不累加）')
    parser.add_argument('--allow-mixed-pno', action='store_true',
                        help='允许同 LOT 同业体但品番不同的记录一并清理')
    args = parser.parse_args()

    app = create_app()
    with app.app_context():
        query = PlanLogin.query
        if args.lot:
            query = query.filter(PlanLogin.lot_no == args.lot.strip())
        if args.customer:
            query = query.filter(PlanLogin.customer == args.customer.strip())
        rows = query.order_by(PlanLogin.id.asc()).all()

        dups, skipped = _group_duplicates(rows, args.allow_mixed_pno)
        print('扫描计划记录 %d 行；发现重复组 %d 组；品番不一致跳过 %d 组'
              % (len(rows), len(dups), len(skipped)))

        for (lot, customer), items in skipped.items():
            print('\n[跳过] LOT=%s 业体=%s 品番不一致：%s'
                  % (lot, customer or '(空)', _describe(items)))

        to_delete = []
        for (lot, customer), items in sorted(dups.items()):
            keep = items[0]
            target_qty = _keep_qty(items, args.strategy)
            print('\nLOT=%s 业体=%s 共 %d 条' % (lot, customer or '(空)', len(items)))
            print('  明细: %s' % _describe(items))
            print('  保留 id=%s，计划数量 %s -> %s；删除 id=%s'
                  % (keep.id, keep.plan_qty, target_qty,
                     ', '.join(str(rec.id) for rec in items[1:])))
            if keep.plan_qty != target_qty:
                keep.plan_qty = target_qty
            to_delete.extend(items[1:])

        if not to_delete:
            print('\n无需清理。')
            return

        if args.apply:
            for rec in to_delete:
                db.session.delete(rec)
            db.session.commit()
            print('\n已提交：删除 %d 条重复计划记录' % len(to_delete))
        else:
            db.session.rollback()
            print('\n[DRY-RUN] 待删除 %d 条；加 --apply 实际写库' % len(to_delete))


if __name__ == '__main__':
    main()
