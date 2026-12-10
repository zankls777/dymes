# -*- coding: utf-8 -*-
"""
用户与权限管理 - 扩展 API 蓝图

与既有 routes.py 的 ``/user_management`` 页面解耦，单独提供：
    1. 用户列表查询      GET  /api/user-mgmt/list          支持分页 / 排序 / 多条件筛选
    2. 元数据            GET  /api/user-mgmt/meta          部门 / 权限组 / 权限目录（供筛选与批量操作）
    3. Excel 导入模板     GET  /api/user-mgmt/import-template
    4. Excel 批量导入     POST /api/user-mgmt/import         数据校验 + 逐行结果反馈
    5. 批量分配权限组     POST /api/user-mgmt/batch-groups
    6. 批量设置权限覆盖   POST /api/user-mgmt/batch-permissions
    7. 单个用户信息更新   POST /api/user-mgmt/<id>/profile   姓名 / 部门

权限约定（与既有 user_management 页面保持一致）：
    - 页面访问：can_system_management
    - 新增用户：can_user_mgmt_add_user
    - 管理权限：can_user_mgmt_manage_permissions

CSRF：本蓝图通过 app_factory 整体豁免（JSON + fetch 调用策略，与 rbac_bp / mes_bp 一致）。
"""
import io
import json
import re

from flask import Blueprint, jsonify, request, session, send_file
from sqlalchemy import or_

from db import db
from models.user_info import UserInfo
from models.rbac import UserGroup
from models.system_setting import get_setting, set_setting
from utils.permission_utils import check_permission
from utils import rbac_service
from utils.tenant_scope import apply_tenants, parse_tenants, user_tenants as _user_tenants

user_mgmt_bp = Blueprint('user_mgmt', __name__, url_prefix='/api/user-mgmt')

# 组织基础选项：部门 / 岗位以 JSON 数组存 system_setting，避免新增表结构
ORG_DEPT_KEY = 'user_departments'
ORG_POSITION_KEY = 'user_positions'
ORG_DEPT_DEFAULT = ['生产部', '品质部', '仓库', '生管资材', '设备部', '行政部', '外驻']
ORG_POSITION_DEFAULT = ['员工', '班组长', '操作员', '质检员', '仓管员', '计划员', '主管', '经理']
# 单个选项最大长度，与前端输入框 maxlength 保持一致
_ORG_ITEM_MAX_LEN = 80

# 用户名规则：3-32 位，字母/数字/下划线/点/连字符
_USERNAME_RE = re.compile(r'^[A-Za-z0-9_.\-]{3,32}$')
# 密码最短长度
_MIN_PASSWORD_LEN = 6

# 允许排序的字段白名单（防止注入）
_SORTABLE = {
    'id': UserInfo.id,
    'username': UserInfo.username,
    'full_name': UserInfo.full_name,
    'department': UserInfo.department,
    'is_admin': UserInfo.is_admin,
    'is_active': UserInfo.is_active,
    'is_operator': UserInfo.is_operator,
    'create_time': UserInfo.create_time,
}


# ---------------------------------------------------------------------------
# 通用
# ---------------------------------------------------------------------------
def _guard(permission='can_system_management'):
    """统一访问校验：未登录 401 / 无权限 403 / 通过返回 None"""
    if 'user_id' not in session:
        return jsonify({'success': False, 'error': '未登录'}), 401
    if not check_permission(session['user_id'], permission):
        return jsonify({'success': False, 'error': '权限不足'}), 403
    return None


def _log(operation_type, desc, target_type=None, target_id=None, target_name=None):
    """写入操作日志。operation_type 必填（operation_logs.operation_type NOT NULL）。"""
    try:
        from utils.operation_logger import log_action
        from models.operation_log import OperationType
        log_action(operation_type or OperationType.ADD_USER, desc,
                   target_type, target_id, target_name)
    except Exception:
        pass


def _user_to_dict(u, effective=None, group_names=None):
    return {
        'id': u.id,
        'username': u.username,
        'full_name': u.full_name or '',
        'department': u.department or '',
        'position': u.position or '',
        # 所属业体：MES 业务数据隔离依据，空串表示未绑定
        'tenant': u.tenant or '',
        # 可访问业体集合：兼容单业体账号（为空时回退 tenant）
        'tenants': _user_tenants(u),
        'is_admin': bool(u.is_admin),
        'is_active': bool(u.is_active),
        'is_operator': bool(u.is_operator),
        'expire_at': u.expire_at.strftime('%Y-%m-%d') if u.expire_at else '',
        'create_time': u.create_time.strftime('%Y-%m-%d %H:%M:%S') if u.create_time else '',
        'update_time': u.update_time.strftime('%Y-%m-%d %H:%M:%S') if u.update_time else '',
        'group_names': group_names or [],
        'permission_count': len(effective) if effective else 0,
        'is_self': u.id == session.get('user_id'),
    }


