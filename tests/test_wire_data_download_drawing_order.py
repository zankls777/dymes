# -*- coding: utf-8 -*-
"""wire/data_download 与 Excel 导出顺序一致性回归测试。

验证同一 LOT 下不同图纸(SetCode)的兄弟回路聚合，以及「录入不全」补录行
回到所属图纸组；页面 /wire/scan_entry/data 与导出 /wire/scan_entry/download
共用 _wire_sort_records_by_drawing，顺序应一致。

运行：python tests/test_wire_data_download_drawing_order.py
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
os.environ['ADMIN_PASSWORD'] = 'wire-drawing-order-test'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.wire_scan_record import WireScanRecord  # noqa: E402
from models.wire_scan_detail import WireScanDetail  # noqa: E402
from utils.time_utils import get_utc8_time  # noqa: E402


class WireDataDownloadDrawingOrderTestCase(unittest.TestCase):
    """数据下载页面与 Excel 导出图纸组聚合回归。"""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()

        admin = UserInfo(username='wd_admin', password=generate_password_hash('x'),
                         is_admin=True, is_active=True)
        db.session.add(admin)
        db.session.commit()

        d = date(2026, 12, 23)
        # LOT-A：图纸 G1 有 RS2/RS10/补录 RS1；图纸 G2 有 RS4/补录 RS3
        # 补录行时间晚于 G2，但应回到各自图纸组内
        self._add_record('QZ18A13Q', 'RS10', 'M-01', d, '11:16:43')
        self._add_record('QZ18A13Q', 'RS2', 'M-02', d, '11:16:30')
        self._add_record('QZ18A13Q', 'RS4', 'M-03', d, '11:16:50')
        self._add_record('QZ18A13Q', 'RS1', None, d, '11:20:37', '录入不全')
        self._add_record('QZ18A13Q', 'RS3', None, d, '11:20:38', '录入不全')
        for circuit, set_code in [('RS1', 'G1'), ('RS2', 'G1'), ('RS10', 'G1'),
                                  ('RS3', 'G2'), ('RS4', 'G2')]:
            db.session.add(WireScanDetail(lot_no='QZ18A13Q', circuit_no=circuit,
                                          set_code=set_code, seq=0, wire='AVSS'))
        # 另一个 LOT 穿插在中间，验证 LOT 组间仍按批次先后
        self._add_record('QZ17A01Q', 'LB1', 'M-04', d, '11:20:37', '录入不全')
        db.session.add(WireScanDetail(lot_no='QZ17A01Q', circuit_no='LB1',
                                      set_code='G3', seq=0, wire='AVSS'))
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

    def _add_record(self, lot, circuit, machine, d, hms, remark=None):
        db.session.add(WireScanRecord(
            lot_no=lot, circuit_no=circuit, machine_no=machine, wire_qty=0,
            remark=remark,
            created_at=datetime.combine(d, datetime.strptime(hms, '%H:%M:%S').time()),
        ))

    def _page_order(self):
        r = self.client.get('/wire/scan_entry/data?start=2026-12-23&end=2026-12-23')
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        data = r.get_json()
        self.assertTrue(data['success'])
        return [(x['lot_no'], x['circuit_no']) for x in data['records']]

    def _export_order(self):
        r = self.client.get('/wire/scan_entry/download?start=2026-12-23&end=2026-12-23')
        self.assertEqual(r.status_code, 200, r.data[:200])
        from openpyxl import load_workbook
        wb = load_workbook(BytesIO(r.data))
        ws = wb.active
        return [(ws.cell(row, 4).value, ws.cell(row, 5).value)
                for row in range(2, ws.max_row + 1)]

    def test_drawing_group_order_matches_export(self):
        """同 LOT 同图纸兄弟回路连续，补录行回到所属图纸组；页面与导出顺序一致。"""
        expected = [
            ('QZ18A13Q', 'RS1'), ('QZ18A13Q', 'RS2'), ('QZ18A13Q', 'RS10'),
            ('QZ18A13Q', 'RS3'), ('QZ18A13Q', 'RS4'),
            ('QZ17A01Q', 'LB1'),
        ]
        self.assertEqual(self._page_order(), expected)
        self.assertEqual(self._export_order(), expected)


if __name__ == '__main__':
    unittest.main(verbosity=2)
