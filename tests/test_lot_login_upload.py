"""LOT Excel 重复导入补齐空字段的回归测试。"""

import io
import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'lot-upload-test-only'

from openpyxl import Workbook  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.lot_login_info import LotLoginInfo  # noqa: E402
from models.user_info import UserInfo  # noqa: E402


class LotLoginUploadTestCase(unittest.TestCase):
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
            username='lot_upload_admin',
            password=generate_password_hash('test-password'),
            is_admin=True,
            is_active=True,
        )
        db.session.add(admin)
        db.session.commit()
        self.admin_id = admin.id
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session['user_id'] = admin.id
            session['_user_id'] = str(admin.id)
            session['username'] = admin.username
            session['is_admin'] = True

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    @staticmethod
    def _excel_file(rows):
        wb = Workbook()
        ws = wb.active
        ws.append(['车种', 'ITEM名', '品番', '京信EO', 'LOT NO', '入荷数量'])
        for row in rows:
            ws.append(row)
        stream = io.BytesIO()
        wb.save(stream)
        stream.seek(0)
        return stream

    def _upload(self, rows):
        return self.client.post(
            '/wire/lot_login/upload',
            data={'file': (self._excel_file(rows), 'lot_login.xlsx')},
            content_type='multipart/form-data',
        )

    def test_duplicate_lot_fills_only_missing_fields(self):
        db.session.add(LotLoginInfo(
            lot_no='QZ047B6Q', part_no='91895-J6030', quantity=0,
            source='excel', created_by=self.admin_id,
        ))
        db.session.commit()

        response = self._upload([
            ['JA_PE2', 'FRDR_LH', '91895-J6030', 'a6', 'QZ047B6Q', 50],
            ['AD_FL', 'FRONT', '91280-F2240', 'c6', 'QZ02A14Q', 20],
        ])
        data = response.get_json()

        self.assertEqual(response.status_code, 200, data)
        self.assertTrue(data['success'], data)
        self.assertEqual(data['imported_count'], 1)
        self.assertEqual(data['duplicate_count'], 1)
        self.assertEqual(data['updated_count'], 1)

        old = LotLoginInfo.query.filter_by(lot_no='QZ047B6Q').one()
        self.assertEqual(
            (old.vehicle_type, old.item_name, old.part_no, old.jx_eo, old.quantity),
            ('JA_PE2', 'FRDR_LH', '91895-J6030', 'a6', 50),
        )
        new = LotLoginInfo.query.filter_by(lot_no='QZ02A14Q').one()
        self.assertEqual(
            (new.vehicle_type, new.item_name, new.jx_eo, new.quantity),
            ('AD_FL', 'FRONT', 'c6', 20),
        )

        # 再次上传不覆盖已有非空值，避免覆盖人工修正
        response = self._upload([
            ['OTHER', 'OTHER_ITEM', 'OTHER-PART', 'b1', 'QZ047B6Q', 99],
        ])
        data = response.get_json()
        self.assertTrue(data['success'], data)
        self.assertEqual(data['updated_count'], 0)
        db.session.refresh(old)
        self.assertEqual(
            (old.vehicle_type, old.item_name, old.part_no, old.jx_eo, old.quantity),
            ('JA_PE2', 'FRDR_LH', '91895-J6030', 'a6', 50),
        )


if __name__ == '__main__':
    unittest.main()