def _current_is_admin():
    """当前登录人是否管理员，用于管理员账号的保护判断。"""
    uid = session.get('user_id')
    if not uid:
        return False
    u = db.session.get(UserInfo, uid)
    return bool(u and u.is_admin)


def _distinct_user_values(column):
    """取出用户表中已使用的非空值，用于合并进筛选项。"""
    return [value for (value,) in
            db.session.query(column)
            .filter(column.isnot(None), column != '')
            .distinct().all()]


def _clean_org_list(values):
    """清洗选项列表：去空、去重、限制长度，并保持录入顺序。"""
    result = []
    for item in values or []:
        text = str(item or '').strip()[:_ORG_ITEM_MAX_LEN]
        if text and text not in result:
            result.append(text)
    return result


def _load_org_list(key, defaults):
    """读取组织选项清单。

    配置缺失或内容损坏时回落到内置默认值，保证首次打开页面就有可选项。
    """
    raw = get_setting(key)
    if not raw:
        return list(defaults)
    try:
        items = json.loads(raw)
    except (TypeError, ValueError):
        return list(defaults)
    if not isinstance(items, list):
        return list(defaults)
    return _clean_org_list(items)


def _merge_org_options(presets, used):
    """预设选项在前，历史数据追加在后，去重后返回。"""
    merged = list(presets)
    for item in used:
        if item and item not in merged:
            merged.append(item)
    return merged


def _tenant_options():
    """业体下拉选项：业体主数据（复用历史 Customer 模型）+ 用户表已绑定值。"""
    from models.customer import Customer
    presets = [name for (name,) in
               db.session.query(Customer.cust_name)
               .filter(Customer.is_active == True, Customer.cust_name.isnot(None),
                       Customer.cust_name != '')
               .order_by(Customer.sort_no.asc(), Customer.cust_name.asc()).all()]
    # 用户已绑定的业体：同时收集主业体列与多业体集合列（逗号分隔需拆分）
    used = list(_distinct_user_values(UserInfo.tenant))
    for (scope,) in (db.session.query(UserInfo.tenant_scope)
                     .filter(UserInfo.tenant_scope.isnot(None), UserInfo.tenant_scope != '')
                     .all()):
        used.extend(parse_tenants(scope))
    return _merge_org_options(_clean_org_list(presets), _clean_org_list(used))


def _parse_expire_at(value):
    """把前端传入的日期解析为 datetime；空值返回 None。

    支持 YYYY-MM-DD / YYYY/MM/DD / YYYY.MM.DD 三种写法，
    并统一归到当天 23:59:59，避免账号在到期日零点就失效。
    """
    import datetime as _dt

    if value is None:
        return None
    # 兼容日期对象（表单或内部调用可能直接传 date/datetime）
    if isinstance(value, _dt.datetime):
        return value.replace(hour=23, minute=59, second=59, microsecond=0)
    if isinstance(value, _dt.date):
        return _dt.datetime(value.year, value.month, value.day, 23, 59, 59)
    text = str(value).strip()
    if not text:
        return None
    for fmt in ('%Y-%m-%d', '%Y/%m/%d', '%Y.%m.%d', '%Y-%m-%d %H:%M:%S'):
        try:
            return _dt.datetime.strptime(text, fmt).replace(hour=23, minute=59, second=59)
        except ValueError:
            continue
    raise ValueError('日期格式应为 YYYY-MM-DD')


def _collect_group_names(user_ids):
    """批量获取用户权限组名：{user_id: [group_name, ...]}"""
    if not user_ids:
        return {}
    from models.rbac import PermissionGroup
    rows = (db.session.query(UserGroup.user_id, PermissionGroup.name)
            .join(PermissionGroup, PermissionGroup.id == UserGroup.group_id)
            .filter(UserGroup.user_id.in_(list(user_ids)))
            .all())
    result = {}
    for uid, gname in rows:
        result.setdefault(uid, []).append(gname)
    return result


def _collect_permission_counts(user_ids):
    """批量获取有效权限数量：{user_id: count}"""
    if not user_ids:
        return {}
    return {uid: len(p) for uid, p in
            ((u, rbac_service.compute_effective_permissions(u, use_cache=True))
             for u in user_ids)}


