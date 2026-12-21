# -*- coding: utf-8 -*-
"""白名单运维任务页面测试。

覆盖：
1) 未登录 / 非管理员无法访问页面和 API；
2) 预演/执行只能传白名单 task_id；
3) 执行必须携带有效且一次性的确认令牌；
4) 执行调用固定脚本与固定参数，不接受前端注入参数。

运行：python tests/test_ops_tasks.py
"""

import os
import sys
import unittest
from unittest import mock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'ops-task-test-only'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
import routes_ops  # noqa: E402


class OpsTasksTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        routes_ops._confirm_tokens.clear()

        self.admin = self._add_user('ops_admin', is_admin=True)
        self.normal = self._add_user('ops_normal', is_admin=False)
        self.admin_client = self._client_for(self.admin)
        self.normal_client = self._client_for(self.normal)
        self.anon_client = self.app.test_client()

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

    def test_access_control(self):
        """页面与 API 仅管理员可访问。"""
        self.assertEqual(self.admin_client.get('/ops/tasks').status_code, 200)
        self.assertEqual(self.normal_client.get('/ops/tasks').status_code, 403)
        self.assertEqual(self.anon_client.get('/ops/tasks').status_code, 302)
        self.assertEqual(self.normal_client.get('/ops/api/tasks').status_code, 403)
        self.assertEqual(self.anon_client.get('/ops/api/tasks').status_code, 401)

    def test_preview_uses_fixed_params_and_rejects_unknown_task(self):
        """预演调用脚本不带写库参数；未知任务被拒。"""
        with mock.patch.object(routes_ops, '_run_script',
                               return_value=(True, '', 'preview-output')) as run:
            resp = self.admin_client.post('/ops/api/preview',
                                          json={'task_id': 'cleanup_plan_duplicates'})
            self.assertTrue(resp.get_json()['success'])
            args = run.call_args[0]
            self.assertEqual(args[1], [], '预演不得带任何写库参数')
            self.assertEqual(args[2], 300)

        resp = self.admin_client.post('/ops/api/preview', json={'task_id': 'rm -rf /'})
        self.assertEqual(resp.status_code, 400)

    def test_run_requires_one_time_token(self):
        """执行必须有令牌；令牌一次性；参数来自服务端白名单。"""
        payload = {'task_id': 'cleanup_plan_duplicates', 'token': 'fake'}
        resp = self.admin_client.post('/ops/api/run', json=payload)
        self.assertEqual(resp.status_code, 400)

        with mock.patch.object(routes_ops, '_run_script',
                               return_value=(True, '', 'done')) as run:
            token_resp = self.admin_client.post('/ops/api/confirm-token',
                                                json={'task_id': 'cleanup_plan_duplicates'})
            token = token_resp.get_json()['token']
            resp = self.admin_client.post('/ops/api/run',
                                          json={'task_id': 'cleanup_plan_duplicates',
                                                'token': token})
            self.assertTrue(resp.get_json()['success'])
            args = run.call_args[0]
            self.assertEqual(args[0], 'scripts/cleanup_plan_duplicates.py')
            self.assertEqual(args[1], ['--apply'])

            # 同一令牌不可复用
            resp = self.admin_client.post('/ops/api/run',
                                          json={'task_id': 'cleanup_plan_duplicates',
                                                'token': token})
            self.assertEqual(resp.status_code, 400)

    def test_non_admin_cannot_get_token(self):
        """非管理员无法申请执行令牌。"""
        resp = self.normal_client.post('/ops/api/confirm-token',
                                       json={'task_id': 'cleanup_plan_duplicates'})
        self.assertEqual(resp.status_code, 403)


if __name__ == '__main__':
    unittest.main(verbosity=2)
