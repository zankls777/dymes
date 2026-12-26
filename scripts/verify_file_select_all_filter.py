# -*- coding: utf-8 -*-
"""验证 file_management 全选接口在 show_frozen=true&search_eo=b2 筛选下的口径。

验证目标：全选只选中当前筛选范围内的数据，不选中筛选外的数据。

运行方式：
    python scripts/verify_file_select_all_filter.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app_factory import create_app        # noqa: E402
from app_factory import db                # noqa: E402
from models.file_info import FileInfo     # noqa: E402
from models.user_info import UserInfo      # noqa: E402

app = create_app()
app.config['TESTING'] = True
QUERY = 'show_frozen=true&search_eo=b2'
failures = []


def check(name, cond, detail=''):
    print(('  [PASS] ' if cond else '  [FAIL] ') + name + (f'  {detail}' if detail else ''))
    if not cond:
        failures.append(name)


def ids_of(sql_filter=None):
    """按条件取文件ID集合（必须在 app_context 内调用）。"""
    query = FileInfo.query
    if sql_filter is not None:
        query = query.filter(sql_filter)
    return {f.id for f in query.all()}


with app.app_context():
    admin = UserInfo.query.filter_by(is_admin=True).first()
    uid, uname = admin.id, admin.username

    expected = ids_of(db.and_(FileInfo.is_frozen == True,  # noqa: E712
                              FileInfo.eo.ilike('%b2%')))
    total_all = FileInfo.query.count()
    expected_active = ids_of(FileInfo.is_frozen == False)  # noqa: E712
    expected_all = ids_of()
    # 不满足筛选条件的对照样本：非冻结 或 EO 不含 b2
    not_match = ids_of(db.or_(FileInfo.is_frozen == False,  # noqa: E712
                              FileInfo.eo.is_(None),
                              ~FileInfo.eo.ilike('%b2%')))

print(f'库中文件总数: {total_all}')
print(f'满足 show_frozen=true & search_eo=b2 的期望条数: {len(expected)}')
print(f'不满足条件的对照样本条数: {len(not_match)}')

client = app.test_client()
with client.session_transaction() as sess:
    sess['user_id'] = uid
    sess['username'] = uname
    sess['is_admin'] = True

print('\n=== 1. /api/files/ids 全选ID接口 ===')
r = client.get(f'/api/files/ids?{QUERY}')
data = r.get_json()
ids = set(data.get('file_ids') or [])
print(f'  返回 status={r.status_code} 条数={len(ids)}')
print(f'  回显 filters={data.get("filters")}')
check('接口返回成功', r.status_code == 200 and data.get('success') is True)
check('选中集合与筛选条件完全一致', ids == expected, f'实际{len(ids)} / 期望{len(expected)}')
check('未混入筛选外的数据', not (ids & not_match), f'交集={len(ids & not_match)}')
check('未选中全部文件', len(ids) < total_all, f'{len(ids)} < {total_all}')
with app.app_context():
    all_frozen = all(f.is_frozen for f in FileInfo.query.filter(
        FileInfo.id.in_(ids)).all()) if ids else True
check('选中项全部是冻结文件', all_frozen)

print('\n=== 2. /api/files/all_slim 精简列表接口（批量删除展示用）===')
r = client.get(f'/api/files/all_slim?{QUERY}')
data = r.get_json()
slim_ids = {item['id'] for item in (data.get('items') or [])}
print(f'  返回 status={r.status_code} 条数={len(slim_ids)}')
check('接口返回成功', r.status_code == 200 and data.get('success') is True)
check('与 ids 接口口径一致', slim_ids == ids, f'{len(slim_ids)} vs {len(ids)}')
check('选中项全部为冻结文件', all(i['is_frozen'] for i in (data.get('items') or [])))

print('\n=== 3. 其它筛选组合回归 ===')
r = client.get('/api/files/ids')
default_ids = set(r.get_json().get('file_ids') or [])
check('默认视图=仅活跃文件', default_ids == expected_active,
      f'{len(default_ids)} vs {len(expected_active)}')

r = client.get('/api/files/ids?show_frozen=all')
all_ids = set(r.get_json().get('file_ids') or [])
check('show_frozen=all=全部文件', all_ids == expected_all,
      f'{len(all_ids)} vs {len(expected_all)}')

r = client.get('/api/files/ids?eo=b2&show_frozen=true')
legacy_ids = set(r.get_json().get('file_ids') or [])
check('旧短参数名 eo 兼容', legacy_ids == expected, f'{len(legacy_ids)} vs {len(expected)}')

r = client.get('/api/files/ids?show_frozen=true&search_eo=b2&search_date=2020')
date_ids = set(r.get_json().get('file_ids') or [])
check('search_date 参与过滤', r.status_code == 200 and date_ids <= expected,
      f'{len(date_ids)} 条（2020年）')

print('\n=== 4. 权限校验仍然生效 ===')
r = app.test_client().get(f'/api/files/ids?{QUERY}')
check('未登录返回 401', r.status_code == 401, f'status={r.status_code}')

print('\n' + ('全部验证通过' if not failures else f'存在失败项: {failures}'))
sys.exit(0 if not failures else 1)
