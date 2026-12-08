# -*- coding: utf-8 -*-
"""扫描录入服务端草稿（/wire/scan_entry/draft）回归测试。

覆盖：写入→换会话读取（跨设备恢复）→过期清理→空清单/显式删除。
运行：python tests/test_wire_scan_draft.py
"""

import os
import sys
import unittest
from datetime import timedelta

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'scan-draft-test-only'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.wire_scan_draft import WireScanDraft  # noqa: E402
from utils.time_utils import get_utc8_time  # noqa: E402

DRAFT_URL = '/wire/scan_entry/draft'


class WireScanDraftTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        admin = UserInfo(
            username='scan_draft_admin',
            password=generate_password_hash('test-password'),
            is_admin=True,
            is_active=True,
        )
        db.session.add(admin)
        db.session.commit()
        self.admin_id = admin.id
        self.client = self._login_client()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def _login_client(self):
        """模拟一次登录会话；多次调用等价于不同设备登录同一账号。"""
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['user_id'] = self.admin_id
            session['_user_id'] = str(self.admin_id)
            session['username'] = 'scan_draft_admin'
            session['is_admin'] = True
        return client

    @staticmethod
    def _items():
        return [
            {'tmpId': 'p1', 'lot_no': 'QZ02A14Q', 'circuit_no': 'RS122',
             'machine_no': 'M-01$1', 'wire_qty': 2, 'scan_at': '2026-12-08 10:00:00',
             'created_by_name': '张三', 'junk_field': '应被清洗'},
            {'tmpId': 'p2', 'lot_no': 'QZ047B6Q', 'circuit_no': 'RS201',
             'machine_no': '', 'wire_qty': 1},
        ]

    def test_save_and_restore_on_other_device(self):
        """写入草稿后，另一个登录会话（换设备）能读取同一份清单。"""
        resp = self.client.post(DRAFT_URL, json={'items': self._items()})
        data = resp.get_json()
        self.assertEqual(resp.status_code, 200, data)
        self.assertTrue(data['success'], data)
        self.assertEqual(data['item_count'], 2)
        # 2 小时滑动有效期：剩余秒数应接近 7200
        self.assertGreater(data['remaining_seconds'], 7100)
        self.assertLessEqual(data['remaining_seconds'], 7200)

        other_device = self._login_client()
        data = other_device.get(DRAFT_URL).get_json()
        self.assertTrue(data['success'], data)
        self.assertEqual(data['item_count'], 2)
        self.assertEqual([it['lot_no'] for it in data['items']],
                         ['QZ02A14Q', 'QZ047B6Q'])
        # 非白名单字段被清洗，数量按整数保存
        self.assertNotIn('junk_field', data['items'][0])
        self.assertEqual(data['items'][0]['wire_qty'], 2)

    def test_write_refreshes_expiry(self):
        """再次写入重新计时 2 小时（滑动续期）。"""
        self.client.post(DRAFT_URL, json={'items': self._items()})
        draft = WireScanDraft.query.filter_by(user_id=self.admin_id).one()
        draft.expires_at = get_utc8_time() + timedelta(minutes=5)
        db.session.commit()

        data = self.client.post(DRAFT_URL, json={'items': self._items()[:1]}).get_json()
        self.assertEqual(data['item_count'], 1)
        self.assertGreater(data['remaining_seconds'], 7100)
        self.assertEqual(WireScanDraft.query.filter_by(user_id=self.admin_id).count(), 1)

    def test_expired_draft_cleaned_on_read(self):
        """过期草稿读取时惰性清理，返回空清单。"""
        self.client.post(DRAFT_URL, json={'items': self._items()})
        draft = WireScanDraft.query.filter_by(user_id=self.admin_id).one()
        draft.expires_at = get_utc8_time() - timedelta(seconds=1)
        db.session.commit()

        data = self.client.get(DRAFT_URL).get_json()
        self.assertEqual(data['items'], [])
        self.assertEqual(data['remaining_seconds'], 0)
        self.assertIsNone(WireScanDraft.query.filter_by(user_id=self.admin_id).first())

    def test_delete_and_empty_items_clear_draft(self):
        """DELETE 与空 items 均等价于删除草稿。"""
        self.client.post(DRAFT_URL, json={'items': self._items()})
        data = self.client.delete(DRAFT_URL).get_json()
        self.assertEqual(data['item_count'], 0)
        self.assertIsNone(WireScanDraft.query.filter_by(user_id=self.admin_id).first())

        self.client.post(DRAFT_URL, json={'items': self._items()})
        data = self.client.post(DRAFT_URL, json={'items': []}).get_json()
        self.assertEqual(data['item_count'], 0)
        self.assertIsNone(WireScanDraft.query.filter_by(user_id=self.admin_id).first())

    def test_invalid_items_rejected(self):
        """items 不是数组时返回 400，避免脏数据写入。"""
        resp = self.client.post(DRAFT_URL, json={'items': 'not-a-list'})
        self.assertEqual(resp.status_code, 400)

    def test_anonymous_denied(self):
        """未登录会话不能读取草稿。"""
        resp = self.app.test_client().get(DRAFT_URL)
        self.assertIn(resp.status_code, (302, 401))


if __name__ == '__main__':
    unittest.main()
