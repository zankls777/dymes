# -*- coding: utf-8 -*-
"""MES 业体数据隔离回归测试。

覆盖（/mes/plan 及生产入库列表）：
1) 列表隔离：A 业体账号只见 A 数据，B 业体只见 B，管理员可见全部；
2) 同一 LOT 允许 A / B 两个业体各自登录，同业体内重复登录仍被拦截；
3) 非管理员提交他人业体值时被强制改写为本人业体；
4) 跨业体编辑/删除返回 404，原记录不受影响；
5) 未绑定业体的非管理员：列表为空、新增/编辑/删除被 403 阻断；
6) 生产入库按 tenant 列隔离。

运行：python tests/test_mes_tenant_isolation.py
"""

import os
import sys
import unittest
from datetime import date

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'tenant-isolation-test-only'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.plan_login import PlanLogin  # noqa: E402
from models.production_inbound import ProductionInbound  # noqa: E402
from models.rbac import PermissionGroup, GroupPermission, UserGroup  # noqa: E402
from utils.rbac_service import invalidate_user_permission_cache  # noqa: E402

PLAN_URL = '/mes/api/plan'
PROD_URL = '/mes/api/production'
TENANT_MSG = '当前账号未绑定业体'


class MesTenantIsolationTestCase(unittest.TestCase):
    """业体隔离接口级回归。"""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        # drop_all 后自增 id 会复用，必须先清空权限缓存，避免读到上个用例的权限
        invalidate_user_permission_cache()

        self.admin = self._add_user('t_admin', tenant=None, is_admin=True)
        self.user_a = self._add_user('t_user_a', tenant='A')
        self.user_b = self._add_user('t_user_b', tenant='B')
        self.user_none = self._add_user('t_user_none', tenant=None)
        self._grant(
            [self.user_a.id, self.user_b.id, self.user_none.id],
            ['can_mes_plan', 'can_mes_plan_add', 'can_mes_plan_edit',
             'can_mes_plan_delete', 'can_mes_production'],
        )
        invalidate_user_permission_cache()

        self.client_admin = self._client_for(self.admin)
        self.client_a = self._client_for(self.user_a)
        self.client_b = self._client_for(self.user_b)
        self.client_none = self._client_for(self.user_none)

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    # ---------------- 辅助 ----------------
    def _add_user(self, username, tenant=None, is_admin=False, tenants=None):
        user = UserInfo(
            username=username,
            password=generate_password_hash('test-password'),
            is_admin=is_admin,
            is_active=True,
            tenant=tenant,
            # 可访问业体集合：多业体账号由 tenants 写入
            tenant_scope=','.join(tenants) if tenants else None,
        )
        db.session.add(user)
        db.session.commit()
        return user

    def _grant(self, user_ids, perm_codes):
        """建权限组并绑定给用户（allow）。"""
        group = PermissionGroup(name=f'g_{user_ids[0]}_{perm_codes[0]}',
                                code=f'g_{user_ids[0]}_{perm_codes[0]}',
                                is_active=True)
        db.session.add(group)
        db.session.flush()
        for code in perm_codes:
            db.session.add(GroupPermission(group_id=group.id,
                                           permission_code=code,
                                           effect='allow'))
        for uid in user_ids:
            db.session.add(UserGroup(user_id=uid, group_id=group.id))
        db.session.commit()

    def _client_for(self, user):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['user_id'] = user.id
            session['_user_id'] = str(user.id)
            session['username'] = user.username
            session['is_admin'] = bool(user.is_admin)
        return client

    @staticmethod
    def _payload(lot_no, customer='A', qty=10, plan_date='2026-12-09'):
        return {
            'pno': 'P-001', 'lot_no': lot_no, 'plan_qty': qty,
            'plan_date': plan_date, 'customer': customer,
        }

    def _create_plan(self, client, lot_no, customer, qty=10, plan_date='2026-12-09'):
        resp = client.post(PLAN_URL, json=self._payload(lot_no, customer, qty, plan_date))
        return resp.status_code, resp.get_json()

    # ---------------- 用例 ----------------
    def test_list_isolation(self):
        """A/B 业体各自只见本业体数据，管理员可见全部。"""
        self.assertEqual(self._create_plan(self.client_admin, 'LOT-A', 'A')[0], 200)
        self.assertEqual(self._create_plan(self.client_admin, 'LOT-B', 'B')[0], 200)

        items_a = self.client_a.get(PLAN_URL).get_json()['items']
        items_b = self.client_b.get(PLAN_URL).get_json()['items']
        items_admin = self.client_admin.get(PLAN_URL).get_json()['items']

        self.assertEqual({r['lot_no'] for r in items_a}, {'LOT-A'})
        self.assertEqual({r['lot_no'] for r in items_b}, {'LOT-B'})
        self.assertEqual({r['lot_no'] for r in items_admin}, {'LOT-A', 'LOT-B'})

    def test_same_lot_two_tenants(self):
        """同一 LOT 允许两个业体分别登录；同业体内重复登录仍被拦截。"""
        status_a, data_a = self._create_plan(self.client_a, 'LOT-SHARE', 'A')
        self.assertEqual(status_a, 200, data_a)
        # B 业体账号登录同一 LOT 不应被判重
        status_b, data_b = self._create_plan(self.client_b, 'LOT-SHARE', 'B')
        self.assertEqual(status_b, 200, data_b)
        self.assertEqual(data_b['item']['customer'], 'B')
        # A 业体重复登录同 LOT 仍被拦截
        status_dup, data_dup = self._create_plan(self.client_a, 'LOT-SHARE', 'A')
        self.assertEqual(status_dup, 400, data_dup)
        self.assertEqual(PlanLogin.query.filter_by(lot_no='LOT-SHARE').count(), 2)

    def test_create_forces_own_tenant(self):
        """非管理员提交他人业体，落库仍为本人业体。"""
        status, data = self._create_plan(self.client_a, 'LOT-FORCE', 'B')
        self.assertEqual(status, 200, data)
        self.assertEqual(data['item']['customer'], 'A')
        row = PlanLogin.query.filter_by(lot_no='LOT-FORCE').one()
        self.assertEqual(row.customer, 'A')

    def test_cross_tenant_update_delete_blocked(self):
        """跨业体编辑/删除按记录不存在处理，原记录不变。"""
        self.assertEqual(self._create_plan(self.client_admin, 'LOT-B2', 'B')[0], 200)
        record = PlanLogin.query.filter_by(lot_no='LOT-B2').one()

        payload = self._payload('LOT-B2', 'B', qty=99)
        self.assertEqual(self.client_a.put(f'{PLAN_URL}/{record.id}', json=payload).status_code, 404)
        self.assertEqual(self.client_a.delete(f'{PLAN_URL}/{record.id}').status_code, 404)

        db.session.expire_all()
        row = db.session.get(PlanLogin, record.id)
        self.assertIsNotNone(row)
        self.assertEqual(row.plan_qty, 10)

    def test_user_without_tenant_blocked(self):
        """未绑定业体的非管理员：列表空、新增/编辑/删除 403。"""
        self.assertEqual(self._create_plan(self.client_admin, 'LOT-A3', 'A')[0], 200)
        record = PlanLogin.query.filter_by(lot_no='LOT-A3').one()

        data = self.client_none.get(PLAN_URL).get_json()
        self.assertTrue(data['success'])
        self.assertEqual(data['items'], [])

        status, body = self._create_plan(self.client_none, 'LOT-NONE', 'A')
        self.assertEqual(status, 403, body)
        self.assertIn(TENANT_MSG, body['message'])

        payload = self._payload('LOT-A3', 'A')
        self.assertEqual(self.client_none.put(f'{PLAN_URL}/{record.id}', json=payload).status_code, 403)
        self.assertEqual(self.client_none.delete(f'{PLAN_URL}/{record.id}').status_code, 403)
        self.assertIsNotNone(db.session.get(PlanLogin, record.id))

    def test_production_list_isolation(self):
        """生产入库按 tenant 列隔离。"""
        db.session.add_all([
            ProductionInbound(inbound_date=date(2026, 12, 9), lot_no='P-A',
                              pno='P-001', inbound_qty=5, tenant='A',
                              created_by=self.admin.id),
            ProductionInbound(inbound_date=date(2026, 12, 9), lot_no='P-B',
                              pno='P-001', inbound_qty=5, tenant='B',
                              created_by=self.admin.id),
        ])
        db.session.commit()

        items_a = self.client_a.get(PROD_URL).get_json()['items']
        items_b = self.client_b.get(PROD_URL).get_json()['items']
        items_admin = self.client_admin.get(PROD_URL).get_json()['items']
        self.assertEqual({r['lot_no'] for r in items_a}, {'P-A'})
        self.assertEqual({r['lot_no'] for r in items_b}, {'P-B'})
        self.assertEqual({r['lot_no'] for r in items_admin}, {'P-A', 'P-B'})


    def test_multi_tenant_user_scope(self):
        """多业体账号：可见并可操作授权集合内的全部业体数据，集合外仍 404。"""
        user = self._add_user('t_multi', tenant='A', tenants=['A', 'B'])
        self._grant([user.id], ['can_mes_plan', 'can_mes_plan_add', 'can_mes_plan_edit'])
        invalidate_user_permission_cache()
        client = self._client_for(user)

        self.assertEqual(self._create_plan(self.client_admin, 'LOT-MA', 'A')[0], 200)
        self.assertEqual(self._create_plan(self.client_admin, 'LOT-MB', 'B')[0], 200)
        self.assertEqual(self._create_plan(self.client_admin, 'LOT-MC', 'C')[0], 200)

        items = client.get(PLAN_URL).get_json()['items']
        self.assertEqual({r['lot_no'] for r in items}, {'LOT-MA', 'LOT-MB'})

        # 多业体账号可在授权集合内选择业体登录
        status, data = self._create_plan(client, 'LOT-MD', 'B')
        self.assertEqual(status, 200, data)
        self.assertEqual(data['item']['customer'], 'B')

        # 集合外业体记录仍按「不存在」处理
        record_c = PlanLogin.query.filter_by(lot_no='LOT-MC').one()
        payload = self._payload('LOT-MC', 'C', qty=99)
        self.assertEqual(client.put(f'{PLAN_URL}/{record_c.id}', json=payload).status_code, 404)

    def test_plan_pending_ignores_date_filter(self):
        """计划页未完成数据不随日期筛选；完成后的记录才按日期过滤。"""
        self.assertEqual(self._create_plan(self.client_admin, 'LOT-OLD-P', 'A',
                                           plan_date='2020-01-01')[0], 200)
        self.assertEqual(self._create_plan(self.client_admin, 'LOT-OLD-D', 'A',
                                           plan_date='2020-01-01')[0], 200)
        done = PlanLogin.query.filter_by(lot_no='LOT-OLD-D').one()
        done.status = 'done'
        db.session.commit()

        resp = self.client_a.get(PLAN_URL + '?date_from=2026-12-09&date_to=2026-12-09')
        lots = {r['lot_no'] for r in resp.get_json()['items']}
        # pending 旧数据仍在列表中，done 旧数据被日期区间排除
        self.assertIn('LOT-OLD-P', lots)
        self.assertNotIn('LOT-OLD-D', lots)

    def test_user_mgmt_multi_tenant_binding(self):
        """用户管理接口：多业体绑定同时写入主业体与集合。"""
        resp = self.client_admin.post('/api/user-mgmt/create', json={
            'username': 't_scope_user', 'password': 'pass1234',
            'tenants': ['A', 'B'],
        })
        body = resp.get_json()
        self.assertEqual(resp.status_code, 200, body)
        self.assertEqual(body['user']['tenants'], ['A', 'B'])

        row = UserInfo.query.filter_by(username='t_scope_user').one()
        self.assertEqual(row.tenant, 'A')
        self.assertEqual(row.tenant_scope, 'A,B')


if __name__ == '__main__':
    unittest.main(verbosity=2)
