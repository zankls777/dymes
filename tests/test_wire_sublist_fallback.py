"""使用临时数据库目录运行，避免污染生产库。"""
import os
import sys
import tempfile
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP_DB = os.path.join(tempfile.gettempdir(), 'bom3_wire_sublist_test.db')
os.environ['SQLITE_PATH'] = TMP_DB

from app import create_app
from db import db
from models.sub_list import SubList
from routes import _wire_sublist_circuit_rows

app = create_app()
app.config['TESTING'] = True

with app.app_context():
    db.create_all()
    db.session.add(SubList(SubPno='RF725', EoKsc='D1', Circuit='RF725',
                           Wire='AV', Color='W', SQ='0.30', source_file='test.csv',
                           is_frozen=True, deleted=False))
    db.session.commit()

    with patch('routes._get_file_resource_pairs_set', return_value=set()):
        rows = _wire_sublist_circuit_rows('RF725', 'D1', 'RF725')
    assert rows, '缓存为空时仍应命中 SubList 冻结资料'
    assert getattr(rows[0], 'is_frozen', False), '期望命中冻结资料'
    print('rows:', len(rows), '| wire:', rows[0].Wire, '| frozen:', rows[0].is_frozen)

print('PASS: file_info 缓存为空时仍能拉取冻结资料')