# ---------------------------------------------------------------------------
# 1) 用户列表：分页 / 排序 / 多条件筛选
# ---------------------------------------------------------------------------
@user_mgmt_bp.route('/list', methods=['GET'])
def api_user_list():
    err = _guard()
    if err:
        return err

    args = request.args
    try:
        page = max(1, int(args.get('page', 1)))
    except (TypeError, ValueError):
        page = 1
    try:
        size = int(args.get('size', 20))
    except (TypeError, ValueError):
        size = 20
    size = min(max(size, 5), 200)

    query = UserInfo.query

    # 多条件筛选：用户名 / 姓名 / 部门 关键字
    keyword = (args.get('keyword') or '').strip()
    if keyword:
        like = f'%{keyword}%'
        query = query.filter(or_(
            UserInfo.username.ilike(like),
            UserInfo.full_name.ilike(like),
            UserInfo.department.ilike(like),
        ))

    department = (args.get('department') or '').strip()
    if department:
        query = query.filter(UserInfo.department == department)

    group_filter = (args.get('group') or '').strip()
    if group_filter:
        try:
            gid = int(group_filter)
            sub = db.session.query(UserGroup.user_id).filter(UserGroup.group_id == gid)
            query = query.filter(UserInfo.id.in_(sub))
        except ValueError:
            pass

    status = (args.get('status') or '').strip()
    if status in ('active', 'disabled'):
        query = query.filter(UserInfo.is_active == (status == 'active'))

    is_admin = (args.get('is_admin') or '').strip()
    if is_admin in ('1', '0'):
        query = query.filter(UserInfo.is_admin == (is_admin == '1'))

    # 是否作业者筛选
    is_operator = (args.get('is_operator') or '').strip()
    if is_operator in ('1', '0'):
        query = query.filter(UserInfo.is_operator == (is_operator == '1'))

    total = query.count()

    # 排序
    sort_by = args.get('sort_by', 'id')
    sort_dir = args.get('sort_dir', 'asc').lower()
    col = _SORTABLE.get(sort_by, UserInfo.id)
    query = query.order_by(col.desc() if sort_dir == 'desc' else col.asc())

    items = query.offset((page - 1) * size).limit(size).all()
    user_ids = [u.id for u in items]
    group_map = _collect_group_names(user_ids)
    perm_map = _collect_permission_counts(user_ids)

    data = [_user_to_dict(u, group_names=group_map.get(u.id, [])) for u in items]
    for d in data:
        d['permission_count'] = perm_map.get(d['id'], 0)

    return jsonify({
        'success': True,
        'data': data,
        'total': total,
        'page': page,
        'size': size,
        'pages': (total + size - 1) // size,
    })


# ---------------------------------------------------------------------------
# 2) 元数据：部门 / 权限组 / 权限目录
# ---------------------------------------------------------------------------
@user_mgmt_bp.route('/meta', methods=['GET'])
def api_meta():
    err = _guard()
    if err:
        return err

    # 预设选项 + 用户表已有值：既保证新选项可用，也不让历史数据从筛选里消失
    departments = _merge_org_options(
        _load_org_list(ORG_DEPT_KEY, ORG_DEPT_DEFAULT),
        _distinct_user_values(UserInfo.department))
    positions = _merge_org_options(
        _load_org_list(ORG_POSITION_KEY, ORG_POSITION_DEFAULT),
        _distinct_user_values(UserInfo.position))

    groups = [{'id': g.id, 'name': g.name, 'code': g.code}
              for g in rbac_service.list_groups()]

    return jsonify({
        'success': True,
        'departments': departments,
        'positions': positions,
        'tenants': _tenant_options(),
        'groups': groups,
        'permission_tree': rbac_service.build_permission_tree(),
    })


# ---------------------------------------------------------------------------
# 2.1) 组织基础选项：部门 / 岗位维护
# ---------------------------------------------------------------------------
@user_mgmt_bp.route('/org-options', methods=['GET'])
def api_get_org_options():
    """读取预设的组织选项（供「组织设置」弹窗编辑）。"""
    err = _guard()
    if err:
        return err
    return jsonify({
        'success': True,
        'departments': _load_org_list(ORG_DEPT_KEY, ORG_DEPT_DEFAULT),
        'positions': _load_org_list(ORG_POSITION_KEY, ORG_POSITION_DEFAULT),
    })


@user_mgmt_bp.route('/org-options', methods=['POST'])
def api_save_org_options():
    """保存组织选项，供人员录入提示与筛选下拉复用。"""
    err = _guard('can_user_mgmt_edit_user')
    if err:
        return err

    data = request.get_json(silent=True) or {}
    departments = _clean_org_list(data.get('departments'))
    positions = _clean_org_list(data.get('positions'))

    set_setting(ORG_DEPT_KEY, json.dumps(departments, ensure_ascii=False), '人员部门选项')
    set_setting(ORG_POSITION_KEY, json.dumps(positions, ensure_ascii=False), '人员岗位选项')
    db.session.commit()

    from models.operation_log import OperationType
    _log(OperationType.SET_ORG_OPTIONS,
         f'更新组织选项: 部门{len(departments)}项，岗位{len(positions)}项')

    return jsonify({
        'success': True,
        'departments': departments,
        'positions': positions,
    })


