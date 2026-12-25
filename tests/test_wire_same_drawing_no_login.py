# -*- coding: utf-8 -*-
"""same_drawing 在 LOT 登录资料缺失时的兄弟回路带入回归测试。

覆盖：
1) LOT 无 LotLoginInfo、但当前回路已有固化快照：反推品番/EO，仍能带出同图纸兄弟回路；
2) LOT 无登录资料、也无快照：回退原因 no_login，不误返回无关回路；
3) LOT 有登录资料：正常按 SetCode 带出兄弟回路（基线）。

运行：python tests/test_wire_same_drawing_no_login.py
"""

import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'wire-same-drawing-test'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.sub_list import SubList  # noqa: E402
from models.lot_login_info import LotLoginInfo  # noqa: E402
from models.wire_scan_detail import WireScanDetail  # noqa: E402

PART = '91801-XC990AH'
EO = 'b7'
SET_CODE = 'CN8HRF_IA142_5'


class WireSameDrawingNoLoginTestCase(unittest.TestCase):
    """登录资料缺失时仍应带出同图纸兄弟回路。"""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        admin = UserInfo(username='sd_admin', password=generate_password_hash('x'),
                         is_admin=True, is_active=True)
        db.session.add(admin)
        # 同图纸两个回路：IA143 与 IA142
        for circ in ('IA142', 'IA143'):
            db.session.add(SubList(SubPno=PART, EoKsc=EO, Circuit=circ,
                                   SetCode=SET_CODE, Wire='AVSS', Color='B',
                                   SQ=0.3, deleted=False, is_frozen=False,
                                   source_file='test.xlsx'))
        db.session.commit()

        self.client = self.app.test_client()
        with self.client.session_transaction() as s:
            s['user_id'] = admin.id
            s['_user_id'] = str(admin.id)
            s['is_admin'] = True
            s['username'] = admin.username

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def _get(self, lot, circuit):
        r = self.client.get(f'/wire/scan_entry/same_drawing?lot={lot}&circuit={circuit}')
        return r.get_json() or {}

    def test_no_login_but_snapshot_returns_sibling(self):
        """无登录资料 + 有当前回路快照：反推品番/EO 后带出兄弟回路。"""
        lot = 'QZSNAP1Q'
        db.session.add(WireScanDetail(lot_no=lot, circuit_no='IA143', part_no=PART,
                                      jx_eo=EO, set_code=SET_CODE, seq=0,
                                      wire='AVSS', color='B', sq='0.3'))
        db.session.commit()
        d = self._get(lot, 'IA143')
        self.assertTrue(d.get('success'), d)
        siblings = [x.get('circuit') for x in (d.get('circuits') or [])]
        self.assertIn('IA142', siblings, '同图纸兄弟回路应被带出')
        self.assertEqual(d.get('drawing'), SET_CODE)

    def test_no_login_no_snapshot_returns_no_login(self):
        """无登录资料也无快照：明确返回 no_login，不误带其他回路。"""
        d = self._get('QZNONE1Q', 'IA143')
        self.assertFalse(d.get('success'))
        self.assertEqual(d.get('reason'), 'no_login')

    def test_with_login_returns_sibling(self):
        """有登录资料：正常按 SetCode 带出兄弟回路（基线）。"""
        lot = 'QZLOGIN1'
        db.session.add(LotLoginInfo(lot_no=lot, part_no=PART, jx_eo=EO))
        db.session.commit()
        d = self._get(lot, 'IA143')
        self.assertTrue(d.get('success'), d)
        siblings = [x.get('circuit') for x in (d.get('circuits') or [])]
        self.assertIn('IA142', siblings)

    def test_snapshot_of_other_circuit_also_works(self):
        """快照只有同 LOT 其他回路（无当前回路）：仍能反推品番/EO 并带出兄弟。"""
        lot = 'QZSNAP2Q'
        db.session.add(WireScanDetail(lot_no=lot, circuit_no='IA147', part_no=PART,
                                      jx_eo=EO, set_code='CN8HRF_OTHER_1', seq=0))
        db.session.commit()
        d = self._get(lot, 'IA143')
        # 品番/EO 反推成功，能按当前回路查到同图纸 IA142
        self.assertTrue(d.get('success'), d)
        siblings = [x.get('circuit') for x in (d.get('circuits') or [])]
        self.assertIn('IA142', siblings)


if __name__ == '__main__':
    unittest.main(verbosity=2)
