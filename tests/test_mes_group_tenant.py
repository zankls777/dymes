# -*- coding: utf-8 -*-
"""MES结算业体区分回归测试。

覆盖：
1) 明细行携带计划登录业体（跨期也能取到）；
2) 按业体筛选只返回对应业体明细；
3) 非管理员账号只能看到本业体数据（多业体 tenant_scope 同样生效）；
4) 汇总按「业体 + 币种」分组，不同业体分开计费；
5) 导出 Excel 表头含业体列，汇总区也按业体分组；
6) 日期筛选按包装日期(check_at)，明细含 pack_date 列。

运行：python tests/test_mes_group_tenant.py
"""

import os
import sys
import unittest
from datetime import date, datetime

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'group-tenant-test-only'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.plan_login import PlanLogin  # noqa: E402
from models.production_inbound import ProductionInbound  # noqa: E402
from models.quality_check import QualityCheck  # noqa: E402
from models.rbac import PermissionGroup, GroupPermission, UserGroup  # noqa: E402
from utils.rbac_service import invalidate_user_permission_cache  # noqa: E402

SETTLE_URL = '/mes/api/settlement'
OPTIONS_URL = '/mes/api/settlement/options'
EXPORT_URL = '/mes/api/settlement/export'


class MesGroupTenantTestCase(unittest.TestCase):
    """结算清单业体区分与隔离接口级回归。"""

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

        self.admin = self._add_user('g_admin', is_admin=True)
        self.user_a = self._add_user('g_a', tenant='A')
        self.user_b = self._add_user('g_b', tenant='B')
        self.user_multi = self._add_user('g_multi', tenant='A', tenant_scope='A,B')
        self._grant([self.user_a.id, self.user_b.id, self.user_multi.id],
                    ['can_mes_group', 'can_mes_group_download', 'can_mes_group_unmask'])
        invalidate_user_permission_cache()

        self.client_admin = self._client_for(self.admin)
        self.client_a = self._client_for(self.user_a)
        self.client_b = self._client_for(self.user_b)
        self.client_multi = self._client_for(self.user_multi)

        # A 业体：11 月计划（跨期）、12 月包装 10 个；B 业体：12 月计划、包装 20 个
        d11, d12 = date(2026, 11, 10), date(2026, 12, 10)
        db.session.add_all([
            PlanLogin(plan_date=d11, pno='P-A', lot_no='LOT-A',
                      plan_qty=100, customer='A'),
            PlanLogin(plan_date=d12, pno='P-B', lot_no='LOT-B',
                      plan_qty=50, customer='B'),
            ProductionInbound(inbound_date=d12, pno='P-A', lot_no='LOT-A',
                              inbound_qty=10, operator='op', tenant='A'),
            ProductionInbound(inbound_date=d12, pno='P-B', lot_no='LOT-B',
                              inbound_qty=20, operator='op', tenant='B'),
            QualityCheck(check_date=d12, check_at=datetime(2026, 12, 10, 10, 0),
                         pno='P-A', lot_no='LOT-A', check_qty=10, operator='op', tenant='A'),
            QualityCheck(check_date=d12, check_at=datetime(2026, 12, 10, 11, 0),
                         pno='P-B', lot_no='LOT-B', check_qty=20, operator='op', tenant='B'),
            # 检查日期在 11 月，但包装日期(check_at)在 12-11：验证按包装日期筛选
            QualityCheck(check_date=d11, check_at=datetime(2026, 12, 11, 9, 0),
                         pno='P-C', lot_no='LOT-C', check_qty=5, operator='op', tenant='A'),
        ])
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    # ---------------- 辅助 ----------------
    def _add_user(self, username, is_admin=False, tenant=None, tenant_scope=None):
        user = UserInfo(username=username, password=generate_password_hash('x'),
                        is_admin=is_admin, is_active=True, tenant=tenant,
                        tenant_scope=tenant_scope)
        db.session.add(user)
        db.session.commit()
        return user

    def _grant(self, user_ids, perm_codes):
        group = PermissionGroup(name='g_group_tenant', code='g_group_tenant', is_active=True)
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

    def _get(self, client, url=SETTLE_URL, **params):
        base = {'date_from': '2026-12-10', 'date_to': '2026-12-10'}
        base.update(params)
        return client.get(url, query_string=base)

    # ---------------- 用例 ----------------
    def test_rows_carry_tenant_and_cross_period_plan_qty(self):
        """明细携带业体；A 业体跨期计划数量仍显示 100。"""
        data = self._get(self.client_admin).get_json()
        rows = {(r['pno'], r['lot_no']): r for r in data['items']}
        self.assertIn(('P-A', 'LOT-A'), rows)
        self.assertEqual(rows[('P-A', 'LOT-A')]['tenant'], 'A')
        self.assertEqual(rows[('P-A', 'LOT-A')]['plan_qty'], 100)
        self.assertEqual(rows[('P-B', 'LOT-B')]['tenant'], 'B')

    def test_lot_qty_shown_on_every_row(self):
        """同一 LOT 多行（多作业者）时，每行都显示 LOT数量/计划数量/备注/生产数量。"""
        d12 = date(2026, 12, 10)
        db.session.add_all([
            ProductionInbound(inbound_date=d12, pno='P-A', lot_no='LOT-A',
                              inbound_qty=3, operator='op2', tenant='A'),
            QualityCheck(check_date=d12, check_at=datetime(2026, 12, 10, 12, 0),
                         pno='P-A', lot_no='LOT-A', check_qty=3,
                         operator='op2', tenant='A'),
        ])
        db.session.commit()
        rows = self._get(self.client_admin).get_json()['items']
        same_lot = [r for r in rows
                    if (r['pno'], r['lot_no']) == ('P-A', 'LOT-A')]
        self.assertGreaterEqual(len(same_lot), 2)
        for r in same_lot:
            self.assertEqual(r['lot_qty'], 100)
            self.assertEqual(r['plan_qty'], 100)
            # 多作业者提示备注每行都展示
            self.assertIn('多人作业', r['remark'])
            # 生产数量按作业者汇总，每行都展示（op=10 / op2=3）
            self.assertIn(r['work_qty'], (10, 3))

    def test_blank_pack_operator_merged_to_unique_production_operator(self):
        """包装未选作业者时，自动归并到同 LOT 唯一生产作业者并合成一行。"""
        d12 = date(2026, 12, 10)
        db.session.add_all([
            PlanLogin(plan_date=d12, pno='P-D', lot_no='LOT-D',
                      plan_qty=20, customer='A'),
            ProductionInbound(inbound_date=d12, pno='P-D', lot_no='LOT-D',
                              inbound_qty=7, operator='op3', tenant='A'),
            QualityCheck(check_date=d12, check_at=datetime(2026, 12, 10, 13, 0),
                         pno='P-D', lot_no='LOT-D', check_qty=7,
                         operator=None, tenant='A'),
        ])
        db.session.commit()
        rows = self._get(self.client_admin).get_json()['items']
        same_lot = [r for r in rows
                    if (r['pno'], r['lot_no']) == ('P-D', 'LOT-D')]
        self.assertEqual(len(same_lot), 1)
        self.assertEqual(same_lot[0]['operator'], 'op3')
        self.assertEqual(same_lot[0]['work_qty'], 7)
        self.assertEqual(same_lot[0]['pack_qty'], 7)

    def test_pack_date_filter_uses_check_at(self):
        """日期筛选按包装日期(check_at)，明细含 pack_date 列。"""
        # 12-10 区间不应含包装日期为 12-11 的 P-C
        rows10 = self._get(self.client_admin).get_json()['items']
        self.assertNotIn('P-C', {r['pno'] for r in rows10})
        # 12-11 区间应命中 P-C，且 pack_date 按 check_at 的日期时间展示
        data = self._get(self.client_admin, date_from='2026-12-11',
                         date_to='2026-12-11').get_json()
        rows = {r['pno']: r for r in data['items']}
        self.assertIn('P-C', rows)
        self.assertTrue(rows['P-C']['pack_date'].startswith('2026-12-11'))

    def test_tenant_filter(self):
        """按业体筛选只返回对应业体数据。"""
        data = self._get(self.client_admin, tenant='A').get_json()
        self.assertTrue(data['items'])
        self.assertTrue(all(r['tenant'] == 'A' for r in data['items']))
        self.assertFalse(any(r['tenant'] == 'B' for r in data['items']))

    def test_tenant_isolation(self):
        """非管理员只见本业体；多业体账号见 A+B；管理员见全部。"""
        a_items = self._get(self.client_a).get_json()['items']
        b_items = self._get(self.client_b).get_json()['items']
        multi_items = self._get(self.client_multi).get_json()['items']
        admin_items = self._get(self.client_admin).get_json()['items']
        self.assertEqual({r['tenant'] for r in a_items}, {'A'})
        self.assertEqual({r['tenant'] for r in b_items}, {'B'})
        self.assertEqual({r['tenant'] for r in multi_items}, {'A', 'B'})
        self.assertEqual({r['tenant'] for r in admin_items}, {'A', 'B'})

    def test_summary_grouped_by_tenant(self):
        """汇总按业体+币种分组，各业体结算金额独立。"""
        data = self._get(self.client_admin).get_json()
        keys = {(s['tenant'], s['currency']) for s in data['summary']}
        self.assertIn(('A', 'CNY'), keys)
        self.assertIn(('B', 'CNY'), keys)

    def test_options_tenants_respect_isolation(self):
        """业体下拉选项也按账号可见范围返回。"""
        self.assertEqual(self._get(self.client_a, url=OPTIONS_URL).get_json()['tenants'], ['A'])
        self.assertEqual(self._get(self.client_b, url=OPTIONS_URL).get_json()['tenants'], ['B'])
        self.assertEqual(set(self._get(self.client_admin, url=OPTIONS_URL).get_json()['tenants']),
                         {'A', 'B'})

    def test_export_has_tenant_column_and_grouped_summary(self):
        """导出的 Excel 含业体列，汇总区按业体分组。"""
        from io import BytesIO
        from openpyxl import load_workbook
        resp = self._get(self.client_admin, url=EXPORT_URL)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('spreadsheetml', resp.content_type)
        wb = load_workbook(BytesIO(resp.data))
        ws = wb['结算清单']
        rows = list(ws.values)
        self.assertIn('业体', rows[0])
        flat = [[str(c) for c in row] for row in rows]
        self.assertTrue(any('业体' in row and '币种' in row and
                            '包装数量合计' in row for row in flat))


if __name__ == '__main__':
    unittest.main(verbosity=2)
