# -*- coding: utf-8 -*-
"""scan_entry 重复录入拦截规则回归测试。

规则：同 LOT + 回路号 只允许录入一次，重复回路一律禁止（不区分号机）。
- batch_save：库内已有该回路，或批次内重复回路，均被跳过；
- scan_machine：同 LOT + 回路号 已入库时返回 duplicate 拦截。

运行：python tests/test_wire_scan_entry_dedup.py
"""

import os
import sys
import unittest
from datetime import datetime

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'wire-dedup-test'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.wire_scan_record import WireScanRecord  # noqa: E402


class WireScanEntryDedupTestCase(unittest.TestCase):
    """重复录入拦截：同 LOT + 回路号 唯一。"""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        admin = UserInfo(username='dd_admin', password=generate_password_hash('x'),
                         is_admin=True, is_active=True)
        db.session.add(admin)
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

    def _save(self, items):
        return self.client.post('/wire/scan_entry/batch_save', json={'items': items})

    def test_same_circuit_diff_machine_blocked(self):
        """同 LOT 同回路、号机不同：第二台号机被跳过，回路只保留一条。"""
        r = self._save([
            {'lot_no': 'LOT-D1', 'circuit_no': 'RS1', 'machine_no': 'M-01$1',
             'wire_qty': 2, 'scan_at': datetime(2026, 12, 20, 9, 0, 0).isoformat()},
            {'lot_no': 'LOT-D1', 'circuit_no': 'RS1', 'machine_no': 'M-02$2',
             'wire_qty': 3, 'scan_at': datetime(2026, 12, 20, 9, 1, 0).isoformat()},
        ])
        self.assertEqual(r.status_code, 200, r.data[:300])
        self.assertTrue(r.get_json()['success'])
        rows = WireScanRecord.query.filter_by(lot_no='LOT-D1', circuit_no='RS1').all()
        self.assertEqual(len(rows), 1, '同回路只允许一条记录')
        # 批次内去重：同回路仅保留最后一条（逆序扫描时首次出现者即列表末尾）
        self.assertEqual(rows[0].machine_no, 'M-02$2')

    def test_same_circuit_resave_skipped(self):
        """同 LOT + 回路号 再次保存：被跳过，不新增。"""
        item = {'lot_no': 'LOT-D2', 'circuit_no': 'RS2', 'machine_no': 'M-03$3',
                'wire_qty': 1, 'scan_at': datetime(2026, 12, 20, 9, 0, 0).isoformat()}
        self.assertTrue(self._save([item]).get_json()['success'])
        r2 = self._save([dict(item, machine_no='M-09$9', wire_qty=5)])
        self.assertEqual(r2.status_code, 200, r2.data[:300])
        self.assertTrue(r2.get_json()['success'])
        rows = WireScanRecord.query.filter_by(lot_no='LOT-D2').all()
        self.assertEqual(len(rows), 1, '同回路重复保存不应新增记录')
        self.assertEqual(rows[0].wire_qty, 1)

    def test_batch_internal_dup_keeps_one(self):
        """同批次内同 LOT 同回路重复：仅保留一条（数量取最后填写）。"""
        r = self._save([
            {'lot_no': 'LOT-D3', 'circuit_no': 'RS3', 'machine_no': 'M-04$4',
             'wire_qty': 1, 'scan_at': '2026-12-20T09:00:00'},
            {'lot_no': 'LOT-D3', 'circuit_no': 'RS3', 'machine_no': 'M-08$8',
             'wire_qty': 9, 'scan_at': '2026-12-20T09:02:00'},
        ])
        self.assertEqual(r.status_code, 200, r.data[:300])
        rows = WireScanRecord.query.filter_by(lot_no='LOT-D3').all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].wire_qty, 9, '批次内重复保留最后一条（数量以最终填写为准）')

    def test_different_lot_same_circuit_allowed(self):
        """不同 LOT 的同名回路：互不影响，均可入库。"""
        r = self._save([
            {'lot_no': 'LOT-D6', 'circuit_no': 'RS6', 'machine_no': 'M-10$1',
             'wire_qty': 1, 'scan_at': '2026-12-20T09:00:00'},
            {'lot_no': 'LOT-D7', 'circuit_no': 'RS6', 'machine_no': 'M-10$1',
             'wire_qty': 2, 'scan_at': '2026-12-20T09:01:00'},
        ])
        self.assertEqual(r.status_code, 200, r.data[:300])
        self.assertEqual(WireScanRecord.query.filter_by(lot_no='LOT-D6').count(), 1)
        self.assertEqual(WireScanRecord.query.filter_by(lot_no='LOT-D7').count(), 1)

    def test_scan_machine_duplicate_blocked(self):
        """scan_machine 接口：同 LOT + 回路号 已入库时返回 duplicate 拦截。"""
        # LOT 固定 8 位（与后端 WIRE_LOT_LEN 一致）；回路行用于继承回路号
        db.session.add(WireScanRecord(lot_no='QZD4A01Q', circuit_no='RS4',
                                      machine_no=None, wire_qty=0,
                                      created_at=datetime(2026, 12, 20, 8, 59, 0)))
        db.session.add(WireScanRecord(lot_no='QZD4A01Q', circuit_no='RS4',
                                      machine_no='M-05$5', wire_qty=1,
                                      created_at=datetime(2026, 12, 20, 9, 0, 0)))
        db.session.commit()
        # 即使传不同号机，也因同回路而拦截
        r = self.client.post('/wire/scan_entry/scan_machine',
                             json={'content': 'QZD4A01QM-07$7'})
        body = r.get_json()
        self.assertFalse(body['success'])
        self.assertTrue(body.get('duplicate'))
        self.assertIn('不能重复录入', body['error'])
        self.assertEqual(WireScanRecord.query.filter(
            WireScanRecord.lot_no == 'QZD4A01Q',
            WireScanRecord.machine_no.isnot(None)).count(), 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
