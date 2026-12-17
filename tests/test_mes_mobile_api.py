"""MES 生产/品质 RESTful API 与移动填报页回归测试。

运行：python tests/test_mes_mobile_api.py
"""

import os
import sys
import unittest
from datetime import date

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'mobile-api-test-only'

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


class MesMobileApiTestCase(unittest.TestCase):
    """API + 移动页集成测试。"""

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

        self.admin = self._add_user('mobile_admin', tenant=None, is_admin=True)
        self.user = self._add_user('mobile_user', tenant='A')
        self.user_no_tenant = self._add_user('mobile_no_tenant', tenant=None)
        self._grant([self.user.id, self.user_no_tenant.id], [
            'can_mes_plan', 'can_mes_plan_add',
            'can_mes_production', 'can_mes_production_add', 'can_mes_production_edit',
            'can_mes_quality', 'can_mes_quality_add', 'can_mes_quality_edit',
            'can_mes_quality_download',
        ])
        invalidate_user_permission_cache()
        self.admin_client = self._client_for(self.admin)
        self.client = self._client_for(self.user)
        self.no_tenant_client = self._client_for(self.user_no_tenant)

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    # ---------------- 辅助 ----------------
    def _add_user(self, username, tenant=None, is_admin=False):
        user = UserInfo(username=username,
                        password=generate_password_hash('test-password'),
                        is_admin=is_admin, is_active=True, tenant=tenant)
        db.session.add(user)
        db.session.commit()
        return user

    def _grant(self, user_ids, codes):
        group = PermissionGroup(name='g_mobile', code='g_mobile', is_active=True)
        db.session.add(group)
        db.session.flush()
        for code in codes:
            db.session.add(GroupPermission(group_id=group.id,
                                           permission_code=code, effect='allow'))
        for uid in user_ids:
            db.session.add(UserGroup(user_id=uid, group_id=group.id))
        db.session.commit()

    def _client_for(self, user):
        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess['user_id'] = user.id
            sess['_user_id'] = str(user.id)
            sess['username'] = user.username
            sess['is_admin'] = bool(user.is_admin)
        return client

    def _create_plan(self, lot_no='LOT-M', qty=100, customer='A'):
        resp = self.admin_client.post('/mes/api/plan', json={
            'pno': 'P-100', 'lot_no': lot_no, 'plan_qty': qty,
            'plan_date': '2026-12-10', 'customer': customer,
        })
        self.assertEqual(resp.status_code, 200, resp.get_json())
        plan = PlanLogin.query.filter_by(lot_no=lot_no, customer=customer).one()
        plan.vehicle_type = 'V1'
        db.session.commit()
        return plan

    def _production_payload(self, lot_no='LOT-M', qty=10, **extra):
        payload = {'lot_no': lot_no, 'pno': 'P-100', 'vehicle_type': 'V1',
                   'inbound_date': '2026-12-10', 'inbound_qty': qty,
                   'operator': 'OP1', 'remark': ''}
        payload.update(extra)
        return payload

    def _quality_payload(self, lot_no='LOT-M', qty=10, **extra):
        payload = {'lot_no': lot_no, 'pno': 'P-100', 'vehicle_type': 'V1',
                   'check_at': '2026-12-10', 'check_qty': qty,
                   'checker': 'QC1', 'operator': 'OP1', 'remark': ''}
        payload.update(extra)
        return payload

    # ---------------- 单条查询 ----------------
    def test_get_item_and_price_mask(self):
        self._create_plan()
        created = self.client.post('/mes/api/production',
                                   json=self._production_payload()).get_json()
        record_id = created['item']['id']
        self.assertEqual(created['item']['unit_price'], '***')
        resp = self.client.get(f'/mes/api/production/{record_id}')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()['item']['unit_price'], '***')
        unmasked = self.admin_client.get(f'/mes/api/production/{record_id}')
        self.assertNotEqual(unmasked.get_json()['item']['unit_price'], '***')

    # ---------------- 参数校验 ----------------
    def test_invalid_payload_rejected(self):
        self._create_plan()
        bad_cases = [
            self._production_payload(qty=0),
            self._production_payload(qty=-1),
            self._production_payload(qty='1.5'),
            self._production_payload(inbound_date='bad-date'),
        ]
        for payload in bad_cases:
            resp = self.client.post('/mes/api/production', json=payload)
            self.assertEqual(resp.status_code, 400, resp.get_json())
        resp = self.client.post('/mes/api/production', data='[]',
                                content_type='application/json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('JSON 对象', resp.get_json()['message'])

    # ---------------- PATCH ----------------
    def test_patch_updates_partial_fields(self):
        self._create_plan()
        created = self.client.post('/mes/api/production',
                                   json=self._production_payload()).get_json()
        record_id = created['item']['id']
        resp = self.client.patch(f'/mes/api/production/{record_id}',
                                 json={'remark': '手机端修改'})
        self.assertEqual(resp.status_code, 200, resp.get_json())
        db.session.expire_all()
        row = db.session.get(ProductionInbound, record_id)
        self.assertEqual(row.remark, '手机端修改')
        self.assertEqual(row.inbound_qty, 10)

    # ---------------- 状态校验 ----------------
    def test_status_check(self):
        self._create_plan()
        resp = self.client.get('/mes/api/production/status-check',
                               query_string={'lot_no': 'LOT-M', 'inbound_qty': 10})
        self.assertEqual(resp.status_code, 200, resp.get_json())
        item = resp.get_json()['item']
        self.assertTrue(item['can_submit'])
        self.assertEqual(item['remaining_qty'], 100)

        over = self.client.get('/mes/api/production/status-check',
                               query_string={'lot_no': 'LOT-M', 'inbound_qty': 101})
        self.assertFalse(over.get_json()['item']['can_submit'])
        missing = self.client.get('/mes/api/quality/status-check',
                                  query_string={'lot_no': 'LOT-NONE', 'check_qty': 1})
        self.assertEqual(missing.get_json()['item']['plan_status'], 'none')
        self.assertFalse(missing.get_json()['item']['can_submit'])

    def test_status_check_exclude_self(self):
        self._create_plan()
        created = self.client.post('/mes/api/production',
                                   json=self._production_payload(qty=100)).get_json()
        record_id = created['item']['id']
        check = self.client.get(f'/mes/api/production/{record_id}/status-check')
        self.assertTrue(check.get_json()['item']['can_submit'])

    # ---------------- 权限 / 业体 / 异常 ----------------
    def test_permission_and_tenant(self):
        self._create_plan()
        # 未登录 API 返回 JSON 401
        anonymous = self.app.test_client().get('/mes/api/production/status-check?lot_no=LOT-M')
        self.assertEqual(anonymous.status_code, 401)
        self.assertFalse(anonymous.get_json()['success'])
        # 无业体用户新增被阻断
        blocked = self.no_tenant_client.post('/mes/api/production',
                                             json=self._production_payload())
        self.assertEqual(blocked.status_code, 403)
        # 跨业体记录 GET 404
        other_plan = self._create_plan('LOT-B', customer='B')
        production = ProductionInbound(lot_no='LOT-B', pno='P-100', inbound_qty=1,
                                       inbound_date=date(2026, 12, 10), operator='OP1',
                                       tenant='B')
        db.session.add(production)
        db.session.commit()
        self.assertEqual(self.client.get(f'/mes/api/production/{production.id}').status_code, 404)
        self.assertIsNotNone(other_plan)

    def test_quality_syncs_plan_status(self):
        plan = self._create_plan(qty=10)
        resp = self.client.post('/mes/api/quality', json=self._quality_payload(qty=10))
        self.assertEqual(resp.status_code, 200, resp.get_json())
        db.session.expire_all()
        db.session.refresh(plan)
        self.assertEqual(plan.status, 'done')

    # ---------------- 移动页 ----------------
    def test_lot_suggestions_open_lots_only(self):
        self._create_plan(lot_no='LOT-OPEN', qty=100)
        self._create_plan(lot_no='LOT-REMAIN', qty=100)
        closed = self._create_plan(lot_no='LOT-CLOSED', qty=10)
        self.client.post('/mes/api/production', json=self._production_payload(
            lot_no='LOT-REMAIN', qty=10))
        self.client.post('/mes/api/quality', json=self._quality_payload(
            lot_no='LOT-CLOSED', qty=10))
        db.session.expire_all()
        db.session.refresh(closed)
        self.assertEqual(closed.status, 'done')

        res = self.client.get('/mes/api/production/lot_suggestions',
                              query_string={'q': 'OPEN'})
        self.assertEqual(res.status_code, 200, res.get_json())
        items = res.get_json()['items']
        self.assertEqual([item['lot_no'] for item in items], ['LOT-OPEN'])
        self.assertEqual(items[0]['pno'], 'P-100')
        self.assertEqual(items[0]['vehicle_type'], 'V1')

        remain = self.client.get('/mes/api/production/lot_suggestions',
                                 query_string={'q': 'REMAIN'}).get_json()['items']
        self.assertEqual(len(remain), 1)
        self.assertEqual(remain[0]['remaining_qty'], 90)

        for keyword in ('P-100', 'V1'):
            hits = self.client.get('/mes/api/production/lot_suggestions',
                                   query_string={'q': keyword}).get_json()['items']
            self.assertEqual(hits, [])

        empty = self.client.get('/mes/api/production/lot_suggestions',
                                query_string={'q': ''}).get_json()
        self.assertEqual(empty['items'], [])

        quality = self.client.get('/mes/api/quality/lot_suggestions',
                                  query_string={'q': 'OPEN'}).get_json()
        self.assertEqual([item['lot_no'] for item in quality['items']], ['LOT-OPEN'])
        quality_closed = self.client.get('/mes/api/quality/lot_suggestions',
                                         query_string={'q': 'CLOSED'}).get_json()
        self.assertEqual(quality_closed['items'], [])

    def test_quality_pending_lots(self):
        self._create_plan(lot_no='LOT-PENDING', qty=100)
        self._create_plan(lot_no='LOT-DONE', qty=50)
        self._create_plan(lot_no='LOT-NOINBOUND', qty=100)
        self.client.post('/mes/api/production', json=self._production_payload(
            lot_no='LOT-PENDING', qty=60))
        self.client.post('/mes/api/quality', json=self._quality_payload(
            lot_no='LOT-PENDING', qty=10))
        self.client.post('/mes/api/production', json=self._production_payload(
            lot_no='LOT-DONE', qty=50))
        self.client.post('/mes/api/quality', json=self._quality_payload(
            lot_no='LOT-DONE', qty=50))

        res = self.client.get('/mes/api/quality/pending_lots')
        self.assertEqual(res.status_code, 200, res.get_json())
        items = {i['lot_no']: i for i in res.get_json()['items']}
        self.assertIn('LOT-PENDING', items)
        self.assertNotIn('LOT-DONE', items)
        self.assertNotIn('LOT-NOINBOUND', items)
        pending = items['LOT-PENDING']
        self.assertEqual(pending['plan_qty'], 100)
        self.assertEqual(pending['inbound_qty'], 60)
        self.assertEqual(pending['packed_qty'], 10)
        self.assertEqual(pending['remain_qty'], 90)
        self.assertEqual(pending['pno'], 'P-100')
        self.assertEqual(pending['vehicle_type'], 'V1')

        # 导出 Excel：内容与清单一致（此时 LOT-PENDING 尚未包装完）
        from io import BytesIO
        from openpyxl import load_workbook
        resp = self.client.get('/mes/api/quality/pending_lots/export')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('spreadsheetml', resp.content_type)
        wb = load_workbook(BytesIO(resp.data))
        ws = wb['待包装清单']
        rows = list(ws.values)
        self.assertEqual(rows[0][0], 'LOT NO')
        exported_lots = [r[0] for r in rows[1:]]
        self.assertIn('LOT-PENDING', exported_lots)
        self.assertNotIn('LOT-DONE', exported_lots)

        # 补包装至计划数后自动从清单消失
        self.client.post('/mes/api/quality', json=self._quality_payload(
            lot_no='LOT-PENDING', qty=90))
        items2 = {i['lot_no'] for i in self.client.get(
            '/mes/api/quality/pending_lots').get_json()['items']}
        self.assertNotIn('LOT-PENDING', items2)

        blocked = self.no_tenant_client.get('/mes/api/quality/pending_lots')
        self.assertEqual(blocked.status_code, 403)

    def test_plan_price_check(self):
        """计划登录单价提醒：未登录返回 registered=False，登录后 True。"""
        url = '/mes/api/plan/price_check'
        res = self.client.get(url, query_string={'pno': 'P-NO-PRICE', 'date': '2026-12-10'})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.get_json()['registered'])

        db.session.add(UnitPrice(effective_date=date(2026, 12, 1), pno='P-NO-PRICE',
                                 unit_price=12.5, currency='CNY', customer='A'))
        db.session.commit()
        res = self.client.get(url, query_string={'pno': 'P-NO-PRICE', 'date': '2026-12-10',
                                                 'tenant': 'A'})
        data = res.get_json()
        self.assertTrue(data['registered'])
        self.assertEqual(data['effective_date'], '2026-12-01')
        self.assertEqual(data['currency'], 'CNY')

    def test_mobile_pages(self):
        for key in ('production', 'quality'):
            resp = self.client.get(f'/mes/{key}/mobile')
            self.assertEqual(resp.status_code, 200)
            text = resp.get_data(as_text=True)
            self.assertIn('MES_MOBILE_CFG', text)
            self.assertIn('mes_mobile_common.js', text)
            self.assertIn('mes_' + key + '_mobile.js', text)
            self.assertIn('no-store', resp.headers.get('Cache-Control', ''))


if __name__ == '__main__':
    unittest.main(verbosity=2)
