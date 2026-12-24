# -*- coding: utf-8 -*-
"""数据下载页 / Excel 导出排序与返回状态判定回归测试。

覆盖：
1. 严格按扫描时间正序（created_at ASC，id 兜底），空时间排最后；
2. 页面 /wire/scan_entry/data 与导出 /wire/scan_entry/download 顺序一致；
3. 返回确认记录存在但时间为空时仍判定「已返回」，不得误判为未返回。

运行：python tests/test_wire_download_excel_sort.py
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
os.environ['ADMIN_PASSWORD'] = 'wire-dl-sort-test'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.wire_scan_record import WireScanRecord  # noqa: E402
from models.wire_return_confirm import WireReturnConfirm  # noqa: E402


class WireDownloadSortAndReturnTestCase(unittest.TestCase):
    """下载页时间排序与返回状态判定回归。"""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        admin = UserInfo(username='dl_admin', password=generate_password_hash('x'),
                         is_admin=True, is_active=True)
        db.session.add(admin)
        db.session.commit()

        d = date(2026, 12, 23)
        # 故意打乱写入顺序，验证按时间正序而非插入顺序
        self._add('LOT-A', 'RS10', 'M-01', d, '11:16:43')
        self._add('LOT-A', 'RS2', 'M-02', d, '11:16:30')
        self._add('LOT-B', 'LB1', 'M-03', d, '11:20:37')
        self._add('LOT-A', 'RS4', 'M-04', d, '11:16:50')
        db.session.commit()

        self.client = self.app.test_client()
        with self.client.session_transaction() as s:
            s['user_id'] = admin.id
            s['is_admin'] = True

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def _add(self, lot, circuit, machine, d, hms):
        db.session.add(WireScanRecord(
            lot_no=lot, circuit_no=circuit, machine_no=machine, wire_qty=0,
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

    def test_strict_time_ascending_and_consistent(self):
        """页面与导出均按扫描时间正序，顺序完全一致。"""
        expected = [
            ('LOT-A', 'RS2'),    # 11:16:30
            ('LOT-A', 'RS10'),   # 11:16:43
            ('LOT-A', 'RS4'),    # 11:16:50
            ('LOT-B', 'LB1'),    # 11:20:37
        ]
        self.assertEqual(self._page_order(), expected)
        self.assertEqual(self._export_order(), expected)

    def test_null_time_sorted_last(self):
        """空 created_at 的记录排在最后，不顶到最前造成错位。"""
        from routes import _wire_time_sort_key
        from types import SimpleNamespace

        def rec(rid, ts):
            return SimpleNamespace(id=rid, created_at=ts)

        records = [
            rec(3, None),
            rec(1, datetime(2026, 12, 23, 11, 16, 30)),
            rec(2, datetime(2026, 12, 23, 11, 16, 43)),
            rec(4, None),
        ]
        ordered = sorted(records, key=_wire_time_sort_key)
        self.assertEqual([r.id for r in ordered], [1, 2, 3, 4],
                         '空时间应排最后，非空按时间正序')

    def test_returned_when_confirm_time_is_null(self):
        """返回确认记录时间为空时，页面与导出仍判定「已返回」。"""
        db.session.add(WireReturnConfirm(lot_no='LOT-A', circuit_no='RS2',
                                         wire_qty=2, matched=True))
        db.session.commit()
        cli_id = WireReturnConfirm.query.filter_by(
            lot_no='LOT-A', circuit_no='RS2').one().id
        # 显式清空时间，模拟时间字段缺失的历史数据
        db.session.execute(db.text(
            "UPDATE wire_return_confirm SET created_at = NULL, updated_at = NULL "
            f"WHERE id = {cli_id}"))
        db.session.commit()

        r = self.client.get('/wire/scan_entry/data?start=2026-12-23&end=2026-12-23')
        payload = r.get_json()
        self.assertIn('LOT-A|RS2', payload['return_confirmed'],
                      '确认记录存在时必须在映射中保留键')

        from openpyxl import load_workbook
        xls = self.client.get('/wire/scan_entry/download?start=2026-12-23&end=2026-12-23')
        ws = load_workbook(BytesIO(xls.data)).active
        rows = {}
        for row in range(2, ws.max_row + 1):
            rows[(ws.cell(row, 4).value, ws.cell(row, 5).value)] = ws.cell(row, 15).value
        self.assertEqual(rows[('LOT-A', 'RS2')], '已返回')


if __name__ == '__main__':
    unittest.main(verbosity=2)
