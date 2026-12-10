"""MES 单价按业体绑定回归测试。

覆盖：
1) 同一品番+生效日期允许 A/B 业体不同单价，重复业体价被拦截；
2) 非管理员单价列表仅见本业体；
3) 生产入库 LOT 反查按 LOT 计划业体取价；
4) 历史空业体通用价仅在无精确业体价时回退；
5) 旧模板无业体列时按授权业体回填；
6) 单价用户可访问业体下拉接口。

运行：python tests/test_mes_price_customer.py
"""

import io
import os
import sys
import unittest
from datetime import date

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'price-customer-test-only'

from openpyxl import Workbook  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.plan_login import PlanLogin  # noqa: E402
from models.unit_price import UnitPrice  # noqa: E402
from models.rbac import PermissionGroup, GroupPermission, UserGroup  # noqa: E402
from utils.rbac_service import invalidate_user_permission_cache  # noqa: E402

PRICE_URL = '/mes/api/price'
LOOKUP_URL = '/mes/api/production/lot_lookup'
TODAY = date.today().isoformat()


class MesPriceCustomerTestCase(unittest.TestCase):
    """单价业体绑定接口级回归。"""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        cls.ctx = cls.app.app_context()
        cls.ctx.push()

    @classmethod
    def tearDownClass(cls):
        db.session.remove()
        cls.ctx.pop()

    def setUp(self):
        db.drop_all()
        db.create_all()
        invalidate_user_permission_cache()
        self.admin = self._add_user('price_admin', tenant=None, is_admin=True)
        self.user_a = self._add_user('price_a', tenant='A')
        self.user_b = self._add_user('price_b', tenant='B')
        self._grant([self.user_a.id, self.user_b.id], [
            'can_mes_price', 'can_mes_price_add', 'can_mes_price_edit', 'can_mes_price_delete',
            'can_mes_plan', 'can_mes_production', 'can_mes_production_unmask',
        ])
        invalidate_user_permission_cache()
        self.admin_client = self._client_for(self.admin)
        self.client_a = self._client_for(self.user_a)
        self.client_b = self._client_for(self.user_b)

    def tearDown(self):
        db.session.remove()

    def _add_user(self, username, tenant=None, is_admin=False):
        user = UserInfo(
            username=username,
            password=generate_password_hash('test-password'),
            is_admin=is_admin,
            is_active=True,
            tenant=tenant,
        )
        db.session.add(user)
        db.session.commit()
        return user

    def _grant(self, user_ids, perm_codes):
        group = PermissionGroup(name='g_price', code='g_price', is_active=True)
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
    def _price_payload(pno='P-001', customer='A', unit_price=10, day=None):
        return {
            'pno': pno, 'effective_date': day or TODAY,
            'unit_price': unit_price, 'currency': 'CNY', 'customer': customer,
        }

    def _add_price(self, client, payload):
        resp = client.post(PRICE_URL, json=payload)
        return resp.status_code, resp.get_json()

    def test_price_customer_isolation_and_duplicate(self):
        """同品番同日不同业体不同价；重复同键被拦截；列表按业体隔离。"""
        status_a, data_a = self._add_price(self.admin_client, self._price_payload(customer='A', unit_price=10))
        self.assertEqual(status_a, 200, data_a)
        status_b, data_b = self._add_price(self.admin_client, self._price_payload(customer='B', unit_price=20))
        self.assertEqual(status_b, 200, data_b)
        status_dup, data_dup = self._add_price(self.admin_client, self._price_payload(customer='A', unit_price=30))
        self.assertEqual(status_dup, 400, data_dup)

        items_a = self.client_a.get(PRICE_URL).get_json()['items']
        items_b = self.client_b.get(PRICE_URL).get_json()['items']
        items_admin = self.admin_client.get(PRICE_URL).get_json()['items']
        self.assertEqual({r['pno'] for r in items_a}, {'P-001'})
        self.assertEqual(len(items_a), 1)
        self.assertEqual(len(items_b), 1)
        self.assertEqual(len(items_admin), 2)

    def test_create_requires_customer(self):
        """新增单价必须绑定业体。"""
        payload = self._price_payload(customer='')
        status, data = self._add_price(self.admin_client, payload)
        self.assertEqual(status, 400, data)
        self.assertIn('业体', data.get('message', ''))

    def test_production_lookup_uses_lot_tenant(self):
        """生产入库 LOT 反查按 LOT 计划业体取价。"""
        self._add_price(self.admin_client, self._price_payload(customer='A', unit_price=10))
        self._add_price(self.admin_client, self._price_payload(customer='B', unit_price=20))
        db.session.add_all([
            PlanLogin(pno='P-001', lot_no='LOT-A', plan_qty=10, plan_date=date.today(), customer='A'),
            PlanLogin(pno='P-001', lot_no='LOT-B', plan_qty=10, plan_date=date.today(), customer='B'),
        ])
        db.session.commit()

        resp_a = self.client_a.get(LOOKUP_URL, query_string={'lot_no': 'LOT-A'})
        resp_b = self.client_b.get(LOOKUP_URL, query_string={'lot_no': 'LOT-B'})
        self.assertEqual(resp_a.status_code, 200, resp_a.get_json())
        self.assertEqual(resp_b.status_code, 200, resp_b.get_json())
        self.assertEqual(float(resp_a.get_json()['data']['unit_price']), 10)
        self.assertEqual(float(resp_b.get_json()['data']['unit_price']), 20)

        admin_resp_a = self.admin_client.get(LOOKUP_URL,
                                             query_string={'lot_no': 'LOT-A', 'tenant': 'A'})
        admin_resp_b = self.admin_client.get(LOOKUP_URL,
                                             query_string={'lot_no': 'LOT-B', 'tenant': 'B'})
        self.assertEqual(float(admin_resp_a.get_json()['data']['unit_price']), 10)
        self.assertEqual(float(admin_resp_b.get_json()['data']['unit_price']), 20)

    def test_general_price_fallback(self):
        """无精确业体价时回退历史空业体通用价，不串用其他业体价。"""
        general = self._price_payload(customer='', unit_price=99)
        general['effective_date'] = date.today()
        db.session.add(UnitPrice(**general))
        db.session.commit()
        db.session.add(PlanLogin(pno='P-001', lot_no='LOT-A', plan_qty=10,
                                 plan_date=date.today(), customer='A'))
        db.session.commit()

        resp = self.client_a.get(LOOKUP_URL, query_string={'lot_no': 'LOT-A'})
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertEqual(float(resp.get_json()['data']['unit_price']), 99)

    def test_price_user_can_load_customer_options(self):
        """仅具备单价权限的用户也能加载业体下拉，且仅返回授权业体。"""
        from models.customer import Customer
        db.session.add_all([
            Customer(cust_code='A', cust_name='CUSTOMER_A', is_active=True, sort_no=1),
            Customer(cust_code='B', cust_name='CUSTOMER_B', is_active=True, sort_no=2),
        ])
        db.session.commit()
        # 测试用户 tenant 为 A/B，因此用主数据名与 tenant 对齐
        self.user_a.tenant = 'CUSTOMER_A'
        db.session.commit()
        invalidate_user_permission_cache()

        resp = self.client_a.get('/mes/api/customers')
        data = resp.get_json()
        self.assertEqual(resp.status_code, 200, data)
        self.assertTrue(data['success'], data)
        self.assertEqual([c['cust_name'] for c in data['items']], ['CUSTOMER_A'])

    def test_excel_import_customer_and_old_template(self):
        """新模板按业体导入；旧模板无业体列时非管理员回填授权业体。"""
        new_file = self._excel_file([
            ['生效日期', '品番', '单价', '币种', '业体'],
            [TODAY, 'P-001', 10, 'CNY', 'A'],
            [TODAY, 'P-001', 20, 'CNY', 'B'],
        ])
        resp = self.admin_client.post('/mes/api/price/upload',
                                      data={'file': (new_file, 'price.xlsx')},
                                      content_type='multipart/form-data')
        data = resp.get_json()
        self.assertEqual(resp.status_code, 200, data)
        self.assertTrue(data['success'], data)
        self.assertEqual(data['imported'], 2)
        self.assertEqual(data['failed'], 0)
        self.assertEqual(UnitPrice.query.filter_by(pno='P-001').count(), 2)

        old_file = self._excel_file([
            ['生效日期', '品番', '单价', '币种'],
            [TODAY, 'P-002', 30, 'CNY'],
        ])
        resp = self.client_a.post('/mes/api/price/upload',
                                  data={'file': (old_file, 'price_old.xlsx')},
                                  content_type='multipart/form-data')
        data = resp.get_json()
        self.assertEqual(resp.status_code, 200, data)
        self.assertTrue(data['success'], data)
        self.assertEqual(data['imported'], 1)
        self.assertEqual(data['failed'], 0)
        self.assertEqual(UnitPrice.query.filter_by(pno='P-002').one().customer, 'A')

    @staticmethod
    def _excel_file(rows):
        wb = Workbook()
        ws = wb.active
        for row in rows:
            ws.append(row)
        stream = io.BytesIO()
        wb.save(stream)
        stream.seek(0)
        return stream


if __name__ == '__main__':
    unittest.main()
