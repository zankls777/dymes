# -*- coding: utf-8 -*-
"""补线打端子规格两位小数（3 / 3.0 / 3.00 等价）回归测试。

覆盖：
1) _wire_fmt_sq / _wire_join_sq 展示格式化与归一化去重；
2) 压高登陆 Excel 导入：同批 3 与 3.00 只插一条，且不与库内历史 3.00 重复；
3) 压高登陆列表/下载接口输出统一为 3.00。
运行：python tests/test_wire_spec_format.py
"""

import io
import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'spec-format-test-only'

from openpyxl import Workbook, load_workbook  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from models.wire_crimp_login import WireCrimpLogin  # noqa: E402
from routes import _wire_fmt_sq, _wire_join_sq, _wire_norm_sq  # noqa: E402

UPLOAD_URL = '/wire/crimp_login/upload'
DATA_URL = '/wire/crimp_login/data'
DOWNLOAD_URL = '/wire/crimp_login/download'


def _build_excel(rows):
    """生成压高登陆上传用 xlsx（表头与模板一致）。"""
    wb = Workbook()
    ws = wb.active
    ws.append(['回路号', '线质', '规格/颜色', '端子名', '号机名', '压高', 'LOT'])
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


class SpecFormatUnitTestCase(unittest.TestCase):
    """纯函数：展示格式化与归一化去重。"""

    def test_fmt_two_decimals(self):
        for raw in ('3', '3.0', '3.00', ' 3 '):
            self.assertEqual(_wire_fmt_sq(raw), '3.00', raw)
        self.assertEqual(_wire_fmt_sq('0.5'), '0.50')
        self.assertEqual(_wire_fmt_sq('0.50R'), '0.50R')  # 带后缀原样
        self.assertEqual(_wire_fmt_sq(''), '')
        self.assertEqual(_wire_fmt_sq(None), '')

    def test_norm_equivalence(self):
        # 匹配链路：三种写法归一化后必须一致
        self.assertEqual(_wire_norm_sq('3'), _wire_norm_sq('3.0'))
        self.assertEqual(_wire_norm_sq('3'), _wire_norm_sq('3.00'))

    def test_join_dedupe(self):
        self.assertEqual(_wire_join_sq(['3', '3.0', '3.00', '0.5']), '3.00/0.50')
        self.assertIsNone(_wire_join_sq([]))
        self.assertIsNone(_wire_join_sq(['', None]))


class CrimpLoginSpecFormatTestCase(unittest.TestCase):
    """接口级：导入去重 + 列表/下载输出两位小数。"""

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
            username='spec_fmt_admin',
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
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['user_id'] = self.admin_id
            session['_user_id'] = str(self.admin_id)
            session['username'] = 'spec_fmt_admin'
            session['is_admin'] = True
        return client

    def _upload(self, rows):
        buf = _build_excel(rows)
        resp = self.client.post(
            UPLOAD_URL,
            data={'file': (buf, 'spec.xlsx')},
            content_type='multipart/form-data',
        )
        return resp.get_json()

    @staticmethod
    def _row(sq):
        # 端子/压高为双值单元格，按换行拆分
        return ('RS122', 'AVSS', f'{sq}/B', 'T1\nT2', 'M-01$1', '1.2\n1.3', 'LOT01')

    def test_upload_dedupe_and_format(self):
        # 同批 3 / 3.0 / 3.00 视为同一规格，只插一条且入库即 3.00
        data = self._upload([self._row('3'), self._row('3.0'), self._row('3.00')])
        self.assertTrue(data['success'], data)
        self.assertEqual(data['inserted'], 1, data)
        self.assertEqual(data['duplicates'], 2, data)
        self.assertEqual(WireCrimpLogin.query.count(), 1)
        self.assertEqual(WireCrimpLogin.query.one().sq, '3.00')

    def test_upload_skips_history_variant(self):
        # 库内历史写法 3.00，再传 3 不得重复插入
        db.session.add(WireCrimpLogin(
            circuit_no='RS122', machine_no='M-01', wire='AVSS', color='B',
            sq='3.00', tml1='T1', tml2='T2', strip1='1.2', strip2='1.3',
            created_by=self.admin_id))
        db.session.commit()
        data = self._upload([self._row('3')])
        self.assertTrue(data['success'], data)
        self.assertEqual(data['inserted'], 0, data)
        self.assertEqual(data['skipped'], 1, data)
        self.assertEqual(WireCrimpLogin.query.count(), 1)

    def test_data_and_download_two_decimals(self):
        # 历史库内 3 / 3.0 写法，列表与下载均输出 3.00
        db.session.add(WireCrimpLogin(
            circuit_no='RS122', machine_no='M-01', wire='AVSS', color='B',
            sq='3', tml1='T1', tml2='T2', strip1='1.2', strip2='1.3',
            created_by=self.admin_id))
        db.session.commit()

        payload = self.client.get(DATA_URL).get_json()
        self.assertTrue(payload['success'], payload)
        self.assertEqual(payload['rows'][0]['sq'], '3.00')

        resp = self.client.get(DOWNLOAD_URL)
        self.assertEqual(resp.status_code, 200)
        ws = load_workbook(io.BytesIO(resp.data)).active
        self.assertEqual(str(ws.cell(row=2, column=5).value), '3.00')


if __name__ == '__main__':
    unittest.main()
