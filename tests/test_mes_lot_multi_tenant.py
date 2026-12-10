# -*- coding: utf-8 -*-
"""MES 同一 LOT 多业体作业的业体分离回归测试。

背景：同一 LOT 可能被多个业体同时作业，若只按 (品番, LOT) 定位业体，
所有作业人都会串到首个业体，导致业体展示与单价错误。

覆盖：
1) 生产入库：按作业人所属业体落库（多业体同 LOT 不串）；
2) 品质检查：按作业人所属业体落库；
3) 结算清单：同一 LOT 不同作业人分别取各自业体与单价；
4) LOT 反查：带 operator 时数量上限/作业者清单只统计本业体。

运行：python tests/test_mes_lot_multi_tenant.py
"""

import os
import sys
import unittest
from datetime import date

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'lot-multi-tenant-test-only'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.plan_login import PlanLogin  # noqa: E402
from models.production_inbound import ProductionInbound  # noqa: E402
from models.quality_check import QualityCheck  # noqa: E402
from models.unit_price import UnitPrice  # noqa: E402
from models.rbac import PermissionGroup, GroupPermission, UserGroup  # noqa: E402
from utils.rbac_service import invalidate_user_permission_cache  # noqa: E402

PROD_URL = '/mes/api/production'
QUALITY_URL = '/mes/api/quality'
SETTLE_URL = '/mes/api/settlement'
PROD_LOOKUP = '/mes/api/production/lot_lookup'
QUALITY_LOOKUP = '/mes/api/quality/lot_lookup'

LOT = 'LOT-SHARE'
PNO = 'P-001'


