# -*- coding: utf-8 -*-
"""返回确认列表四列（规格/颜色/长度/配线区分）回填回归测试。

覆盖：
1. LOT 快照只盖章了品番、缺 EO 时，_wire_build_lot_info 会回查登录资料补齐 EO；
2. _wire_return_backfill_fields 能用已固化的线束明细快照回填历史记录并持久化。

运行：python tests/test_wire_return_backfill.py
"""

import os
import sys
import unittest
from types import SimpleNamespace

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'wrc-backfill-test-only'

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.lot_login_info import LotLoginInfo  # noqa: E402
from models.wire_return_confirm import WireReturnConfirm  # noqa: E402
from models.wire_scan_detail import WireScanDetail  # noqa: E402
from models.wire_scan_record import WireScanRecord  # noqa: E402


class WireReturnBackfillTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def test_build_lot_info_fills_missing_eo(self):
        """扫描快照只有品番时，从 LOT 登录资料补齐 EO。"""
        from routes import _wire_build_lot_info

        db.session.add(LotLoginInfo(lot_no='QZ01A01Q', part_no='P-001',
                                    jx_eo='D1', vehicle_type='JA_PE2'))
        db.session.commit()

        # 模拟历史扫描记录：只固化了品番，EO/车种为空
        record = SimpleNamespace(lot_no='QZ01A01Q', part_no='P-001',
                                 jx_eo='', vehicle_type='')
        lot_info = _wire_build_lot_info([record], ['QZ01A01Q'])

        self.assertEqual(lot_info['QZ01A01Q']['jx_eo'], 'D1')
        self.assertEqual(lot_info['QZ01A01Q']['vehicle_type'], 'JA_PE2')

    def test_backfill_fills_four_columns(self):
        """已有明细快照时，历史记录的空字段被回填并提交入库。"""
        from routes import _wire_return_backfill_fields

        db.session.add(LotLoginInfo(lot_no='QZ02B02Q', part_no='P-002',
                                    jx_eo='D2', vehicle_type='JA_PE2'))
        # 扫描记录同样缺 EO，验证与 LOT 登录资料回查的联动
        db.session.add(WireScanRecord(lot_no='QZ02B02Q', circuit_no='RS122',
                                      machine_no='M-01$1', wire_qty=3,
                                      part_no='P-002', jx_eo=''))
        # 已固化的线束明细快照：规格/颜色/长度/配线区分齐全
        db.session.add(WireScanDetail(lot_no='QZ02B02Q', circuit_no='RS122',
                                      part_no='P-002', jx_eo='D2', seq=0,
                                      sq='0.5', color='R', length_cut2='100',
                                      remark1='TW-01', rel1='A', rel2='B'))
        record = WireReturnConfirm(lot_no='QZ02B02Q', circuit_no='RS122',
                                   part_no='P-002', wire_qty=3, matched=True)
        db.session.add(record)
        db.session.commit()

        updated = _wire_return_backfill_fields([record])
        self.assertEqual(updated, 1)

        db.session.expire_all()
        saved = WireReturnConfirm.query.filter_by(lot_no='QZ02B02Q').first()
        # 规格统一两位小数：0.5 -> 0.50
        self.assertEqual(saved.spec, '0.50')
        self.assertEqual(saved.color, 'R')
        self.assertEqual(saved.length, '100')
        self.assertEqual(saved.div_type, 'TW')

    def test_backfill_skips_unmatched(self):
        """未匹配记录不回填，避免无意义查询与误写。"""
        from routes import _wire_return_backfill_fields

        record = WireReturnConfirm(lot_no='QZ03C03Q', circuit_no='RS300',
                                   matched=False)
        db.session.add(record)
        db.session.commit()

        self.assertEqual(_wire_return_backfill_fields([record]), 0)


if __name__ == '__main__':
    unittest.main()
