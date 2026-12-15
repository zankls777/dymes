"""wire/data_download 车种别与 sublist 同源回归测试。

验证：
1. 新扫码固化快照时，车种别取 SubList.VehicleType；
2. 历史快照缺车种时，_wire_load_snapshot_map 按 (品番,EO,回路) 补查 SubList 车种并写回 lot_info。

运行：python tests/test_wire_data_download_vehicle.py
"""

import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'ddl-vehicle-test-only'

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.sub_list import SubList  # noqa: E402
from models.wire_scan_detail import WireScanDetail  # noqa: E402


class WireDataDownloadVehicleTestCase(unittest.TestCase):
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

    def test_store_snapshot_takes_sublist_vehicle(self):
        """固化快照时车种别直接取 SubList.VehicleType。"""
        from routes import _wire_store_snapshot

        sub = SubList(SubPno='P-100', EoKsc='D1', VehicleType='JA_SUBLIST',
                      Circuit='RS122', source_file='x.xls', deleted=False,
                      is_frozen=False)
        db.session.add(sub)
        db.session.commit()

        _wire_store_snapshot('QZ01A01Q', 'RS122', 'P-100', 'D1', [sub])
        db.session.commit()

        saved = WireScanDetail.query.filter_by(lot_no='QZ01A01Q', circuit_no='RS122').first()
        self.assertEqual(saved.vehicle_type, 'JA_SUBLIST')

    def test_history_snapshot_backfills_sublist_vehicle(self):
        """历史快照无固化车种时，按 (品番,EO,回路) 补查 SubList 车种并写回 lot_info。"""
        from routes import _wire_load_snapshot_map

        db.session.add(SubList(SubPno='P-200', EoKsc='D2', VehicleType='RF_FROM_SUBLIST',
                               Circuit='RS300', source_file='y.xls', deleted=False,
                               is_frozen=False))
        # 历史快照：仅有明细，vehicle_type 为空
        db.session.add(WireScanDetail(lot_no='QZ02B02Q', circuit_no='RS300',
                                      part_no='P-200', jx_eo='D2', seq=0,
                                      wire='AVSS', color='R', sq='0.5'))
        db.session.commit()

        lot_info = {'QZ02B02Q': {'part_no': 'P-200', 'jx_eo': 'D2',
                                 'vehicle_type': 'OLD_LOT_VEHICLE'}}
        subl, subl_by_lot = _wire_load_snapshot_map(
            lot_info, {'QZ02B02Q': {'RS300'}}, lazy_heal=False)

        self.assertEqual(lot_info['QZ02B02Q']['vehicle_type'], 'RF_FROM_SUBLIST')
        detail = subl_by_lot['QZ02B02Q|RS300'][0]
        self.assertEqual(detail['vehicle_type'], 'RF_FROM_SUBLIST')


if __name__ == '__main__':
    unittest.main()
