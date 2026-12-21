# -*- coding: utf-8 -*-
"""计划登录 Excel 重复上传回归测试。

覆盖：
1) 普通用户重复上传同一 LOT（跨文件）不得新增重复计划；
2) 管理员重复上传同一 LOT 同样不得新增重复计划；
3) 具「同LOT多次计划登录」权限时允许同一 LOT 多次登录。

运行：python tests/test_mes_plan_upload_duplicate.py
"""

import io
import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'plan-upload-duplicate-test-only'

from openpyxl import Workbook  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.plan_login import PlanLogin  # noqa: E402
from models.rbac import PermissionGroup, GroupPermission, UserGroup  # noqa: E402
from utils.rbac_service import invalidate_user_permission_cache  # noqa: E402

UPLOAD_URL = '/mes/api/plan/upload'
LOT = 'QZ17724Q'
PNO = '91616-G6980'


class MesPlanUploadDuplicateTestCase(unittest.TestCase):
    """计划登录 Excel 跨文件重复上传判重。"""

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

        self.admin = self._add_user('plan_admin', is_admin=True)
        self.normal = self._add_user('plan_normal', tenant='外驻B')
        self._grant([self.normal.id], [
            'can_mes_plan', 'can_mes_plan_add', 'can_mes_plan_edit',
            'can_mes_plan_delete', 'can_mes_plan_download',
        ])
        invalidate_user_permission_cache()
        self.admin_client = self._client_for(self.admin)
        self.normal_client = self._client_for(self.normal)

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def _add_user(self, username, is_admin=False, tenant=None):
        user = UserInfo(username=username, password=generate_password_hash('x'),
                        is_admin=is_admin, is_active=True, tenant=tenant)
        db.session.add(user)
        db.session.commit()
        return user

    def _grant(self, user_ids, perm_codes, code='g_plan_upload'):
        group = PermissionGroup(name=code, code=code, is_active=True)
        db.session.add(group)
        db.session.flush()
        for code_value in perm_codes:
            db.session.add(GroupPermission(group_id=group.id, permission_code=code_value,
                                           effect='allow'))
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
    def _excel_file(lot=LOT, pno=PNO, qty=40, customer='外驻B'):
        wb = Workbook()
        ws = wb.active
        ws.append(['计划日期', 'LOT', '品番', '计划数量', '业体'])
        ws.append(['2026-12-21', lot, pno, qty, customer])
        stream = io.BytesIO()
        wb.save(stream)
        stream.seek(0)
        return stream

    def _upload(self, client, **kwargs):
        file = self._excel_file(**kwargs)
        return client.post(UPLOAD_URL,
                           data={'file': (file, 'plan.xlsx')},
                           content_type='multipart/form-data')

    def test_duplicate_upload_blocked_for_normal_user(self):
        """普通用户重复上传同一 LOT：第二次整行失败，不新增记录。"""
        first = self._upload(self.normal_client)
        first_data = first.get_json()
        self.assertEqual(first.status_code, 200, first_data)
        self.assertEqual(first_data['imported'], 1, first_data)

        second = self._upload(self.normal_client)
        second_data = second.get_json()
        self.assertEqual(second.status_code, 200, second_data)
        self.assertEqual(second_data['imported'], 0, second_data)
        self.assertEqual(second_data['failed'], 1, second_data)
        self.assertIn('已登录计划', second_data['errors'][0]['message'])
        self.assertEqual(PlanLogin.query.filter_by(lot_no=LOT).count(), 1)

    def test_duplicate_upload_blocked_for_admin(self):
        """管理员重复上传同一 LOT：管理员权限不绕过计划判重。"""
        first = self._upload(self.admin_client)
        self.assertEqual(first.get_json()['imported'], 1, first.get_json())

        second = self._upload(self.admin_client)
        second_data = second.get_json()
        self.assertEqual(second_data['imported'], 0, second_data)
        self.assertEqual(second_data['failed'], 1, second_data)
        self.assertEqual(PlanLogin.query.filter_by(lot_no=LOT).count(), 1)

    def test_duplicate_upload_blocked_even_with_multi_permission(self):
        """同LOT多次登录权限只放行手工新增，Excel 重复上传仍被拦截。"""
        self._grant([self.normal.id], ['can_mes_plan_multi'], code='g_plan_upload_multi')
        invalidate_user_permission_cache()

        first = self._upload(self.normal_client)
        second = self._upload(self.normal_client)
        self.assertEqual(first.get_json()['imported'], 1, first.get_json())
        self.assertEqual(second.get_json()['imported'], 0, second.get_json())
        self.assertEqual(PlanLogin.query.filter_by(lot_no=LOT).count(), 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