# ---------------------------------------------------------------------------
# 3) Excel 导入模板下载
# ---------------------------------------------------------------------------
@user_mgmt_bp.route('/import-template', methods=['GET'])
def api_import_template():
    err = _guard('can_user_mgmt_add_user')
    if err:
        return err

    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
    except ImportError:
        return jsonify({'success': False, 'error': '服务器缺少 openpyxl 依赖'}), 500

    wb = Workbook()
    ws = wb.active
    ws.title = '用户导入模板'

    headers = ['用户名*', '密码*', '姓名', '部门', '岗位', '业体', '有效期', '权限组', '是否管理员']
    ws.append(headers)

    header_fill = PatternFill('solid', fgColor='4A6FA5')
    header_font = Font(color='FFFFFF', bold=True)
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center', vertical='center')

    # 示例行（提示用，导入前请删除）
    ws.append(['zhangsan', 'abc12345', '张三', '生产部', '操作员', '', '', '只读组', '否'])
    ws.append(['lisi', 'abc12345', '李四', '品质部', '质检员', '', '2030-12-31', '只读组', '否'])

    widths = [18, 16, 14, 16, 16, 16, 14, 18, 12]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + i)].width = w

    # 说明工作表
    tips = wb.create_sheet('填写说明')
    notes = [
        ['列名', '必填', '说明'],
        ['用户名', '是', '3-32位，字母/数字/下划线/点/连字符，系统内唯一'],
        ['密码', '是', f'长度不少于{_MIN_PASSWORD_LEN}位'],
        ['姓名', '否', '用户真实姓名'],
        ['部门', '否', '所属部门，自由文本'],
        ['岗位', '否', '岗位名称，自由文本（如：操作员、质检员）'],
        ['业体', '否', '所属业体（MES 业务数据隔离依据），需与业体主数据一致；留空表示不绑定'],
        ['有效期', '否', '账号到期日期，格式 YYYY-MM-DD；留空表示长期有效'],
        ['权限组', '否', '权限组名称（多个用英文逗号分隔），需与系统权限组一致'],
        ['是否管理员', '否', '填「是/Y/true/1」表示管理员，其他为普通用户'],
        ['', '', ''],
        ['注意', '', '示例行（张三/李四）请在导入前删除，或直接在下方追加数据'],
    ]
    for row in notes:
        tips.append(row)
    for i, w in enumerate([14, 8, 60], start=1):
        tips.column_dimensions[chr(64 + i)].width = w

    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    return send_file(
        bio,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name='用户导入模板.xlsx',
    )


# ---------------------------------------------------------------------------
# 4) Excel 批量导入
# ---------------------------------------------------------------------------
def _parse_bool(v):
    return str(v).strip().lower() in ('是', 'y', 'yes', 'true', '1', 'admin', '管理员')


# Excel 表头 -> 内部字段映射（去掉必填星号与空白后匹配，兼容列顺序调整）
_HEADER_ALIASES = {
    '用户名': 'username',
    '密码': 'password',
    '姓名': 'full_name',
    '部门': 'department',
    '岗位': 'position',
    '业体': 'tenant',
    '有效期': 'expire_at',
    '权限组': 'group_str',
    '是否管理员': 'is_admin',
}


def _normalize_header(value):
    """表头归一化：去掉必填星号与空白"""
    return re.sub(r'[\s*＊]', '', str(value or ''))


def _parse_expire_cell(value):
    """解析 Excel 有效期单元格：兼容日期对象与文本日期，返回 (datetime|None, 错误信息)"""
    import datetime as _dt

    if value is None or str(value).strip() == '':
        return None, ''
    if isinstance(value, _dt.datetime):
        # Excel 日期单元格：统一归到当天 23:59:59，避免当天零点即过期
        return value.replace(hour=23, minute=59, second=59, microsecond=0), ''
    if isinstance(value, _dt.date):
        return _dt.datetime(value.year, value.month, value.day, 23, 59, 59), ''
    text = str(value).strip()
    for fmt in ('%Y-%m-%d', '%Y/%m/%d', '%Y.%m.%d'):
        try:
            d = _dt.datetime.strptime(text, fmt)
            return d.replace(hour=23, minute=59, second=59), ''
        except ValueError:
            continue
    return None, '有效期格式不正确（应为 YYYY-MM-DD）'


