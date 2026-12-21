# -*- coding: utf-8 -*-
"""操作记录筛选与 MES 埋点测试。

覆盖：
1) /api/operation_logs 新增 username / target_type / keyword 筛选；
2) /api/operation_logs/filter_options 返回操作类型与目标类型；
3) /api/users 返回 full_name/department；
4) MES 单条/批量删除写入操作日志（含目标类型 mes）。

运行：python tests/test_operation_logs_filters.py
"""

import os
import sys
import unittest
from datetime import date, datetime

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'op-log-test-only'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.operation_log import OperationLog  # noqa: E402
from models.quality_check import QualityCheck  # noqa: E402


class OperationLogsFiltersTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()

        self.admin = UserInfo(username='admin', full_name='管理员',
                              password=generate_password_hash('x'),
                              is_admin=True, is_active=True)
        zhangsan = UserInfo(username='zhangsan', full_name='张三',
                            password=generate_password_hash('x'),
                            is_admin=False, is_active=True)
        db.session.add_all([self.admin, zhangsan])
        db.session.commit()
        self.zhangsan = zhangsan
        self.client = self.app.test_client()
        with self.client.session_transaction() as s:
            s['user_id'] = self.admin.id
            s['_user_id'] = str(self.admin.id)
            s['username'] = self.admin.username
            s['is_admin'] = True

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def _add_log(self, op_type, desc, username='admin', user_id=None,
                 target_type=None, target_name=None, ip=None):
        log = OperationLog(
            user_id=user_id if user_id is not None else self.admin.id,
            username=username, operation_type=op_type, operation_desc=desc,
            target_type=target_type, target_name=target_name,
            ip_address=ip or '127.0.0.1', created_at=datetime.now())
        db.session.add(log)
        db.session.commit()
        return log

    def test_filters(self):
        """操作人 / 目标类型 / 关键字筛选生效。"""
        self._add_log('login', '用户登录', username='admin',
                      target_type='user', target_name='admin')
        self._add_log('mes_delete', '删除品质检查记录 id=7', username='zhangsan',
                      user_id=self.zhangsan.id,
                      target_type='mes', target_name='品质检查', ip='10.0.0.5')

        # 按 username 模糊
        r = self.client.get('/api/operation_logs?username=zhang')
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(len(r.get_json()['logs']), 1)
        self.assertEqual(r.get_json()['logs'][0]['username'], 'zhangsan')

        # 按真实姓名模糊（关联账号 full_name）
        r = self.client.get('/api/operation_logs?username=张三')
        self.assertEqual(len(r.get_json()['logs']), 1)
        self.assertEqual(r.get_json()['logs'][0]['username'], 'zhangsan')

        # 按 target_type
        r = self.client.get('/api/operation_logs?target_type=mes')
        self.assertEqual(len(r.get_json()['logs']), 1)

        # 关键字命中描述
        r = self.client.get('/api/operation_logs?keyword=品质检查')
        self.assertEqual(len(r.get_json()['logs']), 1)

        # 关键字命中 IP
        r = self.client.get('/api/operation_logs?keyword=10.0.0.5')
        self.assertEqual(len(r.get_json()['logs']), 1)

    def test_filter_options(self):
        """筛选选项接口返回两类常量。"""
        r = self.client.get('/api/operation_logs/filter_options')
        self.assertTrue(r.get_json()['success'])
        self.assertIn('mes_batch_delete', r.get_json()['operation_types'])
        self.assertIn('mes', r.get_json()['target_types'])

    def test_users_api_enriched(self):
        """用户 API 返回姓名/部门。"""
        r = self.client.get('/api/users')
        u = r.get_json()['users'][0]
        self.assertEqual(u['username'], 'admin')
        self.assertEqual(u['full_name'], '管理员')
        self.assertIn('department', u)

    def test_mes_delete_writes_log(self):
        """MES 单条删除写入操作日志。"""
        row = QualityCheck(check_date=date(2026, 12, 10), pno='P-1', lot_no='L-1',
                           check_qty=10, operator='op', tenant='A')
        db.session.add(row)
        db.session.commit()
        r = self.client.delete(f'/mes/api/quality/{row.id}')
        self.assertEqual(r.status_code, 200)

        log = OperationLog.query.filter_by(operation_type='mes_delete').first()
        self.assertIsNotNone(log)
        self.assertEqual(log.target_type, 'mes')
        self.assertIn('quality', log.file_path)


if __name__ == '__main__':
    unittest.main(verbosity=2)
