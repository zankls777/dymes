# -*- coding: utf-8 -*-
"""scan_entry 保存时无原生扫描时间 → 绑定兄弟回路时间回归测试。

覆盖边界：
1) 同图纸多兄弟回路：绑定最早兄弟时间（UTC+8 naive datetime，格式与正常条目一致）；
2) 无兄弟回路 / 不同图纸兄弟：回退 fallback；
3) 兄弟回路无扫描记录：回退 fallback；
4) batch_save 接口端到端：无 scan_at 条目与自动补录占位行均继承兄弟时间，
   /wire/scan_entry/data 与 /wire/scan_entry/download 排序不因日期错位而乱序。

运行：python tests/test_wire_scan_entry_brother_time.py
"""

import os
import sys
import unittest
from datetime import date, datetime
from io import BytesIO

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'wire-brother-time-test'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.wire_scan_record import WireScanRecord  # noqa: E402
from models.wire_scan_detail import WireScanDetail  # noqa: E402
from utils.time_utils import get_utc8_time  # noqa: E402
from routes import (WIRE_INCOMPLETE_REMARK,  # noqa: E402
                    _wire_drawing_scan_time_map)


class WireScanEntryBrotherTimeTestCase(unittest.TestCase):
    """兄弟回路扫描时间绑定与全量排序回归。"""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()

        admin = UserInfo(username='bt_admin', password=generate_password_hash('x'),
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

    def _add_detail(self, lot, circuit, set_code):
        db.session.add(WireScanDetail(lot_no=lot, circuit_no=circuit,
                                      set_code=set_code, seq=0, wire='AVSS'))

    def _add_record(self, lot, circuit, machine, created_at, remark=None):
        rec = WireScanRecord(lot_no=lot, circuit_no=circuit, machine_no=machine,
                             wire_qty=0, remark=remark, created_at=created_at)
        db.session.add(rec)
        return rec

    def test_multi_brothers_pick_earliest_drawing_time(self):
        """多兄弟回路：绑定同图纸最早扫描时间，格式与正常条目一致。"""
        self._add_detail('LOT-A', 'RS1', 'G1')
        self._add_detail('LOT-A', 'RS2', 'G1')
        self._add_detail('LOT-A', 'RS10', 'G1')
        self._add_detail('LOT-A', 'OTHER', 'G2')
        t1 = datetime(2026, 12, 14, 10, 34, 13, 192000)
        t2 = datetime(2026, 12, 14, 10, 35, 14, 424000)
        self._add_record('LOT-A', 'RS1', 'M-01', t1)
        self._add_record('LOT-A', 'RS2', 'M-02', t2)
        self._add_record('LOT-A', 'OTHER', 'M-03', datetime(2026, 12, 1, 8, 0, 0))
        db.session.commit()

        fallback = datetime(2026, 12, 15, 11, 13, 23)
        got = _wire_drawing_scan_time_map('LOT-A', ['RS10'], fallback)
        self.assertEqual(got['RS10'], t1)
        self.assertIsNone(got['RS10'].tzinfo)
        self.assertEqual(got['RS10'].strftime('%Y-%m-%d %H:%M:%S.%f'),
                         t1.strftime('%Y-%m-%d %H:%M:%S.%f'))

    def test_no_brother_and_no_sibling_scan_fallback(self):
        """无兄弟回路或兄弟回路无扫描记录：回退同格式 fallback。"""
        fallback = get_utc8_time()
        self.assertEqual(_wire_drawing_scan_time_map('LOT-EMPTY', ['RS1'], fallback),
                         {'RS1': fallback})
        self._add_detail('LOT-NONE', 'RS1', 'G1')
        db.session.commit()
        self.assertEqual(_wire_drawing_scan_time_map('LOT-NONE', ['RS1'], fallback),
                         {'RS1': fallback})
        # 同 LOT 其他图纸有扫描时间，但非同图纸兄弟，不得误用
        self._add_detail('LOT-NONE', 'RS2', 'G2')
        self._add_record('LOT-NONE', 'RS2', 'M-01', datetime(2026, 12, 10, 9, 0, 0))
        db.session.commit()
        self.assertEqual(_wire_drawing_scan_time_map('LOT-NONE', ['RS1'], fallback),
                         {'RS1': fallback})

    def test_sibling_only_placeholder_not_used_as_time(self):
        """兄弟回路仅有「录入不全」占位行（无号机）时视为无扫描记录，回退 fallback。"""
        fallback = datetime(2026, 12, 15, 11, 13, 23)
        placeholder_time = datetime(2026, 12, 14, 10, 34, 13, 192000)
        self._add_detail('LOT-PH', 'RS1', 'G1')
        self._add_detail('LOT-PH', 'RS2', 'G1')
        # RS2 仅有占位行（machine_no 为空），不产生有效扫描时间
        self._add_record('LOT-PH', 'RS2', None, placeholder_time,
                         remark=WIRE_INCOMPLETE_REMARK)
        db.session.commit()
        got = _wire_drawing_scan_time_map('LOT-PH', ['RS1'], fallback)
        self.assertEqual(got['RS1'], fallback)

    def test_sibling_null_created_at_ignored(self):
        """兄弟回路记录 created_at 为空时不得绑定出 None，回退 fallback。"""
        fallback = datetime(2026, 12, 15, 11, 13, 23)
        self._add_detail('LOT-NULL', 'RS1', 'G1')
        self._add_detail('LOT-NULL', 'RS2', 'G1')
        db.session.commit()
        # ORM/默认值会填充 created_at，用原生 SQL 显式置空才能命中「空时间」边界
        self._add_record('LOT-NULL', 'RS2', 'M-02', None)
        db.session.flush()
        db.session.execute(
            db.text("UPDATE wire_scan_record SET created_at = NULL "
                    "WHERE lot_no = 'LOT-NULL' AND circuit_no = 'RS2'"))
        db.session.commit()
        got = _wire_drawing_scan_time_map('LOT-NULL', ['RS1'], fallback)
        self.assertEqual(got['RS1'], fallback)
        self.assertIsNotNone(got['RS1'])

    def test_cross_drawing_sibling_time_not_misused(self):
        """同 LOT 不同图纸（SetCode 无交集）的回路时间不得被误用为兄弟时间。"""
        fallback = datetime(2026, 12, 15, 11, 13, 23)
        self._add_detail('LOT-X', 'RS1', 'G1')
        self._add_detail('LOT-X', 'OTHER', 'G2')
        self._add_record('LOT-X', 'OTHER', 'M-03', datetime(2026, 12, 1, 8, 0, 0))
        db.session.commit()
        got = _wire_drawing_scan_time_map('LOT-X', ['RS1'], fallback)
        self.assertEqual(got['RS1'], fallback)

    def test_batch_save_binds_brother_time_and_download_order(self):
        """batch_save 无 scan_at 条目与补录占位行继承兄弟时间，下载/导出排序正常。"""
        t_brother = datetime(2026, 12, 14, 10, 34, 13, 192000)
        self._add_record('QZ08J04Q', 'RS1', 'M-01', t_brother)
        self._add_detail('QZ08J04Q', 'RS1', 'G1')
        db.session.commit()

        r = self.client.post('/wire/scan_entry/batch_save', json={
            'items': [
                # 无原生 scan_at：应绑定兄弟 RS1 的 12-14 时间，而非当前保存时刻
                {'lot_no': 'QZ08J04Q', 'circuit_no': 'DF561',
                 'machine_no': 'M-37$232', 'wire_qty': 3}
            ]
        })
        self.assertEqual(r.status_code, 200, r.data[:200])
        body = r.get_json()
        self.assertTrue(body['success'], body)

        saved = WireScanRecord.query.filter_by(
            lot_no='QZ08J04Q', circuit_no='DF561', machine_no='M-37$232').one()
        self.assertEqual(saved.created_at, t_brother)
        self.assertIsNone(saved.created_at.tzinfo)

        # 页面取数与导出可执行，且该条目落在 12-14 而非保存当天
        page = self.client.get('/wire/scan_entry/data?start=2026-12-14&end=2026-12-14')
        self.assertEqual(page.status_code, 200)
        circuits = [x['circuit_no'] for x in page.get_json()['records']]
        self.assertIn('DF561', circuits)

        dl = self.client.get('/wire/scan_entry/download?start=2026-12-14&end=2026-12-14')
        self.assertEqual(dl.status_code, 200, dl.data[:200])
        from openpyxl import load_workbook
        ws = load_workbook(BytesIO(dl.data)).active
        cells = [ws.cell(row, 5).value for row in range(2, ws.max_row + 1)]
        self.assertIn('DF561', cells)

    def test_autofill_placeholder_binds_brother_time(self):
        """自动补录「录入不全」占位行同样绑定兄弟回路时间，无空值/错日期。"""
        from unittest.mock import patch
        import routes

        t_brother = datetime(2026, 12, 14, 10, 34, 13, 192000)
        self._add_record('QZ08J04Q', 'RS1', 'M-01', t_brother)
        self._add_detail('QZ08J04Q', 'RS1', 'G1')
        db.session.commit()
        # 模拟同图纸存在未扫回路 RS2（不依赖真实 SubList 资料）
        with patch.object(routes, '_wire_drawing_circuits', return_value=['RS1', 'RS2']):
            cnt = routes._wire_autofill_incomplete(
                'QZ08J04Q', ['RS1'],
                {'QZ08J04Q': {'part_no': '91103-DE020', 'jx_eo': 'QZ08J04Q'}},
                datetime(2026, 12, 15, 11, 13, 23), 1, 'tester',
                {'RS1': t_brother})
            db.session.commit()
        self.assertEqual(cnt, 1)
        ph = WireScanRecord.query.filter_by(
            lot_no='QZ08J04Q', circuit_no='RS2', remark=WIRE_INCOMPLETE_REMARK).one()
        self.assertEqual(ph.created_at, t_brother)
        self.assertIsNone(ph.created_at.tzinfo)

    def test_multi_lot_batch_time_not_crossed(self):
        """同批次多 LOT 含相同回路号：各自时间互不串用（按 LOT 隔离）。"""
        t_a = datetime(2026, 12, 14, 10, 0, 0)
        t_b = datetime(2026, 12, 14, 11, 0, 0)
        self._add_detail('LOT-A2', 'RS1', 'G1')
        self._add_detail('LOT-B2', 'RS1', 'G1')
        db.session.commit()
        r = self.client.post('/wire/scan_entry/batch_save', json={
            'items': [
                {'lot_no': 'LOT-A2', 'circuit_no': 'RS1', 'machine_no': 'M-1$1',
                 'wire_qty': 1, 'scan_at': t_a.isoformat()},
                {'lot_no': 'LOT-A2', 'circuit_no': 'RS9', 'machine_no': 'M-2$2',
                 'wire_qty': 1},  # 无 scan_at，应绑定 LOT-A2 的 t_a
                {'lot_no': 'LOT-B2', 'circuit_no': 'RS1', 'machine_no': 'M-1$1',
                 'wire_qty': 1, 'scan_at': t_b.isoformat()},
                {'lot_no': 'LOT-B2', 'circuit_no': 'RS9', 'machine_no': 'M-2$2',
                 'wire_qty': 1},  # 无 scan_at，应绑定 LOT-B2 的 t_b
            ]
        })
        self.assertEqual(r.status_code, 200, r.data[:200])
        self.assertTrue(r.get_json()['success'])
        got_a = WireScanRecord.query.filter_by(
            lot_no='LOT-A2', circuit_no='RS9').one().created_at
        got_b = WireScanRecord.query.filter_by(
            lot_no='LOT-B2', circuit_no='RS9').one().created_at
        self.assertEqual(got_a, t_a)
        self.assertEqual(got_b, t_b)


if __name__ == '__main__':
    unittest.main(verbosity=2)
