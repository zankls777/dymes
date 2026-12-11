# -*- coding: utf-8 -*-
"""成品管理搜索行为回归测试。

验证：
1. /products 搜索按钮走 AJAX（模板含异步加载函数、表格/分页容器 id），
   不再用 window.location.href 做搜索跳转；
2. 后端按 part_number 等参数正确过滤，异步拉取的 HTML 即为筛选结果。

运行：python tests/test_products_search.py
"""

import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'products-search-test-only'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.finished_product import FinishedProduct  # noqa: E402


class ProductsSearchTestCase(unittest.TestCase):
    """成品搜索无刷新与后端过滤回归。"""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()

        admin = UserInfo(username='p_admin', password=generate_password_hash('x'),
                         is_admin=True, is_active=True)
        db.session.add(admin)
        db.session.commit()
        db.session.add_all([
            FinishedProduct(vehicle_name='车A', part_number='PN-ALPHA',
                            lot_number='LOT-A1', quantity=10),
            FinishedProduct(vehicle_name='车B', part_number='PN-BETA',
                            lot_number='LOT-B1', quantity=20),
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

    def test_template_uses_ajax_search(self):
        """模板包含异步加载函数与局部刷新容器，搜索按钮不再整页跳转。"""
        with open(os.path.join(PROJECT_ROOT, 'templates', 'products.html'),
                  encoding='utf-8') as fh:
            html = fh.read()
        self.assertIn('id="productsTableBody"', html)
        self.assertIn('id="productsPaginationNav"', html)
        self.assertIn('function loadProducts(', html)
        self.assertIn('function applyFilter()', html)
        # 搜索函数体内不应再用 location.href 跳转
        start = html.index('function applyFilter()')
        block = html[start:start + 400]
        self.assertNotIn('location.href', block)

    def test_backend_filters_part_number(self):
        """异步拉取 /products?part_number=... 仅返回匹配成品。"""
        r = self.client.get('/products?part_number=PN-ALPHA')
        self.assertEqual(r.status_code, 200)
        body = r.get_data(as_text=True)
        self.assertIn('PN-ALPHA', body)
        self.assertNotIn('PN-BETA', body)


if __name__ == '__main__':
    unittest.main()
