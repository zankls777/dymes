# -*- coding: utf-8 -*-
"""wire/data_download 页面与 Excel 导出全量排序回归测试。

改为严格按扫描时间正序后：
- 列表与导出均按 created_at 升序（最早在前），同时间按 id 稳定排序；
- 空时间排最后，无排序异常、条目错位；
- 页面 /wire/scan_entry/data 与导出 /wire/scan_entry/download 顺序完全一致；
- 同 LOT 兄弟回路因时间相邻，自然连续展示。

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


class WireDataDownloadOrderTestCase(unittest.TestCase):
    """数据下载页面与 Excel 导出时间排序回归。"""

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
        # 同 LOT 兄弟回路扫描时间相邻；另一 LOT 穿插在中间
        self._add('QZ18A13Q', 'RS10', 'M-01', d, '11:16:43')
        self._add('QZ18A13Q', 'RS2', 'M-02', d, '11:16:30')
        self._add('QZ17A01Q', 'LB1', None, d, '11:20:37', '录入不全')
        self._add('QZ18A13Q', 'RS4', 'M-03', d, '11:16:50')
        self._add('QZ18A13Q', 'RS1', None, d, '11:17:05', '录入不全')
        db.session.commit()

        self.client = self.app.test_client()
        with self.client.session_transaction() as s:
            s['user_id'] = admin.id
            s['is_admin'] = True

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def _add(self, lot, circuit, machine, d, hms, remark=None):
        db.session.add(WireScanRecord(
            lot_no=lot, circuit_no=circuit, machine_no=machine, wire_qty=0,
            remark=remark,
            created_at=datetime.combine(d, datetime.strptime(hms, '%H:%M:%S').time())))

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
        ws = load_workbook(BytesIO(r.data)).active
        return [(ws.cell(row, 4).value, ws.cell(row, 5).value)
                for row in range(2, ws.max_row + 1)]

    def test_time_order_matches_export(self):
        """页面与导出严格按时间正序；补录行按自身时间插入，不再被归类重排。"""
        expected = [
            ('QZ18A13Q', 'RS2'),    # 11:16:30
            ('QZ18A13Q', 'RS10'),   # 11:16:43
            ('QZ18A13Q', 'RS4'),    # 11:16:50
            ('QZ18A13Q', 'RS1'),    # 11:17:05 补录行
            ('QZ17A01Q', 'LB1'),    # 11:20:37
        ]
        self.assertEqual(self._page_order(), expected)
        self.assertEqual(self._export_order(), expected)

    def test_same_lot_siblings_stay_adjacent(self):
        """同 LOT 兄弟回路因时间相邻自然连续展示，不被其他 LOT 打断。"""
        order = self._page_order()
        lots = [lot for lot, _ in order]
        self.assertEqual(lots.count('QZ18A13Q'), 4)
        # 同 LOT 的记录必须连续成块
        first = lots.index('QZ18A13Q')
        last = len(lots) - 1 - lots[::-1].index('QZ18A13Q')
        self.assertEqual(last - first + 1, 4)


if __name__ == '__main__':
    unittest.main(verbosity=2)
