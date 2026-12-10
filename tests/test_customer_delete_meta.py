# -*- coding: utf-8 -*-
"""删除业体后用户管理下拉不再显示、并解除用户残留绑定的回归测试。

覆盖：
1) 删除业体后 /api/user-mgmt/meta 的 tenants 不再包含该业体；
2) 删除业体时联动清理用户 tenant / tenant_scope 残留绑定；
3) 删除不存在的业体返回 404；
4) 已绑定但已失效的业体不再作为可选候选（前端另有回显兜底）。

运行：python tests/test_customer_delete_meta.py
"""

import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'customer-delete-meta-test-only'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.customer import Customer  # noqa: E402
from utils.tenant_scope import user_tenants  # noqa: E402


class CustomerDeleteMetaTestCase(unittest.TestCase):
    """删除业体与用户管理下拉/绑定的一致性。"""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()

        self.admin = UserInfo(username='admin_x', password=generate_password_hash('x'),
                              is_admin=True, is_active=True)
        db.session.add(self.admin)
        # 用户同时绑定「保留业体」与「待删业体」
        self.user = UserInfo(username='worker', password=generate_password_hash('x'),
                             is_admin=False, is_active=True,
                             tenant='保留业体', tenant_scope='保留业体,待删业体')
        db.session.add(self.user)
        db.session.add_all([
            Customer(cust_code='KEEP', cust_name='保留业体', is_active=True, sort_no=1),
            Customer(cust_code='DEL', cust_name='待删业体', is_active=True, sort_no=2),
        ])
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

    def _meta_tenants(self):
        return self.client.get('/api/user-mgmt/meta').get_json().get('tenants', [])

    def _del_id(self, name):
        return Customer.query.filter_by(cust_name=name).one().id

    def test_meta_excludes_deleted_after_delete(self):
        """删除业体后 meta.tenants 不再包含该业体。"""
        self.assertIn('待删业体', self._meta_tenants())
        resp = self.client.delete('/mes/api/customers/admin/%d' % self._del_id('待删业体'))
        self.assertTrue(resp.get_json()['success'])
        tenants = self._meta_tenants()
        self.assertNotIn('待删业体', tenants)
        self.assertIn('保留业体', tenants)

    def test_delete_strips_user_binding(self):
        """删除业体后，用户残留绑定被解除。"""
        self.client.delete('/mes/api/customers/admin/%d' % self._del_id('待删业体'))
        db.session.expire_all()
        u = db.session.get(UserInfo, self.user.id)
        self.assertNotIn('待删业体', user_tenants(u))
        self.assertIn('保留业体', user_tenants(u))

    def test_delete_missing_returns_404(self):
        """删除不存在的业体返回 404。"""
        resp = self.client.delete('/mes/api/customers/admin/999999')
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(resp.get_json()['success'])

    def test_legacy_binding_not_in_candidates(self):
        """历史残留绑定（无有效主数据）不再作为可选候选返回。"""
        # 直接写入一个不在 Customer 主数据中的残留绑定
        self.user.tenant = '幽灵业体'
        self.user.tenant_scope = '保留业体,幽灵业体'
        db.session.commit()
        tenants = self._meta_tenants()
        self.assertNotIn('幽灵业体', tenants)


if __name__ == '__main__':
    unittest.main(verbosity=2)