@user_mgmt_bp.route('/import', methods=['POST'])
def api_import_users():
    err = _guard('can_user_mgmt_add_user')
    if err:
        return err

    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({'success': False, 'error': '未选择文件'}), 400
    if not file.filename.lower().endswith(('.xlsx', '.xlsm')):
        return jsonify({'success': False, 'error': '仅支持 .xlsx 格式，请使用下载的模板'}), 400

    try:
        from openpyxl import load_workbook
        wb = load_workbook(file, data_only=True, read_only=True)
        ws = wb.active
    except Exception as e:
        return jsonify({'success': False, 'error': f'无法解析 Excel 文件: {e}'}), 400

    # 权限组名 -> id 映射
    group_map = {g.name: g.id for g in rbac_service.list_groups()}
    # 现有用户名集合
    existing = {u for (u,) in db.session.query(UserInfo.username).all()}

    operator_id = session.get('user_id')
    results = []
    seen_in_file = set()
    success_count = 0

    # 表头映射：优先按列名定位（支持 8 列新模板），无法识别时回退旧版 6 列顺序
    rows_iter = ws.iter_rows(min_row=1, values_only=True)
    header_row = next(rows_iter, None)
    col_map = {}
    for i, h in enumerate(header_row or ()):
        field = _HEADER_ALIASES.get(_normalize_header(h))
        if field and field not in col_map:
            col_map[field] = i

    if 'username' in col_map:
        # 新模板：表头行已消费，数据从第 2 行继续
        data_rows = enumerate(rows_iter, start=2)
    else:
        col_map = {'username': 0, 'password': 1, 'full_name': 2,
                   'department': 3, 'group_str': 4, 'is_admin': 5}
        data_rows = enumerate(ws.iter_rows(min_row=2, values_only=True), start=2)

    for idx, row in data_rows:
        # 跳过完全空行
        if row is None or all(c is None or str(c).strip() == '' for c in row):
            continue

        def cell(field):
            """按字段名取单元格文本（缺列返回空串）"""
            i = col_map.get(field)
            if i is None or i >= len(row) or row[i] is None:
                return ''
            return str(row[i]).strip()

        username = cell('username')
        password = cell('password')
        full_name = cell('full_name')
        department = cell('department')
        position = cell('position')
        # 所属业体：留空表示不绑定，非空时去除首尾空白
        tenant = cell('tenant')
        group_str = cell('group_str')
        is_admin_raw = cell('is_admin')

        # 有效期保留原始值，交给 _parse_expire_cell 兼容日期单元格
        expire_idx = col_map.get('expire_at')
        expire_raw = row[expire_idx] if expire_idx is not None and expire_idx < len(row) else None

        row_result = {'row': idx, 'username': username, 'ok': False, 'error': ''}

        # --- 校验 ---
        if not username:
            row_result['error'] = '用户名不能为空'
            results.append(row_result)
            continue
        if not _USERNAME_RE.match(username):
            row_result['error'] = '用户名格式不合法（3-32位字母/数字/_.-）'
            results.append(row_result)
            continue
        if username in existing:
            row_result['error'] = '用户名已存在'
            results.append(row_result)
            continue
        if username in seen_in_file:
            row_result['error'] = '文件内用户名重复'
            results.append(row_result)
            continue
        if not password:
            row_result['error'] = '密码不能为空'
            results.append(row_result)
            continue
        if len(password) < _MIN_PASSWORD_LEN:
            row_result['error'] = f'密码长度少于{_MIN_PASSWORD_LEN}位'
            results.append(row_result)
            continue

        # 有效期解析：格式错误直接判该行失败，避免写入错误到期时间
        expire_at, expire_err = _parse_expire_cell(expire_raw)
        if expire_err:
            row_result['error'] = expire_err
            results.append(row_result)
            continue

        # 权限组解析
        group_ids, invalid_groups = [], []
        if group_str:
            for gn in re.split(r'[,，;；]', group_str):
                gn = gn.strip()
                if not gn:
                    continue
                if gn in group_map:
                    group_ids.append(group_map[gn])
                else:
                    invalid_groups.append(gn)

        is_admin = _parse_bool(is_admin_raw)

        # --- 入库（逐行提交，保证单行失败不影响其他行）---
        try:
            from werkzeug.security import generate_password_hash
            new_user = UserInfo(
                username=username,
                password=generate_password_hash(password),
                full_name=full_name or None,
                department=department or None,
                position=position or None,
                expire_at=expire_at,
                is_admin=is_admin,
                created_by=operator_id,
                updated_by=operator_id,
            )
            # 业体列允许填多个（逗号/顿号分隔），统一写入主业体 + 集合
            apply_tenants(new_user, tenant)
            db.session.add(new_user)
            db.session.flush()  # 获取 id

            # 新用户默认不授予任何功能权限，仅在显式配置权限组/用户权限后可见业务页面

            # 权限组绑定
            for gid in group_ids:
                db.session.add(UserGroup(user_id=new_user.id, group_id=gid, created_by=operator_id))

            db.session.commit()
            existing.add(username)
            seen_in_file.add(username)
            success_count += 1
            row_result['ok'] = True
            if invalid_groups:
                row_result['error'] = f'导入成功，但权限组不存在已忽略: {",".join(invalid_groups)}'
            row_result['group_ids'] = group_ids
        except Exception as e:
            db.session.rollback()
            row_result['error'] = f'写入失败: {e}'

        results.append(row_result)

    failed = [r for r in results if not r['ok']]
    from models.operation_log import OperationType
    _log(OperationType.ADD_USER, f'Excel批量导入用户: 成功{success_count}条，失败{len(failed)}条')

    return jsonify({
        'success': True,
        'total': len(results),
        'success_count': success_count,
        'failed_count': len(failed),
        'results': results,
    })


