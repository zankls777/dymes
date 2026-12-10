# -*- coding: utf-8 -*-
"""回填 MES 历史记录业体（tenant）——按作业人重新归属。

背景：同一 LOT 可被多业体同时作业。旧逻辑只按 (品番, LOT) 定位业体，
导致同一 LOT 下不同作业人的生产入库 / 品质检查记录全部串到首个业体。
本脚本按「作业人所属业体」修正历史数据的 tenant 列。

口径（与 routes_mes_modules._target_tenant / _operator_tenant 一致）：
    1) 作业人能在用户表中匹配到且其租户属于该 LOT 的计划业体集合 → 用作业人业体；
    2) 否则保留原值（不擅自改写无法判定的记录）；
    3) 作业人为空或查不到账号 → 跳过。

用法（在项目根目录执行）：
    python scripts/backfill_mes_tenant.py            # 预演，只打印将变更的行（dry-run）
    python scripts/backfill_mes_tenant.py --apply    # 实际写库
    python scripts/backfill_mes_tenant.py --apply --table production  # 只处理生产入库
    python scripts/backfill_mes_tenant.py --apply --table quality     # 只处理品质检查
"""

import argparse
import os
import sys

# 脚本位于 scripts/，需把项目根目录加入 sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.plan_login import PlanLogin  # noqa: E402
from models.production_inbound import ProductionInbound  # noqa: E402
from models.quality_check import QualityCheck  # noqa: E402
from utils.tenant_scope import user_tenants  # noqa: E402


def _build_operator_tenant_index():
    """构建 作业人姓名 -> 业体集合 的索引。

    作业人姓名可能是 username 或 full_name，两者都建索引；
    同一姓名对应多个账号时取并集（回填时再与 LOT 计划业体取交集判定）。
    """
    index = {}
    for u in UserInfo.query.all():
        tenants = set(user_tenants(u))
        if not tenants:
            continue
        for key in {(u.username or '').strip(), (u.full_name or '').strip()}:
            if key:
                index.setdefault(key, set()).update(tenants)
    return index


def _build_lot_plan_tenants():
    """构建 (品番, LOT) -> 计划业体集合，用于限定回填目标业体不越界。"""
    result = {}
    rows = db.session.query(PlanLogin.pno, PlanLogin.lot_no, PlanLogin.customer).all()
    for pno, lot, cust in rows:
        cust = (cust or '').strip()
        if not cust:
            continue
        key = ((pno or '').strip(), (lot or '').strip())
        result.setdefault(key, set()).add(cust)
    return result


def _resolve_tenant(operator, pno, lot, op_index, lot_plans, current):
    """按作业人推导目标业体；无法判定返回 None（表示不改）。

    优先保证不越界：作业人业体必须在 (品番, LOT) 的计划业体集合内；
    集合为空（无计划记录）时退化为「作业人唯一业体」才采用，避免误判。
    """
    tenants = op_index.get((operator or '').strip())
    if not tenants:
        return None
    allowed = lot_plans.get(((pno or '').strip(), (lot or '').strip()))
    if allowed:
        candidates = tenants & allowed
        if not candidates:
            return None
        # 与运行时口径一致：多个命中时取计划业体中的确定性一个（排序保证可复现）
        target = sorted(candidates)[0]
    elif len(tenants) == 1:
        target = next(iter(tenants))
    else:
        # 无计划记录且作业人属多业体，无法确定归属，跳过
        return None
    if (current or '').strip() == target:
        return None
    return target


def _backfill_model(Model, label, op_index, lot_plans, apply=False):
    """回填单个模型的 tenant 列，返回 (扫描数, 变更数)。"""
    changed = 0
    total = 0
    rows = Model.query.order_by(Model.id.asc()).all()
    for rec in rows:
        total += 1
        operator = (rec.operator or '').strip()
        if not operator:
            continue
        target = _resolve_tenant(operator, rec.pno, rec.lot_no,
                                 op_index, lot_plans, rec.tenant)
        if target is None:
            continue
        changed += 1
        print('  [%s] id=%s pno=%s lot=%s operator=%s : %r -> %r'
              % (label, rec.id, rec.pno, rec.lot_no, operator, rec.tenant, target))
        if apply:
            rec.tenant = target
    return total, changed


def main():
    parser = argparse.ArgumentParser(description='回填 MES 历史记录业体（按作业人）')
    parser.add_argument('--apply', action='store_true',
                        help='实际写库；缺省为 dry-run 只打印')
    parser.add_argument('--table', choices=['all', 'production', 'quality'],
                        default='all', help='处理范围，默认全部')
    args = parser.parse_args()

    app = create_app()
    with app.app_context():
        op_index = _build_operator_tenant_index()
        lot_plans = _build_lot_plan_tenants()
        print('作业人索引: %d 个姓名；LOT 计划业体组合: %d 组'
              % (len(op_index), len(lot_plans)))

        targets = []
        if args.table in ('all', 'production'):
            targets.append((ProductionInbound, '生产入库'))
        if args.table in ('all', 'quality'):
            targets.append((QualityCheck, '品质检查'))

        grand = 0
        for Model, label in targets:
            print('\n== %s ==' % label)
            total, changed = _backfill_model(Model, label, op_index, lot_plans,
                                             apply=args.apply)
            grand += changed
            print('  扫描 %d 行，待变更 %d 行' % (total, changed))

        if args.apply:
            db.session.commit()
            print('\n已提交：共修正 %d 行' % grand)
        else:
            db.session.rollback()
            print('\n[DRY-RUN] 共 %d 行待修正；加 --apply 实际写库' % grand)


if __name__ == '__main__':
    main()
