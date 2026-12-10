# -*- coding: utf-8 -*-
"""回填脚本 scripts/backfill_mes_tenant.py 的回归测试。

模拟「同一 LOT 多业体作业、历史数据被误写为同一业体」，验证：
    1) 生产入库按作业人所属业体回填；
    2) 品质检查按作业人所属业体回填；
    3) 无法判定（作业人查不到 / 不在计划业体内）的记录保持原值；
    4) dry-run 不写库。

运行：python tests/test_backfill_mes_tenant.py
"""

import os
import sys
import unittest
from datetime import date

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'backfill-tenant-test-only'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.plan_login import PlanLogin  # noqa: E402
from models.production_inbound import ProductionInbound  # noqa: E402
from models.quality_check import QualityCheck  # noqa: E402

# 复用脚本内的纯逻辑函数
sys.path.insert(0, os.path.join(PROJECT_ROOT, 'scripts'))
import backfill_mes_tenant as bf  # noqa: E402


class BackfillMesTenantTestCase(unittest.TestCase):
    """回填脚本逻辑回归。"""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()

        d = date(2026, 12, 10)
        # 作业人 op_a 属 A，op_b 属 B
        self._add_user('op_a', 'A')
        self._add_user('op_b', 'B')
        # 同一 LOT 两业体各有计划
        db.session.add_all([
            PlanLogin(plan_date=d, pno='P-001', lot_no='LOT-X', plan_qty=10, customer='A'),
            PlanLogin(plan_date=d, pno='P-001', lot_no='LOT-X', plan_qty=20, customer='B'),
            # 历史错串：两条记录 tenant 都被写成 A
            ProductionInbound(inbound_date=d, pno='P-001', lot_no='LOT-X',
                              inbound_qty=5, operator='op_a', tenant='A'),
            ProductionInbound(inbound_date=d, pno='P-001', lot_no='LOT-X',
                              inbound_qty=5, operator='op_b', tenant='A'),
            QualityCheck(check_date=d, pno='P-001', lot_no='LOT-X',
                         check_qty=5, operator='op_b', tenant='A'),
        ])
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def _add_user(self, username, tenant):
        u = UserInfo(username=username, password=generate_password_hash('x'),
                     is_admin=False, is_active=True, tenant=tenant)
        db.session.add(u)
        db.session.commit()
        return u

    def _indexes(self):
        return bf._build_operator_tenant_index(), bf._build_lot_plan_tenants()

    def test_production_backfill_by_operator(self):
        """生产入库：op_b 记录由 A 修正为 B，op_a 记录保持不变。"""
        op_index, lot_plans = self._indexes()
        bf._backfill_model(ProductionInbound, '生产入库', op_index, lot_plans, apply=True)
        db.session.commit()
        rows = {r.operator: r.tenant for r in ProductionInbound.query.all()}
        self.assertEqual(rows['op_a'], 'A')
        self.assertEqual(rows['op_b'], 'B')

    def test_quality_backfill_by_operator(self):
        """品质检查：op_b 记录修正为 B。"""
        op_index, lot_plans = self._indexes()
        bf._backfill_model(QualityCheck, '品质检查', op_index, lot_plans, apply=True)
        db.session.commit()
        row = QualityCheck.query.filter_by(operator='op_b').one()
        self.assertEqual(row.tenant, 'B')

    def test_unknown_operator_kept(self):
        """作业人查不到账号：记录保持原值不改。"""
        d = date(2026, 12, 10)
        db.session.add(ProductionInbound(inbound_date=d, pno='P-001', lot_no='LOT-X',
                                         inbound_qty=1, operator='ghost', tenant='A'))
        db.session.commit()
        op_index, lot_plans = self._indexes()
        bf._backfill_model(ProductionInbound, '生产入库', op_index, lot_plans, apply=True)
        db.session.commit()
        row = ProductionInbound.query.filter_by(operator='ghost').one()
        self.assertEqual(row.tenant, 'A')  # 无法判定，保持原值

    def test_dry_run_does_not_write(self):
        """dry-run 不改库。"""
        op_index, lot_plans = self._indexes()
        bf._backfill_model(ProductionInbound, '生产入库', op_index, lot_plans, apply=False)
        db.session.rollback()
        row = ProductionInbound.query.filter_by(operator='op_b').one()
        self.assertEqual(row.tenant, 'A')  # 仍为旧值


if __name__ == '__main__':
    unittest.main(verbosity=2)
