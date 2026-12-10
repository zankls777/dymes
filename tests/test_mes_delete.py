# -*- coding: utf-8 -*-
"""MES 各模块删除接口回归测试。

重点覆盖：带 lot_no 回算的删除逻辑（plan/quality）只对含 lot_no 的模型生效，
单价（UnitPrice）等无 lot_no 字段的模块也能正常删除，不再 500。

运行：python tests/test_mes_delete.py
"""

import os
import sys
import unittest
from datetime import date

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'mes-delete-test-only'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.unit_price import UnitPrice  # noqa: E402
from models.quality_check import QualityCheck  # noqa: E402
from models.plan_login import PlanLogin  # noqa: E402


class MesDeleteTestCase(unittest.TestCase):
    """MES 删除接口回归。"""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()

        self.admin = UserInfo(username='m_admin', password=generate_password_hash('x'),
                              is_admin=True, is_active=True)
        db.session.add(self.admin)
        db.session.commit()

        self.client = self.app.test_client()
        with self.client.session_transaction() as s:
            s['user_id'] = self.admin.id
            s['_user_id'] = str(self.admin.id)
            s['username'] = self.admin.username
            s['is_admin'] = True

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def test_delete_price_ok(self):
        """单价无 lot_no 字段，删除应返回 200 且记录消失。"""
        price = UnitPrice(effective_date=date(2026, 12, 10), pno='P-1',
                          unit_price=1.0, currency='CNY', customer='A')
        db.session.add(price)
        db.session.commit()
        rid = price.id

        r = self.client.delete('/mes/api/price/%d' % rid)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertTrue(r.get_json()['success'])
        self.assertIsNone(db.session.get(UnitPrice, rid))

    def test_delete_quality_resyncs_plan(self):
        """品质检查删除后仍能回算计划状态，不报错。"""
        d = date(2026, 12, 10)
        plan = PlanLogin(plan_date=d, pno='P-1', lot_no='LOT-A',
                         plan_qty=10, customer='A', status='done')
        db.session.add(plan)
        db.session.flush()
        qc = QualityCheck(check_date=d, pno='P-1', lot_no='LOT-A',
                          check_qty=10, operator='op', tenant='A')
        db.session.add(qc)
        db.session.commit()
        qc_id = qc.id

        r = self.client.delete('/mes/api/quality/%d' % qc_id)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertTrue(r.get_json()['success'])
        self.assertIsNone(db.session.get(QualityCheck, qc_id))


if __name__ == '__main__':
    unittest.main(verbosity=2)
