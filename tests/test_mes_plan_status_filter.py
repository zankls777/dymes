# -*- coding: utf-8 -*-
"""MES 计划登录状态筛选回归测试。

覆盖：
1) 列表按 pending / done 精确筛选；
2) 非法状态值不误筛；
3) 导出 CSV 与列表共用筛选口径。

运行：python tests/test_mes_plan_status_filter.py
"""

import os
import sys
import unittest
from datetime import date

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'plan-status-filter-test'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.plan_login import PlanLogin  # noqa: E402


class MesPlanStatusFilterTestCase(unittest.TestCase):
    """计划登录状态筛选接口回归。"""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()

        admin = UserInfo(username='sf_admin', password=generate_password_hash('x'),
                         is_admin=True, is_active=True)
        db.session.add(admin)
        db.session.commit()

        d = date(2026, 12, 10)
        db.session.add_all([
            PlanLogin(plan_date=d, pno='P-1', lot_no='LOT-1', plan_qty=10,
                      customer='A', status='pending'),
            PlanLogin(plan_date=d, pno='P-2', lot_no='LOT-2', plan_qty=20,
                      customer='A', status='done'),
        ])
        db.session.commit()

        self.client = self.app.test_client()
        with self.client.session_transaction() as s:
            s['user_id'] = admin.id
            s['_user_id'] = str(admin.id)
            s['username'] = admin.username
            s['is_admin'] = True

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def _lots(self, query):
        r = self.client.get('/mes/api/plan?' + query)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        return [i['lot_no'] for i in r.get_json()['items']]

    def test_list_status_filter(self):
        """按状态精确筛选，all / 非法值均不过滤。"""
        self.assertEqual(self._lots('status=pending'), ['LOT-1'])
        self.assertEqual(self._lots('status=done'), ['LOT-2'])
        self.assertEqual(sorted(self._lots('status=all')), ['LOT-1', 'LOT-2'])
        self.assertEqual(sorted(self._lots('status=invalid')), ['LOT-1', 'LOT-2'])

    def test_export_status_filter(self):
        """导出与列表共用筛选口径。"""
        r = self.client.get('/mes/api/plan/export?status=pending')
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        text = r.get_data(as_text=True)
        self.assertIn('LOT-1', text)
        self.assertNotIn('LOT-2', text)


if __name__ == '__main__':
    unittest.main(verbosity=2)