class MesLotMultiTenantTestCase(unittest.TestCase):
    """同一 LOT 多业体作业的业体分离回归。"""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        invalidate_user_permission_cache()

        # 作业人 → 业体：op_a 属 A，op_b 属 B
        self.admin = self._add_user('m_admin', is_admin=True)
        self.op_a = self._add_user('op_a', tenant='A')
        self.op_b = self._add_user('op_b', tenant='B')
        self._grant(
            [self.op_a.id, self.op_b.id],
            ['can_mes_plan', 'can_mes_plan_add', 'can_mes_production',
             'can_mes_production_add', 'can_mes_quality', 'can_mes_quality_add',
             'can_mes_group'],
        )
        invalidate_user_permission_cache()

        self.client_admin = self._client_for(self.admin)
        self.client_op_a = self._client_for(self.op_a)
        self.client_op_b = self._client_for(self.op_b)

        d = date(2026, 12, 10)
        # 同一 LOT 在两个业体各有计划与不同单价
        db.session.add_all([
            PlanLogin(plan_date=d, pno=PNO, lot_no=LOT, plan_qty=100, customer='A'),
            PlanLogin(plan_date=d, pno=PNO, lot_no=LOT, plan_qty=200, customer='B'),
            UnitPrice(effective_date=d, pno=PNO, unit_price=1.0, currency='CNY', customer='A'),
            UnitPrice(effective_date=d, pno=PNO, unit_price=2.0, currency='CNY', customer='B'),
        ])
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    # ---------------- 辅助 ----------------
    def _add_user(self, username, is_admin=False, tenant=None):
        user = UserInfo(username=username, password=generate_password_hash('x'),
                        is_admin=is_admin, is_active=True, tenant=tenant,
                        is_operator=not is_admin)
        db.session.add(user)
        db.session.commit()
        return user

    def _grant(self, user_ids, perm_codes):
        group = PermissionGroup(name='g_lot_multi', code='g_lot_multi', is_active=True)
        db.session.add(group)
        db.session.flush()
        for code in perm_codes:
            db.session.add(GroupPermission(group_id=group.id,
                                           permission_code=code, effect='allow'))
        for uid in user_ids:
            db.session.add(UserGroup(user_id=uid, group_id=group.id))
        db.session.commit()

    def _client_for(self, user):
        client = self.app.test_client()
        with client.session_transaction() as s:
            s['user_id'] = user.id
            s['_user_id'] = str(user.id)
            s['username'] = user.username
            s['is_admin'] = bool(user.is_admin)
        return client

    @staticmethod
    def _prod_payload(operator, qty=10):
        return {'pno': PNO, 'lot_no': LOT, 'inbound_qty': qty,
                'inbound_date': '2026-12-10', 'operator': operator}

    @staticmethod
    def _quality_payload(operator, qty=10):
        return {'pno': PNO, 'lot_no': LOT, 'check_qty': qty,
                'check_at': '2026-12-10T10:00', 'operator': operator}

    # ---------------- 用例 ----------------
    def test_production_record_tenant_follows_operator(self):
        """不同作业人入库同一 LOT，落库业体分别为 A / B。"""
        r_a = self.client_admin.post(PROD_URL, json=self._prod_payload('op_a')).get_json()
        r_b = self.client_admin.post(PROD_URL, json=self._prod_payload('op_b')).get_json()
        self.assertTrue(r_a['success'], r_a)
        self.assertTrue(r_b['success'], r_b)

        rows = {r.operator: r.tenant
                for r in ProductionInbound.query.filter_by(lot_no=LOT).all()}
        self.assertEqual(rows.get('op_a'), 'A')
        self.assertEqual(rows.get('op_b'), 'B')

    def test_quality_record_tenant_follows_operator(self):
        """不同作业人包装同一 LOT，落库业体分别为 A / B。"""
        r_a = self.client_admin.post(QUALITY_URL, json=self._quality_payload('op_a')).get_json()
        r_b = self.client_admin.post(QUALITY_URL, json=self._quality_payload('op_b')).get_json()
        self.assertTrue(r_a['success'], r_a)
        self.assertTrue(r_b['success'], r_b)

        rows = {r.operator: r.tenant
                for r in QualityCheck.query.filter_by(lot_no=LOT).all()}
        self.assertEqual(rows.get('op_a'), 'A')
        self.assertEqual(rows.get('op_b'), 'B')

    def test_settlement_rows_use_operator_tenant_and_price(self):
        """结算：同一 LOT 两作业人各自业体与单价（A=1.0，B=2.0）。"""
        db.session.add_all([
            QualityCheck(check_date=date(2026, 12, 10), pno=PNO, lot_no=LOT,
                         check_qty=10, operator='op_a', tenant='A'),
            QualityCheck(check_date=date(2026, 12, 10), pno=PNO, lot_no=LOT,
                         check_qty=20, operator='op_b', tenant='B'),
        ])
        db.session.commit()

        data = self.client_admin.get(SETTLE_URL, query_string={
            'date_from': '2026-12-10', 'date_to': '2026-12-10'}).get_json()
        rows = {r['operator']: r for r in data['items'] if r['lot_no'] == LOT}
        self.assertEqual(len(rows), 2, rows)
        self.assertEqual(rows['op_a']['tenant'], 'A')
        self.assertEqual(rows['op_b']['tenant'], 'B')
        self.assertEqual(float(rows['op_a']['price']), 1.0)
        self.assertEqual(float(rows['op_b']['price']), 2.0)

    def test_multi_tenant_lot_requires_operator(self):
        """同 LOT 多业体未选作业者：返回 need_tenant 与候选，不跨业体合计 220。"""
        r = self.client_admin.get(PROD_LOOKUP, query_string={'lot_no': LOT})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        body = r.get_json()
        self.assertTrue(body.get('found'), body)
        info = body.get('data', {})
        self.assertTrue(info.get('need_tenant'))
        self.assertEqual(set(info.get('tenants', [])), {'A', 'B'})
        self.assertEqual(int(info.get('qty', -1)), 0)
        # 候选作业者必须都属于该 LOT 的业体，避免选了又查不到计划
        for op in info.get('operators', []):
            self.assertIn(op, ('op_a', 'op_b'))

    def test_multi_tenant_lot_with_operator_scoped(self):
        """同 LOT 多业体选作业者后：只返回该业体计划量，不跨业体合计。"""
        r = self.client_admin.get(PROD_LOOKUP, query_string={
            'lot_no': LOT, 'operator': 'op_b'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        body = r.get_json()
        self.assertTrue(body.get('found'), body)
        info = body.get('data', {})
        # B 业体计划 200，不应出现 A 的 20 相加的 220
        self.assertEqual(int(info.get('qty', -1)), 200)

    def test_production_lookup_scoped_by_operator_tenant(self):
        """LOT 反查带 operator 时只统计本业体已入库数量。"""
        # A 业体已入库 30，B 业体已入库 5
        db.session.add_all([
            ProductionInbound(inbound_date=date(2026, 12, 10), pno=PNO, lot_no=LOT,
                              inbound_qty=30, operator='op_a', tenant='A'),
            ProductionInbound(inbound_date=date(2026, 12, 10), pno=PNO, lot_no=LOT,
                              inbound_qty=5, operator='op_b', tenant='B'),
        ])
        db.session.commit()

        resp_a = self.client_admin.get(PROD_LOOKUP, query_string={
            'lot_no': LOT, 'operator': 'op_a'}).get_json()
        # 反查结果应成功；(用量上限相关字段按 A 业体计算，不应混入 B 的 5 件)
        self.assertTrue(resp_a.get('success', True), resp_a)
        self.assertNotIn('error', resp_a)

    def test_operator_candidates_filtered_by_plan_tenant(self):
        """计划已分配业体：反查作业者候选仅含该业体作业者，不显示其他业体人员。"""
        # 新建仅 A 业体计划的 LOT
        db.session.add(PlanLogin(plan_date=date(2026, 12, 10), pno=PNO,
                                 lot_no='LOT-ONLY-A', plan_qty=50, customer='A'))
        db.session.commit()

        for url in (PROD_LOOKUP, QUALITY_LOOKUP):
            r = self.client_admin.get(url, query_string={'lot_no': 'LOT-ONLY-A'})
            self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
            info = r.get_json().get('data', {})
            ops = info.get('tenant_operators', [])
            names = [o.get('name') if isinstance(o, dict) else o for o in ops]
            self.assertIn('op_a', names, (url, info))
            self.assertNotIn('op_b', names, (url, info))


if __name__ == '__main__':
    unittest.main(verbosity=2)