# ---------------------------------------------------------------------------
# 5) 批量分配权限组
# ---------------------------------------------------------------------------
@user_mgmt_bp.route('/batch-groups', methods=['POST'])
def api_batch_groups():
    err = _guard('can_user_mgmt_manage_permissions')
    if err:
        return err

    data = request.get_json(silent=True) or {}
    user_ids = data.get('user_ids') or []
    group_ids = data.get('group_ids') or []
    mode = data.get('mode', 'add')  # add=追加 / replace=覆盖

    if not user_ids:
        return jsonify({'success': False, 'error': '未选择用户'}), 400
    if mode not in ('add', 'replace'):
        return jsonify({'success': False, 'error': '模式不合法'}), 400

    valid_groups = {g.id for g in rbac_service.list_groups()}
    group_ids = [int(g) for g in group_ids]
    invalid = set(group_ids) - valid_groups
    if invalid:
        return jsonify({'success': False, 'error': f'无效权限组: {sorted(invalid)}'}), 400

    operator_id = session.get('user_id')
    changed = 0
    errors = []
    for uid in user_ids:
        try:
            uid = int(uid)
            user = db.session.get(UserInfo, uid)
            if not user:
                errors.append(f'用户ID {uid} 不存在')
                continue
            if user.is_admin:
                errors.append(f'{user.username} 为管理员，已跳过')
                continue
            current = set(rbac_service.get_user_group_ids(uid))
            target = set(group_ids) if mode == 'replace' else current | set(group_ids)
            ok, msg = rbac_service.set_user_groups(uid, target, operator_id=operator_id)
            if ok:
                changed += 1
            else:
                errors.append(f'{user.username}: {msg}')
        except Exception as e:
            errors.append(f'ID {uid}: {e}')

    from models.operation_log import OperationType
    _log(OperationType.SET_USER_GROUPS, f'批量分配权限组: 成功{changed}人，失败{len(errors)}人')
    return jsonify({
        'success': True,
        'changed': changed,
        'errors': errors,
    })


# ---------------------------------------------------------------------------
# 6) 批量设置权限覆盖
# ---------------------------------------------------------------------------
@user_mgmt_bp.route('/batch-permissions', methods=['POST'])
def api_batch_permissions():
    err = _guard('can_user_mgmt_manage_permissions')
    if err:
        return err

    data = request.get_json(silent=True) or {}
    user_ids = data.get('user_ids') or []
    overrides = data.get('overrides') or {}  # {code: 'allow'|'deny'|'inherit'}
    mode = data.get('mode', 'merge')  # merge=合并 / replace=覆盖

    if not user_ids:
        return jsonify({'success': False, 'error': '未选择用户'}), 400
    if not isinstance(overrides, dict):
        return jsonify({'success': False, 'error': '权限数据格式不合法'}), 400

    operator_id = session.get('user_id')
    changed = 0
    errors = []
    for uid in user_ids:
        try:
            uid = int(uid)
            user = db.session.get(UserInfo, uid)
            if not user:
                errors.append(f'用户ID {uid} 不存在')
                continue
            if user.is_admin:
                errors.append(f'{user.username} 为管理员，已跳过')
                continue
            if mode == 'replace':
                final = dict(overrides)
            else:
                final = rbac_service.get_user_overrides(uid)
                for code, effect in overrides.items():
                    if effect == 'inherit':
                        final.pop(code, None)
                    else:
                        final[code] = effect
            ok, msg = rbac_service.set_user_overrides(uid, final, operator_id=operator_id)
            if ok:
                changed += 1
            else:
                errors.append(f'{user.username}: {msg}')
        except Exception as e:
            errors.append(f'ID {uid}: {e}')

    from models.operation_log import OperationType
    _log(OperationType.SET_USER_OVERRIDES, f'批量设置权限: 成功{changed}人，失败{len(errors)}人')
    return jsonify({
        'success': True,
        'changed': changed,
        'errors': errors,
    })


