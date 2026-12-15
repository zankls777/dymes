"""使用临时数据库目录运行，避免污染生产库。"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP_DB = os.path.join(tempfile.gettempdir(), 'bom3_wire_detail_test.db')
os.environ['SQLITE_PATH'] = TMP_DB

from app import create_app
from db import db
from models.lot_login_info import LotLoginInfo
from models.sub_list import SubList
from models.user_info import UserInfo

app = create_app()
app.config['TESTING'] = True
app.config['WTF_CSRF_ENABLED'] = False

with app.app_context():
    db.create_all()
    user = UserInfo(username='tester_e2e', password='test', is_admin=True)
    db.session.add(user)
    db.session.add(LotLoginInfo(lot_no='QY233D01', part_no='RF725', jx_eo='D1'))
    db.session.add(SubList(SubPno='RF725', EoKsc='D1', Circuit='RF725',
                           Wire='AV', Color='W', SQ='0.30', source_file='sub.csv',
                           is_frozen=True, deleted=False))
    db.session.commit()
    uid = user.id

client = app.test_client()
with client.session_transaction() as sess:
    sess['user_id'] = uid
    sess['is_admin'] = True

from unittest.mock import patch
with patch('routes._get_file_resource_pairs_set', return_value=set()):
    resp = client.get('/wire/scan_entry/circuit_detail?lot=QY233D01&circuit=RF725')
data = resp.get_json()
assert data.get('success') and not data.get('not_found'), data
assert data.get('detail') and data['detail'][0]['wire'] == 'AV', data
print('PASS: detail returned', len(data['detail']), 'rows; wire=', data['detail'][0]['wire'])
