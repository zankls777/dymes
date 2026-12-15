"""在线设备 API 端到端测试：心跳写入、汇总权限分流。

运行前提：无（使用测试配置的内存库）。
运行：python tests/test_online_api.py
"""
import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'online-api-test-only'

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
import utils.online_devices as od  # noqa: E402
from unittest.mock import patch  # noqa: E402


class OnlineApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        with od._lock:
            od._devices.clear()
        self.client = self.app.test_client()
        # 创建真实用户：_sync_flask_login_user 会按 user_id 查库补齐登录态
        with self.app.app_context():
            db.drop_all()
            db.create_all()
            admin = UserInfo(username='admin_online', password='x', is_admin=True)
            normal = UserInfo(username='user_online', password='x', is_admin=False)
            db.session.add_all([admin, normal])
            db.session.commit()
            self.admin_id, self.normal_id = admin.id, normal.id

    def _login(self, is_admin):
        uid = self.admin_id if is_admin else self.normal_id
        with self.client.session_transaction() as sess:
            sess['user_id'] = uid
            sess['username'] = 'admin_online' if is_admin else 'user_online'
            sess['is_admin'] = bool(is_admin)
        # 普通用户避开项目既有的「零权限账号拦截」，聚焦于在线接口的权限分流逻辑
        self._perm_patcher = patch('utils.permission_utils.get_user_permissions',
                                   return_value={'can_about': True})
        self._perm_patcher.start()
        self.addCleanup(self._perm_patcher.stop)

    def test_heartbeat_writes_device(self):
        resp = self.client.post('/api/online/heartbeat', json={
            'device_id': 'api-dev-1', 'page': '/wire/scan'
        })
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()['ok'])
        snap = od.snapshot()
        self.assertEqual(snap['count'], 1)
        self.assertEqual(snap['devices'][0]['page'], '/wire/scan')
        # 用户名来自服务端会话：未登录时为空
        self.assertEqual(snap['devices'][0]['username'], '')

    def test_heartbeat_requires_device_id(self):
        resp = self.client.post('/api/online/heartbeat', json={'page': '/'})
        self.assertEqual(resp.status_code, 400)

    def test_summary_requires_login(self):
        resp = self.client.get('/api/online/summary')
        self.assertEqual(resp.status_code, 401)  # 未登录被登录管理器拒绝

    def test_summary_non_admin_sees_count_only(self):
        od.heartbeat('dev-a', username='a', ip='1.1.1.1', page='/')
        od.heartbeat('dev-b', username='b', ip='2.2.2.2', page='/')
        self._login(is_admin=False)
        resp = self.client.get('/api/online/summary')
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()['data']
        self.assertEqual(data['count'], 2)
        self.assertEqual(data['devices'], [])  # 明细不外泄

    def test_summary_admin_sees_devices(self):
        od.heartbeat('dev-a', username='a', ip='1.1.1.1', page='/')
        self._login(is_admin=True)
        resp = self.client.get('/api/online/summary')
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()['data']
        self.assertEqual(data['count'], 1)
        self.assertEqual(len(data['devices']), 1)
        self.assertEqual(data['devices'][0]['ip'], '1.1.1.1')


if __name__ == '__main__':
    unittest.main()