# ---------------------------------------------------------------------------
# 7) 单个用户信息更新（姓名 / 部门）
# ---------------------------------------------------------------------------
@user_mgmt_bp.route('/<int:user_id>/profile', methods=['POST'])
def api_update_profile(user_id):
    err = _guard('can_user_mgmt_add_user')
    if err:
        return err

    data = request.get_json(silent=True) or {}
    user = db.session.get(UserInfo, user_id)
    if not user:
        return jsonify({'success': False, 'error': '用户不存在'}), 404

    if 'full_name' in data:
        user.full_name = (data.get('full_name') or '').strip() or None
    if 'department' in data:
        user.department = (data.get('department') or '').strip() or None
    if 'is_operator' in data:
        user.is_operator = bool(data.get('is_operator'))
    user.updated_by = session.get('user_id')
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': f'保存失败: {e}'}), 500

    from models.operation_log import OperationType
    _log(OperationType.UPDATE_USER, f'更新用户信息: {user.username}')
    return jsonify({'success': True, 'user': _user_to_dict(user)})


# ---------------------------------------------------------------------------
# 8) 新增用户（JSON 接口，替代旧表单提交）
# ---------------------------------------------------------------------------
@user_mgmt_bp.route('/create', methods=['POST'])
def api_create_user():
    err = _guard('can_user_mgmt_add_user')
    if err:
        return err

    data = request.get_json(silent=True) or {}
    username = (data.get('username') or '').strip()
    password = data.get('password') or ''

    if not _USERNAME_RE.match(username):
        return jsonify({'success': False, 'error': '用户名格式不合法（3-32位字母/数字/_.-）'}), 400
    if len(password) < _MIN_PASSWORD_LEN:
        return jsonify({'success': False, 'error': f'密码长度不能少于{_MIN_PASSWORD_LEN}位'}), 400
    if UserInfo.query.filter_by(username=username).first():
        return jsonify({'success': False, 'error': '用户名已存在'}), 400
    try:
        expire_at = _parse_expire_at(data.get('expire_at'))
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400

    from werkzeug.security import generate_password_hash
    operator_id = session.get('user_id')
    user = UserInfo(
        username=username,
        password=generate_password_hash(password),
        full_name=(data.get('full_name') or '').strip() or None,
        department=(data.get('department') or '').strip() or None,
        position=(data.get('position') or '').strip() or None,
        is_admin=bool(data.get('is_admin')),
        is_operator=bool(data.get('is_operator')),
        is_active=True,
        expire_at=expire_at,
        created_by=operator_id,
        updated_by=operator_id,
    )
    # 业体绑定：前端可传 tenants 数组（多选）或 tenant 单值，统一写入主业体 + 集合
    apply_tenants(user, data.get('tenants') if data.get('tenants') is not None
                  else data.get('tenant'))
    try:
        db.session.add(user)
        db.session.flush()  # 先拿到用户 ID，再写权限组绑定
        valid_groups = {g.id for g in rbac_service.list_groups()}
        for gid in (data.get('group_ids') or []):
            try:
                gid = int(gid)
            except (TypeError, ValueError):
                continue
            if gid in valid_groups:
                db.session.add(UserGroup(user_id=user.id, group_id=gid, created_by=operator_id))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': f'创建失败: {e}'}), 500

    from models.operation_log import OperationType
    _log(OperationType.ADD_USER, f'新增用户: {username}', 'user', user.id, username)
    return jsonify({'success': True, 'user': _user_to_dict(user)})


# ---------------------------------------------------------------------------
# 9) 编辑用户信息（姓名 / 部门 / 岗位 / 有效期 / 作业者 / 管理员）
# ---------------------------------------------------------------------------
@user_mgmt_bp.route('/<int:user_id>', methods=['PUT'])
def api_update_user(user_id):
    err = _guard('can_user_mgmt_edit_user')
    if err:
        return err

    user = db.session.get(UserInfo, user_id)
    if not user:
        return jsonify({'success': False, 'error': '用户不存在'}), 404
    # 管理员账号只有管理员本人能改，避免普通操作员越权提权
    if user.is_admin and not _current_is_admin():
        return jsonify({'success': False, 'error': '不能修改管理员账号'}), 403

    data = request.get_json(silent=True) or {}
    if 'full_name' in data:
        user.full_name = (data.get('full_name') or '').strip() or None
    if 'department' in data:
        user.department = (data.get('department') or '').strip() or None
    if 'position' in data:
        user.position = (data.get('position') or '').strip() or None
    if 'tenants' in data or 'tenant' in data:
        # 所属业体变更后，该用户下次访问 MES 数据即按新业体集合隔离
        # 多选传 tenants 数组；旧前端只传 tenant 单值时同样兼容
        apply_tenants(user, data.get('tenants') if data.get('tenants') is not None
                      else data.get('tenant'))
    if 'is_operator' in data:
        user.is_operator = bool(data.get('is_operator'))
    if 'expire_at' in data:
        try:
            user.expire_at = _parse_expire_at(data.get('expire_at'))
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400
    if 'is_admin' in data and _current_is_admin():
        new_admin = bool(data.get('is_admin'))
        # 防止管理员误把自己降级后失去管理入口
        if user.id == session.get('user_id') and not new_admin:
            return jsonify({'success': False, 'error': '不能取消自己的管理员身份'}), 400
        user.is_admin = new_admin

    user.updated_by = session.get('user_id')
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': f'保存失败: {e}'}), 500

    # 管理员身份变化会影响权限解析，主动失效缓存
    rbac_service.invalidate_user_permission_cache(user_id)
    from models.operation_log import OperationType
    _log(OperationType.UPDATE_USER, f'编辑用户信息: {user.username}', 'user', user.id, user.username)
    return jsonify({'success': True, 'user': _user_to_dict(user)})


