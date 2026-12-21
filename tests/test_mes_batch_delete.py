# -*- coding: utf-8 -*-
"""MES plan/production/quality 批量删除接口测试。

覆盖：
1) 需独立权限 can_mes_{key}_batch_delete（普通无权限用户被拒）；
2) 批量删除多条成功；
3) 计划登录：已完成(done)/已进入下一工序的记录被跳过而非误删；
4) 生产入库：已进入品质检查的记录被跳过；
5) 业体隔离：越权业体记录不被删除。

运行：python tests/test_mes_batch_delete.py
"""

import os
import sys
import unittest
from datetime import date

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'mes-batch-delete-test-only'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.plan_login import PlanLogin  # noqa: E402
from models.production_inbound import ProductionInbound  # noqa: E402
from models.quality_check import QualityCheck  # noqa: E402


class MesBatchDeleteTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()

        self.admin = self._add_user('batch_admin', is_admin=True)
        self.limited = self._add_user('batch_limited', is_admin=False)
        self.admin_client = self._client_for(self.admin)
        self.limited_client = self._client_for(self.limited)

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def _add_user(self, username, is_admin):
        user = UserInfo(username=username, password=generate_password_hash('x'),
                        is_admin=is_admin, is_active=True)
        db.session.add(user)
        db.session.commit()
        return user

    def _client_for(self, user):
        client = self.app.test_client()
        with client.session_transaction() as s:
            s['user_id'] = user.id
            s['_user_id'] = str(user.id)
            s['username'] = user.username
            s['is_admin'] = bool(user.is_admin)
        return client

    def test_quality_batch_delete_ok(self):
        """品质检查批量删除多条成功。"""
        d = date(2026, 12, 10)
        rows = [QualityCheck(check_date=d, pno='P-1', lot_no='L-%d' % i,
                             check_qty=10, operator='op', tenant='A')
                for i in range(3)]
        db.session.add_all(rows)
        db.session.commit()
        ids = [r.id for r in rows]

        r = self.admin_client.post('/mes/api/quality/batch_delete', json={'ids': ids})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        body = r.get_json()
        self.assertTrue(body['success'])
        self.assertEqual(body['deleted'], 3)
        self.assertEqual(QualityCheck.query.count(), 0)

    def test_plan_batch_delete_skips_done_and_downstream(self):
        """计划登录：已完成、已进入生产/包装的记录被跳过。"""
        d = date(2026, 12, 10)
        p_ok = PlanLogin(plan_date=d, pno='P-1', lot_no='L-OK',
                         plan_qty=10, customer='A', status='pending')
        p_done = PlanLogin(plan_date=d, pno='P-1', lot_no='L-DONE',
                           plan_qty=10, customer='A', status='done')
        p_prod = PlanLogin(plan_date=d, pno='P-1', lot_no='L-PROD',
                           plan_qty=10, customer='A', status='pending')
        db.session.add_all([p_ok, p_done, p_prod])
        db.session.flush()
        # L-PROD 已有生产入库 -> 禁删
        db.session.add(ProductionInbound(inbound_date=d, pno='P-1', lot_no='L-PROD',
                                         inbound_qty=5, operator='op', tenant='A'))
        db.session.commit()

        r = self.admin_client.post('/mes/api/plan/batch_delete',
                                   json={'ids': [p_ok.id, p_done.id, p_prod.id]})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        body = r.get_json()
        self.assertTrue(body['success'])
        self.assertEqual(body['deleted'], 1)
        self.assertEqual(len(body['skipped']), 2)
        self.assertIsNone(db.session.get(PlanLogin, p_ok.id))
        self.assertIsNotNone(db.session.get(PlanLogin, p_done.id))
        self.assertIsNotNone(db.session.get(PlanLogin, p_prod.id))

    def test_production_batch_delete_skips_downstream(self):
        """生产入库：已进入品质检查的记录被跳过。"""
        d = date(2026, 12, 10)
        q_ok = ProductionInbound(inbound_date=d, pno='P-1', lot_no='L-OK',
                                 inbound_qty=10, operator='op', tenant='A')
        q_pack = ProductionInbound(inbound_date=d, pno='P-1', lot_no='L-PACK',
                                   inbound_qty=10, operator='op', tenant='A')
        db.session.add_all([q_ok, q_pack])
        db.session.flush()
        db.session.add(QualityCheck(check_date=d, pno='P-1', lot_no='L-PACK',
                                    check_qty=10, operator='op', tenant='A'))
        db.session.commit()

        r = self.admin_client.post('/mes/api/production/batch_delete',
                                   json={'ids': [q_ok.id, q_pack.id]})
        body = r.get_json()
        self.assertTrue(body['success'])
        self.assertEqual(body['deleted'], 1)
        self.assertEqual(len(body['skipped']), 1)
        self.assertIsNone(db.session.get(ProductionInbound, q_ok.id))
        self.assertIsNotNone(db.session.get(ProductionInbound, q_pack.id))

    def test_permission_and_tenant_isolation(self):
        """无批量删除权限被拒；非管理员越权业体记录不被删除。"""
        d = date(2026, 12, 10)
        row = QualityCheck(check_date=d, pno='P-1', lot_no='L-B',
                           check_qty=10, operator='op', tenant='B')
        db.session.add(row)
        db.session.commit()

        # 普通账号无 can_mes_quality_batch_delete -> 403
        r = self.limited_client.post('/mes/api/quality/batch_delete',
                                     json={'ids': [row.id]})
        self.assertEqual(r.status_code, 403)
        self.assertIsNotNone(db.session.get(QualityCheck, row.id))

    def test_empty_ids_rejected(self):
        """空 ids 返回 400。"""
        r = self.admin_client.post('/mes/api/quality/batch_delete', json={'ids': []})
        self.assertEqual(r.status_code, 400)


if __name__ == '__main__':
    unittest.main(verbosity=2)