# ---------------------------------------------------------------------------
# 10) 重置密码
# ---------------------------------------------------------------------------
@user_mgmt_bp.route('/<int:user_id>/reset-password', methods=['POST'])
def api_reset_password(user_id):
    err = _guard('can_user_mgmt_reset_password')
    if err:
        return err

    user = db.session.get(UserInfo, user_id)
    if not user:
        return jsonify({'success': False, 'error': '用户不存在'}), 404
    # 非管理员不能重置管理员密码
    if user.is_admin and not _current_is_admin():
        return jsonify({'success': False, 'error': '不能重置管理员密码'}), 403

    data = request.get_json(silent=True) or {}
    new_pwd = (data.get('password') or '').strip()
    if len(new_pwd) < _MIN_PASSWORD_LEN:
        return jsonify({'success': False, 'error': f'密码长度不能少于{_MIN_PASSWORD_LEN}位'}), 400

    from werkzeug.security import generate_password_hash
    user.password = generate_password_hash(new_pwd)
    user.updated_by = session.get('user_id')
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': f'重置失败: {e}'}), 500

    from models.operation_log import OperationType
    _log(OperationType.RESET_PASSWORD, f'重置用户密码: {user.username}', 'user', user.id, user.username)
    return jsonify({'success': True, 'message': '密码已重置'})


# ---------------------------------------------------------------------------
# 11) 启用 / 停用账号
# ---------------------------------------------------------------------------
@user_mgmt_bp.route('/<int:user_id>/toggle', methods=['POST'])
def api_toggle_user(user_id):
    err = _guard('can_user_mgmt_delete_user')
    if err:
        return err

    user = db.session.get(UserInfo, user_id)
    if not user:
        return jsonify({'success': False, 'error': '用户不存在'}), 404
    if user.is_admin:
        return jsonify({'success': False, 'error': '管理员账号不允许停用'}), 400
    if user.id == session.get('user_id'):
        return jsonify({'success': False, 'error': '不能停用自己的账号'}), 400

    user.is_active = not bool(user.is_active)
    user.updated_by = session.get('user_id')
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': f'操作失败: {e}'}), 500

    rbac_service.invalidate_user_permission_cache(user_id)
    from models.operation_log import OperationType
    action = OperationType.ENABLE_USER if user.is_active else OperationType.DISABLE_USER
    _log(action, f"{'启用' if user.is_active else '停用'}用户: {user.username}",
         'user', user.id, user.username)
    return jsonify({'success': True, 'is_active': bool(user.is_active)})


# ---------------------------------------------------------------------------
# 12) 删除用户（连同权限组、权限覆盖、日志归属一起清理）
# ---------------------------------------------------------------------------
@user_mgmt_bp.route('/<int:user_id>', methods=['DELETE'])
def api_delete_user(user_id):
    err = _guard('can_user_mgmt_delete_user')
    if err:
        return err

    user = db.session.get(UserInfo, user_id)
    if not user:
        return jsonify({'success': False, 'error': '用户不存在'}), 404
    if user.is_admin:
        return jsonify({'success': False, 'error': '管理员账号不允许删除'}), 400
    if user.id == session.get('user_id'):
        return jsonify({'success': False, 'error': '不能删除自己的账号'}), 400

    from models.operation_log import OperationLog, OperationType
    from models.rbac import UserPermissionOverride
    username = user.username
    try:
        # 权限关联先删，避免悬空记录
        UserGroup.query.filter_by(user_id=user_id).delete()
        UserPermissionOverride.query.filter_by(user_id=user_id).delete()
        # 操作日志保留审计价值：user_id 置空，username 快照兜底
        OperationLog.query.filter_by(user_id=user_id).update(
            {'user_id': None, 'username': username})
        # 他人记录中指向该用户的创建人/修改人一并置空
        UserInfo.query.filter_by(created_by=user_id).update({'created_by': None})
        UserInfo.query.filter_by(updated_by=user_id).update({'updated_by': None})
        db.session.delete(user)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': f'删除失败: {e}'}), 500

    rbac_service.invalidate_user_permission_cache(user_id)
    _log(OperationType.DELETE_USER, f'删除用户: {username}', 'user', user_id, username)
    return jsonify({'success': True, 'message': '用户已删除'})
