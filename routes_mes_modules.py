# -*- coding: utf-8 -*-
"""MES 模块页面蓝图

包含 4 个页面（基础框架 + 标准 CRUD + CSV 导出）：
    - 计划登录      /mes/plan
    - 生产入库      /mes/production
    - 品质检查(包装) /mes/quality
    - 单价登陆      /mes/price

当前阶段：基础框架 + 占位页面（数据模型 / 权限 / 菜单已就绪，
业务逻辑后续按需补充）。字段为通用命名，业务细化时再调整。

权限编码（与 utils/permission_catalog.py 一致）：
    页面访问 can_{key}；操作 can_{key}_add / _edit / _delete / _download
"""
import csv
import io
import logging
from datetime import datetime

from flask import (
    Blueprint, request, jsonify, render_template, redirect, url_for,
    flash, session, make_response
)
from werkzeug.exceptions import HTTPException
from utils.pagination import parse_page_per_page

logger = logging.getLogger(__name__)

mes_mod_bp = Blueprint('mes_mod', __name__, url_prefix='/mes')


def _mes_log(action, desc, detail=''):
    """MES 写操作审计：失败不影响主流程。"""
    try:
        from utils.operation_logger import log_action
        from models.operation_log import OperationType, TargetType
        log_action(action, desc, TargetType.MES, detail=detail[:2000])
    except Exception:
        logger.exception('MES 操作日志写入失败')


# --------------------------------------------------------------------------
# 页面注册表：key -> 配置
# 模型通过延迟导入函数获取，避免模块级循环导入
# --------------------------------------------------------------------------
def _model_plan():
    from models.plan_login import PlanLogin
    return PlanLogin


def _model_production():
    from models.production_inbound import ProductionInbound
    return ProductionInbound


def _model_quality():
    from models.quality_check import QualityCheck
    return QualityCheck


def _model_price():
    from models.unit_price import UnitPrice
    return UnitPrice


# 各页面的配置：
#   route      页面路由（相对蓝图的 /mes 前缀）
#   template   模板文件名
#   model_get  模型获取函数
#   date_field 主日期字段（用于日期区间筛选，None 表示无）
#   keyword_fields 关键字模糊匹配字段
#   bool_fields / int_fields / float_fields 字段类型（用于表单值转换）
PAGES = {
    'plan': {
        'route': '/plan',
        'template': 'mes_plan_login.html',
        'title': '计划登录',
        'model_get': _model_plan,
        'date_field': 'plan_date',
        # 未完成记录不随日期筛选：pending 状态始终展示，包装完成后置 done 才按日期过滤
        'date_filter_exempt_status': 'pending',
        # 业体字段：计划登录沿用历史列 customer 承载业体值
        'tenant_field': 'customer',
        'keyword_fields': ['lot_no', 'pno', 'vehicle_type', 'customer', 'remark'],
        'int_fields': ['plan_qty'],
        'float_fields': [],
        'str_fields': ['lot_no', 'pno', 'vehicle_type', 'customer', 'status', 'remark'],
        # 列表/导出独立筛选：状态（全部/未完成/已完成），复用通用精确筛选机制
        'filter_fields': {'status': 'status'},
        # 导出列顺序与前端列表一致（去掉「操作」列）：
        # 计划日期/车种/LOT NO/品番/计划数量/生产数量/包装数量/剩余数量/业体/状态/操作人/更新时间
        'export_headers': [
            ('plan_date', '计划日期'), ('vehicle_type', '车种'), ('lot_no', 'LOT NO'),
            ('pno', '品番'), ('plan_qty', '计划数量'),
            ('prod_qty', '生产数量'), ('pack_qty', '包装数量'), ('remain_qty', '剩余数量'),
            ('customer', '业体'), ('status_label', '状态'),
            ('created_by_name', '操作人'), ('updated_at', '更新时间'),
        ],
        # Excel 导入：中文表头 -> 字段，以及必填字段（中文名用于报错提示）
        # 保留旧别名「客户」兼容历史 Excel，但模板表头优先导出「业体」（映射首个出现的键）
        'upload_map': {
            '品番': 'pno', 'LOT': 'lot_no', 'LOT NO': 'lot_no', 'LOTNO': 'lot_no',
            '数量': 'plan_qty', '计划数量': 'plan_qty',
            '业体': 'customer', '客户': 'customer',  # 旧别名兼容，导出仅显示「业体」
            '车种': 'vehicle_type', '计划日期': 'plan_date', '备注': 'remark',
        },
        'upload_required': {'pno': '品番', 'lot_no': 'LOT', 'plan_qty': '数量', 'customer': '业体'},
    },
    'production': {
        'route': '/production',
        'template': 'mes_production_inbound.html',
        'title': '生产入库',
        'model_get': _model_production,
        'date_field': 'inbound_date',
        # 业体字段：生产入库按自身 tenant 列隔离
        'tenant_field': 'tenant',
        'keyword_fields': ['lot_no', 'pno', 'vehicle_type', 'operator', 'remark'],
        'int_fields': ['inbound_qty'],
        'float_fields': ['unit_price'],
        'str_fields': ['lot_no', 'pno', 'vehicle_type', 'operator', 'remark'],
        # 列表独立筛选：作业人 / 品番（额外精确匹配，见 _make_list_view）
        'filter_fields': {'operator': 'operator', 'pno': 'pno'},
        # 导出列顺序：日期/LOT/品番/车种/数量/作业者/单价/备注/操作人/创建时间
        'export_headers': [
            ('inbound_date', '入库日期'), ('lot_no', 'LOT NO'), ('pno', '品番'),
            ('vehicle_type', '车种'), ('inbound_qty', '入库数量'), ('operator', '作业者'),
            ('unit_price', '单价'), ('remark', '备注'),
            ('created_by_name', '操作人'), ('created_at', '创建时间'),
            ('updated_at', '更新时间'),
        ],
        # Excel 导入：必填 品番 / LOT / 入库数量 / 作业者；
        # 单价由系统按品番自动计算，车种按品番绑定计划登录，均不收用户填写
        'upload_map': {
            '品番': 'pno', 'LOT': 'lot_no', 'LOT NO': 'lot_no', 'LOTNO': 'lot_no',
            '入库数量': 'inbound_qty', '数量': 'inbound_qty',
            '入库日期': 'inbound_date',
            '作业者': 'operator', '备注': 'remark',
        },
        'upload_required': {'pno': '品番', 'lot_no': 'LOT', 'inbound_qty': '入库数量', 'operator': '作业者'},
    },
    'quality': {
        'route': '/quality',
        'template': 'mes_quality_check.html',
        'title': '品质检查(包装)',
        'model_get': _model_quality,
        'date_field': 'check_date',
        # 业体字段：品质检查按自身 tenant 列隔离
        'tenant_field': 'tenant',
        # 包装时间（时间戳）：结算清单按此列做包装时间区间筛选
        'datetime_fields': ['check_at'],
        'keyword_fields': ['lot_no', 'pno', 'vehicle_type', 'checker', 'operator', 'remark'],
        'int_fields': ['check_qty'],
        'float_fields': [],
        'str_fields': ['lot_no', 'pno', 'vehicle_type', 'checker', 'operator', 'remark'],
        # Excel 导入：必填 品番 / LOT / 检查数量；车种按品番绑定计划登录，不收用户填写
        'upload_map': {
            '品番': 'pno', 'LOT': 'lot_no', 'LOT NO': 'lot_no', 'LOTNO': 'lot_no',
            '检查数量': 'check_qty', '包装数量': 'check_qty',
            # 包装日期为唯一日期列；兼容历史模板的「检查日期」「包装时间」两列
            '包装日期': 'check_at', '检查日期': 'check_at', '包装时间': 'check_at',
            '检查员': 'checker', '作业者': 'operator', '备注': 'remark',
        },
        'upload_required': {'pno': '品番', 'lot_no': 'LOT', 'check_qty': '检查数量'},
        # 导出：检查日期与包装时间合并为一列「包装日期」
        'export_headers': [
            ('pack_date', '包装日期'),
            ('pno', '品番'), ('vehicle_type', '车种'), ('lot_no', 'LOT NO'),
            ('check_qty', '检查数量'),
            ('checker', '检查员'), ('operator', '作业者'),
            ('remark', '备注'), ('created_by_name', '操作人'), ('created_at', '创建时间'),
            ('updated_at', '更新时间'),
        ],
    },
    'price': {
        'route': '/price',
        'template': 'mes_unit_price.html',
        'title': '单价登陆',
        'model_get': _model_price,
        'date_field': 'effective_date',
        # 单价登陆：业体绑定单价，同一品番+日期允许不同业体不同单价
        'tenant_field': 'customer',
        'keyword_fields': ['pno', 'vehicle_type', 'customer', 'remark'],
        'int_fields': [],
        'float_fields': ['unit_price'],
        'str_fields': ['pno', 'vehicle_type', 'currency', 'customer', 'remark'],
        # Excel 导入：必填 品番 / 单价 / 业体（生效日期默认今天、币种默认 CNY）；
        # 车种按品番绑定计划登录，不收用户填写
        'upload_map': {
            '品番': 'pno', '单价': 'unit_price', '币种': 'currency',
            '生效日期': 'effective_date',
            '业体': 'customer', '客户': 'customer', '备注': 'remark',
        },
        'upload_required': {'pno': '品番', 'unit_price': '单价', 'customer': '业体'},
        'export_headers': [
            ('effective_date', '生效日期'), ('pno', '品番'), ('vehicle_type', '车种'),
            ('unit_price', '单价'), ('currency', '币种'), ('customer', '业体'),
            ('remark', '备注'), ('created_by_name', '操作人'), ('updated_at', '更新时间'),
        ],
    },
}


def _perm_codes(key):
    """返回某页面的 5 个权限编码。"""
    base = f'can_mes_{key}'
    return base, f'{base}_add', f'{base}_edit', f'{base}_delete', f'{base}_download'


# 生产入库：查看单价权限（未授权则服务端脱敏，前端不可见）
PERM_PRODUCTION_UNMASK = 'can_mes_production_unmask'
# 计划登录：同 LOT 多次登录权限（默认同一 LOT 只允许登录一次）
PERM_PLAN_MULTI = 'can_mes_plan_multi'
# 计划登录缺失统一提示：生产入库/品质检查必须等待计划登录后再继续
_PLAN_MISSING_MSG = 'LOT「{lot_no}」尚未登录计划，请联系生管登录计划后再继续'


# --------------------------------------------------------------------------
# 权限与登录辅助
# --------------------------------------------------------------------------
def _current_user():
    """获取当前登录用户对象，未登录返回 None。"""
    from models.user_info import UserInfo
    from app_factory import db
    uid = session.get('user_id')
    if not uid:
        return None
    return db.session.get(UserInfo, uid)


def _has_perm(user, perm_code):
    """管理员恒有权限；否则查询 RBAC 有效权限（走统一短 TTL 缓存）。"""
    if user is None:
        return False
    if getattr(user, 'is_admin', False):
        return True
    # 统一走 RBAC 有效权限（权限组 ∪ 用户覆盖），不再依赖已删除的旧权限表
    from utils.permission_utils import check_permission
    return check_permission(user.id, perm_code)


def _require_perm_any(perms):
    """校验多个权限中的任意一个，返回 (user, None) 或 (None, response)。"""
    user = _current_user()
    if user is None:
        return None, (jsonify({'success': False, 'message': '未登录'}), 401)
    if not any(_has_perm(user, perm) for perm in perms):
        return None, (jsonify({'success': False, 'message': '权限不足'}), 403)
    return user, None


def _require_perm(perm_code):
    """校验权限，返回 (user, None) 或 (None, response)。"""
    user = _current_user()
    if user is None:
        return None, (jsonify({'success': False, 'message': '未登录'}), 401)
    if not _has_perm(user, perm_code):
        return None, (jsonify({'success': False, 'message': '权限不足'}), 403)
    return user, None


# --------------------------------------------------------------------------
# 业体数据隔离
# --------------------------------------------------------------------------
_TENANT_REQUIRED_MSG = '当前账号未绑定业体，无法查看或操作业务数据，请联系管理员绑定业体'


def _tenant_list(user):
    """返回当前用户可访问的业体列表；管理员返回空列表表示不限制。"""
    if user is None or getattr(user, 'is_admin', False):
        return []
    from utils.tenant_scope import user_tenants
    return user_tenants(user)


def _tenant_of(user):
    """返回当前用户的主业体（兼容旧调用）；管理员或无业体返回空串。"""
    tenants = _tenant_list(user)
    return tenants[0] if tenants else ''


def _tenant_filter(query, Model, cfg, user):
    """非管理员按「可访问业体集合」过滤查询，实现不同业体数据互不可见。"""
    field = cfg.get('tenant_field')
    if not field:
        return query
    # 管理员跨业体查看，不限制
    if user is not None and getattr(user, 'is_admin', False):
        return query
    tenants = _tenant_list(user)
    if not tenants:
        # 非管理员未绑定业体：直接返回空集，绝不能退化为「不过滤」看到全部数据
        return query.filter(Model.id < 0)
    return query.filter(getattr(Model, field).in_(tenants))


def _tenant_blocked(user, cfg):
    """非管理员且未绑定业体时阻断业务操作，返回错误响应或 None。"""
    if not cfg.get('tenant_field'):
        return None
    if getattr(user, 'is_admin', False):
        return None
    if not _tenant_list(user):
        return jsonify({'success': False, 'message': _TENANT_REQUIRED_MSG}), 403
    return None


def _record_tenant(record, cfg):
    """读取记录上的业体值（计划登录为 customer 列，生产/品质为 tenant 列）。"""
    field = cfg.get('tenant_field')
    if record is None or not field:
        return ''
    return (getattr(record, field, '') or '').strip()


def _plan_tenant_for_lot(lot_no, tenant=''):
    """查询 LOT 对应计划记录的业体；tenant 非空时仅在该业体内查找。"""
    from models.plan_login import PlanLogin
    if not lot_no:
        return ''
    q = PlanLogin.query.filter(PlanLogin.lot_no == lot_no)
    if tenant:
        q = q.filter(PlanLogin.customer == tenant)
    row = q.order_by(PlanLogin.id.asc()).first()
    return (row.customer or '').strip() if row else ''


def _unique_plan_tenant(lot_no):
    """LOT 计划记录的唯一业体；多业体并存或缺失时返回空串。"""
    from app_factory import db
    from models.plan_login import PlanLogin
    if not lot_no:
        return ''
    rows = (db.session.query(PlanLogin.customer)
            .filter(PlanLogin.lot_no == lot_no).distinct().all())
    values = {(r[0] or '').strip() for r in rows}
    values.discard('')
    return values.pop() if len(values) == 1 else ''


def _plan_tenants_for_lot(lot_no, tenants=None):
    """查询 LOT 计划记录的业体列表（按计划记录先后排序）；tenants 非空时仅保留授权范围内业体。"""
    from app_factory import db
    from models.plan_login import PlanLogin
    if not lot_no:
        return []
    rows = (db.session.query(PlanLogin.customer, PlanLogin.id)
            .filter(PlanLogin.lot_no == lot_no)
            .order_by(PlanLogin.id.asc()).all())
    values = []
    for val, _rid in rows:
        name = (val or '').strip()
        if name and name not in values:
            values.append(name)
    if tenants:
        values = [v for v in values if v in tenants]
    return values


def _resolve_lot_tenant(user, lot_no):
    """定位 LOT 在授权范围内的归属业体（供反查、数量上限使用）。

    管理员返回空串（表示不限制）；非管理员在授权集合内取该 LOT 首个计划记录的业体，
    范围内无计划记录时回退首个授权业体（后续会因查不到计划而提示未登录）。
    """
    if user is None or getattr(user, 'is_admin', False):
        return ''
    tenants = _tenant_list(user)
    if not tenants:
        return ''
    lot_tenants = _plan_tenants_for_lot(lot_no, tenants)
    return lot_tenants[0] if lot_tenants else tenants[0]


def _operator_tenant(operator, candidates=None):
    """按作业人姓名解析其所属业体。

    同一 LOT 允许被多个业体同时作业，生产/品质记录必须按「作业人」归属业体，
    否则会串到首个业体。此处用作业人账号的 tenant_scope/tenant 匹配：
        candidates 非空时仅在候选集合内取（保证不越界到未授权业体）；
        多业体账号在候选内取首个命中。
    未找到作业人或无法匹配时返回空串，由调用方回退既有推导口径。
    """
    name = (operator or '').strip()
    if not name:
        return ''
    from models.user_info import UserInfo
    from utils.tenant_scope import user_tenants
    # 作业人姓名可能是 full_name 或 username，二者都匹配以兼容历史数据
    rows = UserInfo.query.filter(
        db_or(UserInfo.full_name == name, UserInfo.username == name)
    ).all()
    allowed = set(candidates or [])
    for u in rows:
        for t in user_tenants(u):
            if not allowed or t in allowed:
                return t
    return ''


def _multi_tenant_lot_tenants(lot_no, tenant):
    """同 LOT 多业体且未定位到具体业体时返回候选业体列表，否则返回空列表。

    多业体同 LOT 的计划量不能跨业体合计（会把 20+200 误当成 220），
    必须先由作业者（或显式业体参数）确定业体后再反查数量与单价。
    """
    if tenant:
        return []
    lot_tenants = _plan_tenants_for_lot(lot_no)
    return lot_tenants if len(lot_tenants) > 1 else []


def _all_operator_names(user, allowed_tenants=None, with_team=False):
    """返回当前用户可见的作业者候选（用于业体定位/按计划业体过滤）。

    allowed_tenants 非空时只保留所属业体交集中的作业者，保证选中的作业者
    一定能定位到该 LOT 的某个业体，避免「选了却查不到计划」的死锁。
    with_team=True 时返回 [{'name':..., 'team':...}, ...]，否则返回姓名字符串列表。
    """
    from models.user_info import UserInfo
    from utils.tenant_scope import user_tenants
    q = UserInfo.query.filter(UserInfo.is_operator.is_(True), UserInfo.is_active.is_(True))
    rows = q.order_by(UserInfo.full_name.asc()).all()
    if not getattr(user, 'is_admin', False):
        allowed = set(_tenant_list(user))
        if not allowed:
            return []
        rows = [u for u in rows if allowed & set(user_tenants(u))]
    if allowed_tenants:
        wanted = set(allowed_tenants)
        rows = [u for u in rows if wanted & set(user_tenants(u))]
    seen, result = set(), []
    for u in rows:
        name = (getattr(u, 'full_name', '') or getattr(u, 'username', '') or '').strip()
        if not name or name in seen:
            continue
        seen.add(name)
        if with_team:
            result.append({'name': name, 'team': (u.department or '').strip()})
        else:
            result.append(name)
    return result


def _target_tenant(user, cfg, data=None, lot_no=None, current=''):
    """计算本次写入应归属的业体（始终返回单个业体值）。

    非管理员（多业体账号在授权集合内选择，绝不越界）：
        计划登录——表单业体在范围内则采用，其次沿用记录原业体，最后回退首个授权业体；
        生产/品质——优先沿用记录原业体，其次按作业人所属业体，
                    再次按 LOT 计划记录推导范围内唯一业体，最后回退首个。
    管理员：计划登录取表单业体，生产/品质按 LOT 计划记录推导（唯一才采用）。
    """
    if not cfg.get('tenant_field'):
        return ''
    data = data or {}
    if not getattr(user, 'is_admin', False):
        tenants = _tenant_list(user)
        if not tenants:
            return ''
        current = (current or '').strip()
        if cfg.get('tenant_field') == 'customer':
            submitted = (data.get('customer') or '').strip()
            if submitted in tenants:
                return submitted
            if current in tenants:
                return current
            return tenants[0]
        # 生产/品质：多业体同 LOT 时按作业人所属业体归属，避免全部串到首个业体
        op_tenant = _operator_tenant(data.get('operator'), tenants)
        if op_tenant and op_tenant != current:
            # 作业人业体明确且与原记录不同（含新建/换作业人），以作业人业体为准
            return op_tenant
        if current in tenants:
            return current
        if op_tenant:
            return op_tenant
        lot_tenants = _plan_tenants_for_lot(lot_no or (data.get('lot_no') or ''), tenants)
        if lot_tenants:
            # 同一 LOT 在多个授权业体都有计划时，与反查口径保持一致，取最早计划所属业体
            return lot_tenants[0]
        return tenants[0]
    # 管理员：计划登录取表单业体；生产/品质优先按作业人所属业体，其次取 LOT 计划唯一业体
    if cfg.get('tenant_field') == 'customer':
        return (data.get('customer') or '').strip()
    op_tenant = _operator_tenant(data.get('operator'))
    if op_tenant:
        return op_tenant
    return _unique_plan_tenant(lot_no or (data.get('lot_no') or ''))


def _assign_tenant(record, cfg, tenant):
    """把业体写入记录对应列（计划登录 customer / 生产品质 tenant）。"""
    field = cfg.get('tenant_field')
    if field:
        setattr(record, field, (tenant or '').strip() or None)


def _operator_names(records):
    """批量查询操作人姓名，返回 {user_id: 姓名}。"""
    from models.user_info import UserInfo
    ids = {r.created_by for r in records if getattr(r, 'created_by', None)}
    if not ids:
        return {}
    rows = UserInfo.query.filter(UserInfo.id.in_(ids)).all()
    return {u.id: (getattr(u, 'username', '') or getattr(u, 'real_name', ''))
            for u in rows}


def _to_date(val):
    """把 'YYYY-MM-DD' 解析为 date；失败返回 None。"""
    val = (val or '').strip()
    if not val:
        return None
    try:
        return datetime.strptime(val, '%Y-%m-%d').date()
    except ValueError:
        return None


def _to_datetime(val):
    """把时间字符串解析为 datetime；兼容日期/分钟/秒三种精度，失败返回 None。"""
    val = (val or '').strip().replace('T', ' ')
    if not val:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(val, fmt)
        except ValueError:
            continue
    return None


def _to_int_arg(val):
    """把查询参数解析为正整数；空值或非法值返回 None。"""
    try:
        num = int(str(val).strip())
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def _validate_price_customer(cfg, data, user=None, exclude_id=None, target_customer=None,
                             allow_blank=False):
    """单价保存校验：新数据必须绑定业体，同一业体+品番+生效日期不可重复。"""
    if cfg is not PAGES.get('price'):
        return None
    from models.unit_price import UnitPrice
    customer = (target_customer or data.get('customer') or '').strip()
    if not customer:
        if allow_blank:
            customer = None
        else:
            return '业体为必填项'
    pno = (data.get('pno') or '').strip()
    effective_date = _to_date(data.get('effective_date'))
    if not pno or not effective_date:
        return None  # 必填/格式错误由通用校验处理
    q = UnitPrice.query.filter(
        UnitPrice.pno == pno,
        UnitPrice.effective_date == effective_date,
    )
    if customer is None:
        q = q.filter(UnitPrice.customer.in_(['', None]))
        msg = f'通用价的品番「{pno}」在 {effective_date.strftime("%Y-%m-%d")} 已存在单价'
    else:
        q = q.filter(UnitPrice.customer == customer)
        msg = f'业体「{customer}」的品番「{pno}」在 {effective_date.strftime("%Y-%m-%d")} 已存在单价'
    if exclude_id:
        q = q.filter(UnitPrice.id != exclude_id)
    if q.first():
        return msg
    return None


def _parse_json_object():
    """解析 JSON 请求体；非法 JSON 或数组返回统一 400，避免静默当作空对象。"""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None, (jsonify({'success': False,
                               'message': '请求体必须为 JSON 对象'}), 400)
    return data, None


def _record_dict(record, cfg, user=None):
    """序列化单条记录；生产入库按权限对单价脱敏。"""
    item = record.to_dict()
    if cfg is PAGES.get('production') and not _has_perm(user, PERM_PRODUCTION_UNMASK):
        item['unit_price'] = '***'
    return item


# --------------------------------------------------------------------------
# 页面路由
# --------------------------------------------------------------------------
def _make_page_view(key):
    cfg = PAGES[key]
    perm_page, perm_add, perm_edit, perm_delete, perm_download = _perm_codes(key)

    def view():
        if 'user_id' not in session:
            return redirect(url_for('main.login', next=request.url))

        user = _current_user()
        if not _has_perm(user, perm_page):
            flash(f'您没有 {cfg["title"]} 页面的访问权限', 'error')
            from routes import forbidden_page
            return forbidden_page(f'您没有 {cfg["title"]} 页面的访问权限')

        resp = make_response(render_template(
            cfg['template'],
            page_title=cfg['title'],
            api_base=f'/mes/api/{key}',
            can_add=_has_perm(user, perm_add),
            can_edit=_has_perm(user, perm_edit),
            can_delete=_has_perm(user, perm_delete),
            can_download=_has_perm(user, perm_download),
            # 批量删除：plan/production/quality 使用独立权限；price 复用删除权限
            can_batch_delete=_has_perm(
                user, f'can_mes_{key}_batch_delete' if key in ('plan', 'production', 'quality')
                else perm_delete),
            # 业体维护入口（单价登陆页）使用独立权限项
            can_customer=_has_perm(user, 'can_mes_price_customer'),
            # 生产入库：单价是否可见（未授权则列表/弹窗均打码）
            can_unmask=_has_perm(user, PERM_PRODUCTION_UNMASK),
            # 生产入库：默认作业者按登录账号预填（其他页面忽略该变量）
            default_operator=_default_operator(user),
            # 业体隔离：非管理员仅能使用授权业体，页面据此锁定/限制业体选择
            current_tenant=_tenant_of(user) if user else '',
            current_tenants=_tenant_list(user) if user else [],
            is_admin=bool(getattr(user, 'is_admin', False)) if user else False,
        ))
        # 页面含交互逻辑，禁用缓存避免浏览器执行旧版本脚本
        resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        return resp

    view.__name__ = f'{key}_page'
    return view


def _apply_filters(query, Model, cfg, user=None):
    """统一应用列表/导出的筛选条件：业体、关键字、日期区间、独立字段（作业人/品番等）。

    返回过滤后的 query，供列表与导出复用，保证两者口径一致。
    """
    # 业体隔离优先：非管理员只能看到本业体数据
    query = _tenant_filter(query, Model, cfg, user)

    keyword = (request.args.get('keyword') or '').strip()
    date_from = _to_date(request.args.get('date_from'))
    date_to = _to_date(request.args.get('date_to'))

    if keyword:
        like = f'%{keyword}%'
        query = query.filter(db_or(*[
            getattr(Model, f).like(like) for f in cfg['keyword_fields']
        ]))
    # 独立精确筛选（如生产入库按「作业人」「品番」下拉过滤）
    for arg_name, field in (cfg.get('filter_fields') or {}).items():
        val = (request.args.get(arg_name) or '').strip()
        # 空值 / all 表示不过滤；状态仅认 pending/done，其他值忽略，避免误筛
        if not val or val == 'all':
            continue
        if field == 'status' and val not in ('pending', 'done'):
            continue
        query = query.filter(getattr(Model, field) == val)
    if cfg['date_field']:
        date_col = getattr(Model, cfg['date_field'])
        # 先按 AND 组合日期区间，避免起止条件被后面的 OR 拆散
        date_cond = None
        if date_from:
            date_cond = date_col >= date_from
        if date_to:
            date_cond = (date_cond & (date_col <= date_to)) if date_cond is not None \
                else (date_col <= date_to)
        if date_cond is not None:
            exempt_status = cfg.get('date_filter_exempt_status')
            status_col = getattr(Model, 'status', None) if exempt_status else None
            if status_col is not None:
                # 未完成记录（如计划页 pending）始终展示，不受日期区间限制；
                # 完成后状态变为 done，自动回到日期筛选口径
                query = query.filter(db_or(
                    date_cond, status_col.is_(None), status_col == exempt_status
                ))
            else:
                query = query.filter(date_cond)
    return query


def _attach_plan_progress(records, items):
    """为计划登录列表补充「生产数量 / 包装数量 / 剩余数量」。

    按 LOT + 业体汇总统计（与生产入库、包装数量校验口径保持一致）：
      生产数量 = 该 LOT 生产入库数量合计
      包装数量 = 该 LOT 品质检查(包装)数量合计
      剩余数量 = 计划数量 - 包装数量（不小于 0）
    剩余数量与计划状态保持同一口径：包装数量达到计划数量即视为完成
    （见 _sync_plan_status），避免出现「状态未完成但剩余为 0」的矛盾。
    仅对当前页记录批量查询，避免逐行查询造成 N+1。
    """
    from app_factory import db
    from models.production_inbound import ProductionInbound
    from models.quality_check import QualityCheck

    # 收集本页涉及的非空 LOT（无 LOT 的记录无法关联下游工序，进度记 0）
    lot_keys = {}
    for r in records:
        lot = (r.lot_no or '').strip()
        if lot:
            lot_keys[(lot, r.customer or '')] = True
    lots = {lot for (lot, _t) in lot_keys}
    prod_map, pack_map = {}, {}
    if lots:
        # 按 LOT + 业体分组汇总，避免跨业体串数据（管理员跨业体查看时也各自独立）
        for lot, tenant, total in db.session.query(
                ProductionInbound.lot_no, ProductionInbound.tenant,
                db.func.coalesce(db.func.sum(ProductionInbound.inbound_qty), 0)
        ).filter(ProductionInbound.lot_no.in_(lots)).group_by(
                ProductionInbound.lot_no, ProductionInbound.tenant).all():
            prod_map[(lot, tenant or '')] = int(total or 0)
        for lot, tenant, total in db.session.query(
                QualityCheck.lot_no, QualityCheck.tenant,
                db.func.coalesce(db.func.sum(QualityCheck.check_qty), 0)
        ).filter(QualityCheck.lot_no.in_(lots)).group_by(
                QualityCheck.lot_no, QualityCheck.tenant).all():
            pack_map[(lot, tenant or '')] = int(total or 0)

    for rec, it in zip(records, items):
        lot = (rec.lot_no or '').strip()
        key = (lot, rec.customer or '')
        prod_qty = prod_map.get(key, 0) if lot else 0
        pack_qty = pack_map.get(key, 0) if lot else 0
        plan_qty = int(rec.plan_qty or 0)
        it['prod_qty'] = prod_qty
        it['pack_qty'] = pack_qty
        # 剩余数量按「计划 - 包装」口径，与状态联动（_sync_plan_status）保持一致
        it['remain_qty'] = max(plan_qty - pack_qty, 0)


def _make_list_view(key):
    cfg = PAGES[key]
    perm_page, _, _, _, _ = _perm_codes(key)

    def view():
        user, err = _require_perm(perm_page)
        if err:
            return err

        Model = cfg['model_get']()
        page = max(1, request.args.get('page', 1, type=int) or 1)
        per_page = min(request.args.get('per_page', 20, type=int), 200)

        query = _apply_filters(Model.query, Model, cfg, user)

        order_col = getattr(Model, cfg['date_field']) if cfg['date_field'] else Model.id
        pagination = query.order_by(order_col.desc(), Model.id.desc()).paginate(
            page=page, per_page=per_page, error_out=False
        )
        names = _operator_names(pagination.items)

        # 生产入库：无「查看单价」权限时服务端直接抹去单价，防止仅靠前端打码被绕过
        items = [r.to_dict(names) for r in pagination.items]
        can_unmask = _has_perm(user, PERM_PRODUCTION_UNMASK)
        if key == 'production' and not can_unmask:
            for it in items:
                it['unit_price'] = '***'  # 无权限：返回打码值而非空值

        # 计划登录：补充生产/包装/剩余数量进度（按 LOT + 业体汇总，与数量校验口径一致）
        if key == 'plan':
            _attach_plan_progress(pagination.items, items)

        return jsonify({
            'success': True,
            'items': items,
            'total': pagination.total,
            'page': pagination.page,
            'pages': pagination.pages,
            'can_unmask': can_unmask,
        })

    view.__name__ = f'{key}_list'
    return view


def _vehicle_by_pno(pno, tenant=None, allowed=None):
    """按品番取计划登录已录入的车种（车种与品番绑定）。"""
    from app_factory import db
    from models.plan_login import PlanLogin
    pno = (pno or '').strip()
    if not pno:
        return ''
    q = db.session.query(PlanLogin.vehicle_type).filter(
        PlanLogin.pno == pno,
        PlanLogin.vehicle_type.isnot(None), PlanLogin.vehicle_type != '')
    if tenant:
        q = q.filter(PlanLogin.customer == tenant)
    if allowed:
        q = q.filter(PlanLogin.customer.in_(allowed))
    row = q.order_by(PlanLogin.id.desc()).first()
    return (row[0] or '').strip() if row else ''


def _bind_vehicle_by_pno(record, cfg, tenant=None):
    """生产入库/品质检查/单价登陆：车种按品番绑定计划登录的车种。

    计划登录中存在该品番的车种时以计划登录为准（前端只读展示，服务端兜底覆盖）；
    查不到时保留传入/原值，避免历史数据被清空。
    """
    if cfg.get('route') not in ('/production', '/quality', '/price'):
        return
    pno = (getattr(record, 'pno', '') or '').strip()
    if not pno:
        return
    if cfg is PAGES.get('price'):
        tenant = tenant or (getattr(record, 'customer', '') or '')
    vehicle = _vehicle_by_pno(pno, tenant)
    if vehicle:
        record.vehicle_type = vehicle


def _apply_payload(record, cfg, data):
    """把请求数据写入模型实例（用于新增/编辑）。"""
    for f in cfg['str_fields']:
        setattr(record, f, (data.get(f) or '').strip() or None)
    for f in cfg['int_fields']:
        try:
            setattr(record, f, int(data.get(f) or 0))
        except (TypeError, ValueError):
            setattr(record, f, 0)
    for f in cfg['float_fields']:
        # 生产入库单价为系统计算值，禁止前端直接写入（见下方 _apply_prod_unit_price）
        if cfg is PAGES.get('production') and f == 'unit_price':
            continue
        try:
            setattr(record, f, float(data.get(f) or 0))
        except (TypeError, ValueError):
            setattr(record, f, 0)
    if cfg['date_field']:
        setattr(record, cfg['date_field'], _to_date(data.get(cfg['date_field'])))
    # 包装时间等时间戳字段：兼容 'YYYY-MM-DD HH:MM:SS' / 'YYYY-MM-DDTHH:MM'
    for f in cfg.get('datetime_fields') or []:
        setattr(record, f, _to_datetime(data.get(f)))
    # 品质检查(包装)：包装完成即视为合格——合格数量=检查数量、不合格为 0、判定固定 ok
    # 合格/不合格/判定已从录入界面移除，由服务端统一写入，避免默认值留下 pending
    if cfg is PAGES.get('quality'):
        # 包装日期已合并：以包装时间(check_at)为唯一入口，
        # 留空时回退历史「检查日期」，仍为空则记当前时间；
        # check_date 仅用于按天筛选，必须与 check_at 保持同一天。
        if record.check_at is None:
            record.check_at = _to_datetime(data.get('check_date')) or datetime.now()
        record.check_date = record.check_at.date()
        record.ok_qty = record.check_qty or 0
        record.ng_qty = 0
        record.result = 'ok'


def _apply_prod_unit_price(record, cfg, data, tenant=None):
    """生产入库：服务端按「品番生效单价 × 倍数」重算单价，前端提交值一律忽略。

    - 有权限：按品番+入库日期取生效单价，再按 作业者+日期(+品番) 匹配倍数相乘；
    - 无权限：不计算真实单价，保留记录原值（编辑）或 0（新增），避免越权写入/读取。
    返回是否写入了真实单价。
    """
    if cfg is not PAGES.get('production'):
        return True  # 非生产入库页面不处理

    from app_factory import db  # noqa: F401 保证 session 可用
    user = _current_user()
    if not _has_perm(user, PERM_PRODUCTION_UNMASK):
        # 保持原值：编辑时不动，新增时为默认 0
        if record.unit_price is None:
            record.unit_price = 0
        return False

    pno = (data.get('pno') or '').strip()
    on_date = _to_date(data.get(cfg['date_field'])) or datetime.now().date()
    price, _eff, _cur = _lot_unit_price(pno, on_date, tenant)
    base = float(price) if price is not None else 0.0
    operator = (data.get('operator') or '').strip()
    mult, _rule = _match_price_multiplier(operator, on_date, pno)
    record.unit_price = round(base * (mult if mult is not None else 1), 4)
    return True


def _validate_payload(cfg, data, partial=False):
    """表单必填校验：基于 upload_required（字段->中文名），返回错误信息或 None。

    计划登录：品番/LOT/数量/业体 必填；生产入库：品番/LOT/入库数量/作业者 必填；
    品质检查：品番/LOT/检查数量 必填；单价登陆：品番/单价 必填。日期字段另行校验格式。
    partial=True 时只校验请求中出现的字段，供 PATCH 局部更新使用。
    """
    for field, cn in (cfg.get('upload_required') or {}).items():
        if partial and field not in data:
            continue
        val = data.get(field)
        if val is None or str(val).strip() == '':
            return f'{cn}为必填项'
    return None


def _validate_field_types(cfg, data):
    """强校验数量/日期类型；非法输入统一返回 400，避免被静默转成 0。"""
    qty_field = None
    if cfg is PAGES.get('production'):
        qty_field = ('inbound_qty', '入库数量')
    elif cfg is PAGES.get('quality'):
        qty_field = ('check_qty', '检查数量')

    if qty_field and qty_field[0] in data:
        raw = data.get(qty_field[0])
        try:
            # 禁 bool（True 会被 int() 当成 1）与小数字符串
            text = str(raw).strip()
            if isinstance(raw, bool) or not text.lstrip('-').isdigit():
                raise ValueError
            qty = int(text)
        except (TypeError, ValueError):
            return f'{qty_field[1]}必须为正整数'
        if qty <= 0:
            return f'{qty_field[1]}必须大于 0'

    date_fields = list(cfg.get('datetime_fields') or [])
    if cfg['date_field']:
        date_fields.append(cfg['date_field'])
    for field in date_fields:
        val = data.get(field)
        if val is None or str(val).strip() == '':
            continue
        if field in (cfg.get('datetime_fields') or []):
            parsed = _to_datetime(val)
        else:
            parsed = _to_date(val)
        if parsed is None:
            return f'{field}格式不正确'
    return None


def _make_create_view(key):
    cfg = PAGES[key]
    _, perm_add, _, _, _ = _perm_codes(key)

    def view():
        user, err = _require_perm(perm_add)
        if err:
            return err
        # 业体隔离：非管理员未绑定业体时禁止新增业务数据
        err = _tenant_blocked(user, cfg)
        if err:
            return err

        from app_factory import db
        Model = cfg['model_get']()

        data, err = _parse_json_object()
        if err:
            return err
        if not (data.get('pno') or '').strip():
            return jsonify({'success': False, 'message': '品番为必填项'}), 400
        msg = _validate_payload(cfg, data)
        if msg:
            return jsonify({'success': False, 'message': msg}), 400
        msg = _validate_field_types(cfg, data)
        if msg:
            return jsonify({'success': False, 'message': msg}), 400
        if cfg is PAGES.get('quality'):
            # 包装日期已合并：check_at / check_date 任一可解析即可
            if not (_to_datetime(data.get('check_at')) or _to_datetime(data.get('check_date'))):
                return jsonify({'success': False, 'message': '包装日期格式不正确'}), 400
        elif cfg['date_field'] and not _to_date(data.get(cfg['date_field'])):
            return jsonify({'success': False, 'message': '日期格式不正确'}), 400

        tenant = _target_tenant(user, cfg, data)
        msg = _validate_price_customer(cfg, data, user=user, target_customer=tenant)
        if msg:
            return jsonify({'success': False, 'message': msg}), 400

        # 计划登录：同一 LOT 默认只允许登录一次（按业体独立判定）
        if cfg is PAGES.get('plan'):
            msg = _plan_lot_duplicate_error(user, data.get('lot_no'), tenant=tenant)
            if msg:
                return jsonify({'success': False, 'message': msg}), 400

        # 生产入库：入库数量不得超过计划登录数量（未登录计划直接阻断）
        err = _check_prod_inbound_qty(None, cfg, data, tenant=tenant)
        if err:
            return err

        # 品质检查：包装(检查)数量不得超过计划登录数量
        err = _check_quality_qty(None, cfg, data, tenant=tenant)
        if err:
            return err

        record = Model()
        _apply_payload(record, cfg, data)
        # 写入业体归属（计划登录写 customer 列，生产/品质写 tenant 列）
        _assign_tenant(record, cfg, tenant)
        # 车种与品番绑定：按品番取计划登录的车种覆盖前端传值
        _bind_vehicle_by_pno(record, cfg, tenant)
        # 生产入库：单价由服务端按 品番+业体生效单价 × 倍数 重算，忽略前端提交值
        _apply_prod_unit_price(record, cfg, data, tenant)
        record.created_by = user.id
        # 冗余保存操作人姓名快照，账号删除后记录仍可显示文本
        record.created_by_name = getattr(user, 'username', None) or getattr(user, 'full_name', None)
        db.session.add(record)
        # 品质检查新增：按包装进度联动计划登录状态（包满即「完成」）
        if cfg is PAGES.get('quality'):
            _sync_plan_status(record.lot_no, tenant)
        db.session.commit()
        item = _record_dict(record, cfg, user)
        return jsonify({'success': True, 'item': item})

    view.__name__ = f'{key}_create'
    return view


def _make_update_view(key, partial=False):
    cfg = PAGES[key]
    _, _, perm_edit, _, _ = _perm_codes(key)

    def view(record_id):
        user, err = _require_perm(perm_edit)
        if err:
            return err
        # 业体隔离：未绑定业体的非管理员禁止操作
        err = _tenant_blocked(user, cfg)
        if err:
            return err

        from app_factory import db
        Model = cfg['model_get']()

        record = db.session.get(Model, record_id)
        if not record:
            return jsonify({'success': False, 'message': '记录不存在'}), 404
        # 业体隔离：记录业体不在授权集合内时按「不存在」处理，避免越权探测
        if cfg.get('tenant_field') and not getattr(user, 'is_admin', False):
            if _record_tenant(record, cfg) not in _tenant_list(user):
                return jsonify({'success': False, 'message': '记录不存在'}), 404

        data, err = _parse_json_object()
        if err:
            return err
        if not partial:
            # PUT：完整替换；PATCH：仅覆盖传入字段，其余沿用当前记录
            if not (data.get('pno') or '').strip():
                return jsonify({'success': False, 'message': '品番为必填项'}), 400
        else:
            merged = _record_dict(record, cfg, user)
            merged.update(data)
            data = merged
        msg = _validate_payload(cfg, data, partial=partial)
        if msg:
            return jsonify({'success': False, 'message': msg}), 400
        msg = _validate_field_types(cfg, data)
        if msg:
            return jsonify({'success': False, 'message': msg}), 400
        if cfg is PAGES.get('quality'):
            # 包装日期已合并：check_at / check_date 任一可解析即可
            if not (_to_datetime(data.get('check_at')) or _to_datetime(data.get('check_date'))):
                return jsonify({'success': False, 'message': '包装日期格式不正确'}), 400
        elif cfg['date_field'] and not _to_date(data.get(cfg['date_field'])):
            return jsonify({'success': False, 'message': '日期格式不正确'}), 400

        tenant = _target_tenant(user, cfg, data,
                                current=_record_tenant(record, cfg)) or _record_tenant(record, cfg)
        msg = _validate_price_customer(cfg, data, user=user, exclude_id=record_id,
                                       target_customer=tenant)
        if msg:
            return jsonify({'success': False, 'message': msg}), 400

        # 计划登录：同一 LOT 默认只允许登录一次（编辑时排除自身）
        if cfg is PAGES.get('plan'):
            msg = _plan_lot_duplicate_error(user, data.get('lot_no'),
                                            exclude_id=record_id, tenant=tenant)
            if msg:
                return jsonify({'success': False, 'message': msg}), 400

        # 生产入库：入库数量校验（编辑时排除本记录自身已占用量）
        err = _check_prod_inbound_qty(record, cfg, data,
                                      exclude_id=record_id, tenant=tenant)
        if err:
            return err

        # 品质检查：包装(检查)数量校验（编辑时排除本记录自身已占用量）
        err = _check_quality_qty(record, cfg, data,
                                 exclude_id=record_id, tenant=tenant)
        if err:
            return err

        _apply_payload(record, cfg, data)
        # 生产入库：单价由服务端重算，禁止前端修改
        _apply_prod_unit_price(record, cfg, data, tenant)
        _assign_tenant(record, cfg, tenant)
        # 车种与品番绑定：按品番取计划登录的车种覆盖前端传值
        _bind_vehicle_by_pno(record, cfg, tenant)
        # 品质检查编辑 / 计划数量变更：按包装进度重新联动计划状态
        if key in ('quality', 'plan'):
            _sync_plan_status(record.lot_no, tenant)
        db.session.commit()
        item = _record_dict(record, cfg, user)
        return jsonify({'success': True, 'item': item})

    view.__name__ = f'{key}_update'
    return view


def _make_get_view(key):
    """RESTful 单条查询：GET /mes/api/{key}/<id>。"""
    cfg = PAGES[key]
    perm_page, _, _, _, _ = _perm_codes(key)

    def view(record_id):
        user, err = _require_perm(perm_page)
        if err:
            return err
        from app_factory import db
        Model = cfg['model_get']()
        record = db.session.get(Model, record_id)
        if not record:
            return jsonify({'success': False, 'message': '记录不存在'}), 404
        if cfg.get('tenant_field') and not getattr(user, 'is_admin', False):
            if _record_tenant(record, cfg) not in _tenant_list(user):
                return jsonify({'success': False, 'message': '记录不存在'}), 404
        return jsonify({'success': True, 'item': _record_dict(record, cfg, user)})

    view.__name__ = f'{key}_get'
    return view


def _make_mobile_page_view(key):
    """移动端填报页：仅注入必要配置，页面本身走同蓝图权限与登录策略。"""
    cfg = PAGES[key]
    perm_page, perm_add, perm_edit, _, _ = _perm_codes(key)

    def view():
        if 'user_id' not in session:
            return redirect(url_for('main.login', next=request.url))
        user = _current_user()
        if not _has_perm(user, perm_page):
            from routes import forbidden_page
            return forbidden_page(f'您没有 {cfg["title"]} 页面的访问权限')

        tenant = _record_tenant(user, {'tenant_field': 'tenant'}) if user else ''
        # 非管理员移动端仅使用首个授权业体，避免手机上再做复杂的业体切换
        if user and not getattr(user, 'is_admin', False):
            tenants = _tenant_list(user)
            tenant = tenants[0] if tenants else ''
        draft_key = f'mes_mobile_draft_{key}_v1'
        mobile_cfg = {
            'apiBase': f'/mes/api/{key}',
            'lotLookupUrl': f'/mes/api/{key}/lot_lookup',
            'statusCheckUrl': f'/mes/api/{key}/status-check',
            'canAdd': _has_perm(user, perm_add),
            'canEdit': _has_perm(user, perm_edit),
            'canUnmask': _has_perm(user, PERM_PRODUCTION_UNMASK),
            'defaultOperator': _default_operator(user),
            'currentTenant': tenant,
            'isAdmin': bool(getattr(user, 'is_admin', False)),
            'draftKey': draft_key,
            'key': key,
        }
        if key in ('production', 'quality'):
            mobile_cfg['lotSuggestUrl'] = f'/mes/api/{key}/lot_suggestions'
        resp = make_response(render_template(
            f'mes_{key}_mobile.html',
            page_title=f'{cfg["title"]} · 手机填报',
            mobile_cfg=mobile_cfg,
        ))
        resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        return resp

    view.__name__ = f'{key}_mobile_page'
    return view


def _make_status_check_view(key, by_record=False):
    """提交前状态校验：返回计划状态、可提交数量与限制信息。

    生产/品质模型无 status 列，状态来自计划登录的包装进度。
    by_record=True 时按记录 id 取 LOT/数量；否则从查询参数 lot_no 读取。
    """
    cfg = PAGES[key]
    perm_page, _, _, _, _ = _perm_codes(key)

    def view(record_id=None):
        user, err = _require_perm(perm_page)
        if err:
            return err
        err = _tenant_blocked(user, cfg)
        if err:
            return err

        from app_factory import db
        from models.plan_login import PlanLogin

        exclude_id = record_id if by_record else _to_int_arg(request.args.get('exclude_id'))
        lot_no = (request.args.get('lot_no') or '').strip()
        qty_raw = request.args.get('inbound_qty' if key == 'production' else 'check_qty')
        qty = None
        if qty_raw not in (None, ''):
            try:
                qty = int(str(qty_raw).strip())
            except (TypeError, ValueError):
                return jsonify({'success': False, 'message': '数量必须为正整数'}), 400
            if qty <= 0:
                return jsonify({'success': False, 'message': '数量必须大于 0'}), 400

        record = None
        if by_record:
            Model = cfg['model_get']()
            record = db.session.get(Model, record_id)
            if not record:
                return jsonify({'success': False, 'message': '记录不存在'}), 404
            if cfg.get('tenant_field') and not getattr(user, 'is_admin', False):
                if _record_tenant(record, cfg) not in _tenant_list(user):
                    return jsonify({'success': False, 'message': '记录不存在'}), 404
            lot_no = (record.lot_no or '').strip()
            qty_field = 'inbound_qty' if key == 'production' else 'check_qty'
            if qty is None:
                qty = int(getattr(record, qty_field, 0) or 0)

        if not lot_no:
            return jsonify({'success': False, 'message': 'LOT NO 不能为空'}), 400
        tenant = _record_tenant(record, cfg) if by_record else _resolve_lot_tenant(user, lot_no)

        plan_rows = PlanLogin.query.filter(PlanLogin.lot_no == lot_no)
        if tenant:
            plan_rows = plan_rows.filter(PlanLogin.customer == tenant)
        plan_rows = plan_rows.order_by(PlanLogin.id.asc()).all()
        if not plan_rows:
            return jsonify({'success': True, 'item': {
                'lot_no': lot_no, 'plan_status': 'none', 'plan_qty': 0,
                'used_qty': 0, 'remaining_qty': 0, 'can_submit': False,
                'message': _PLAN_MISSING_MSG.format(lot_no=lot_no),
            }})

        if key == 'production':
            limit, _source, detail = _prod_inbound_qty_limit(
                lot_no, exclude_id=exclude_id, tenant=tenant)
        else:
            limit, _source, detail = _quality_qty_limit(
                lot_no, exclude_id=exclude_id, tenant=tenant)
        limit = limit or 0
        plan_qty = detail.get('plan_total', 0)
        used = detail.get('used', 0)
        can_submit = qty is None or qty <= limit
        if limit <= 0:
            message = '当前 LOT 可提交数量已用完'
        elif not can_submit:
            message = f'提交数量超出剩余上限（剩余 {limit}）'
        else:
            message = f'可提交，剩余 {limit}'

        info = _query_plan_lot_info(lot_no, tenant) or {}
        return jsonify({'success': True, 'item': {
            'lot_no': lot_no,
            'pno': info.get('pno', ''),
            'vehicle_type': info.get('vehicle_type', ''),
            'plan_status': plan_rows[0].status or 'pending',
            'plan_qty': plan_qty,
            'used_qty': used,
            'remaining_qty': limit,
            'can_submit': can_submit,
            'message': message,
        }})

    view.__name__ = f'{key}_status_check'
    return view


def _make_delete_view(key):
    cfg = PAGES[key]
    _, _, _, perm_delete, _ = _perm_codes(key)

    def view(record_id):
        user, err = _require_perm(perm_delete)
        if err:
            return err
        # 业体隔离：未绑定业体的非管理员禁止操作
        err = _tenant_blocked(user, cfg)
        if err:
            return err

        from app_factory import db
        Model = cfg['model_get']()

        record = db.session.get(Model, record_id)
        if not record:
            return jsonify({'success': False, 'message': '记录不存在'}), 404
        # 业体隔离：记录业体不在授权集合内时按「不存在」处理，避免越权删除
        record_tenant = _record_tenant(record, cfg)
        if cfg.get('tenant_field') and not getattr(user, 'is_admin', False):
            if record_tenant not in _tenant_list(user):
                return jsonify({'success': False, 'message': '记录不存在'}), 404

        # 工序顺序保护：下游工序已开始则禁止删除上游记录
        if key == 'plan':
            # 计划登录（上工序）：完成状态或已有生产入库/包装记录时禁删
            if (record.status or '') == 'done':
                return jsonify({'success': False,
                                'message': '该计划已「完成」，禁止删除。'}), 400
            if _lot_has_production(record.lot_no, record_tenant) or _lot_has_quality(record.lot_no, record_tenant):
                return jsonify({'success': False,
                                'message': '该 LOT 已进入生产入库/品质检查工序，禁止删除计划登录。'}), 400
        elif key == 'production':
            # 生产入库（中工序）：已进入品质检查(包装)时禁删
            if _lot_has_quality(record.lot_no, record_tenant):
                return jsonify({'success': False,
                                'message': '该 LOT 已进入品质检查(包装)工序，禁止删除生产入库。'}), 400

        # 仅计划/品质删除后需按 LOT 回算计划状态；单价等模块无 lot_no 字段，不能无条件读取
        lot_no = getattr(record, 'lot_no', None)
        db.session.delete(record)
        if key in ('quality', 'plan') and lot_no:
            db.session.flush()          # 先落地删除，再汇总剩余包装数量
            _sync_plan_status(lot_no, record_tenant)
        db.session.commit()
        _mes_log('mes_delete', f"删除{PAGES[key]['title']}记录 id={record_id}",
                 f"key={key}; id={record_id}; LOT={lot_no or ''}; 业体={record_tenant}")
        return jsonify({'success': True})

    view.__name__ = f'{key}_delete'
    return view


def price_batch_delete():
    """POST /mes/api/price/batch_delete 批量删除单价记录。

    请求体：{'ids': [int, ...]}
    权限与单条删除一致（can_mes_price_delete），并沿用业体隔离：
    非管理员只能删除自己授权业体内的记录，越权 id 直接忽略。
    """
    user, err = _require_perm('can_mes_price_delete')
    if err:
        return err

    cfg = PAGES['price']
    err = _tenant_blocked(user, cfg)
    if err:
        return err

    from app_factory import db
    from models.unit_price import UnitPrice

    data = request.get_json(silent=True) or {}
    raw_ids = data.get('ids') or []
    # 仅保留合法正整数主键并去重
    ids = list(dict.fromkeys(int(i) for i in raw_ids if str(i).isdigit()))
    if not ids:
        return jsonify({'success': False, 'message': '未选择要删除的记录'}), 400

    query = UnitPrice.query.filter(UnitPrice.id.in_(ids))
    # 业体隔离：非管理员仅能命中授权业体，其余按不存在处理
    if not getattr(user, 'is_admin', False):
        query = query.filter(UnitPrice.customer.in_(_tenant_list(user)))
    records = query.all()
    if not records:
        return jsonify({'success': False, 'message': '记录不存在或无权删除'}), 404

    for record in records:
        db.session.delete(record)
    db.session.commit()
    _mes_log('mes_batch_delete', f"批量删除单价记录 {len(records)} 条",
             f"ids={[r.id for r in records]}")
    return jsonify({'success': True, 'deleted': len(records)})


def _make_batch_delete_view(key):
    """通用批量删除：POST /mes/api/{key}/batch_delete，请求体 {'ids': [...]}。

    与单条删除共用同一套保护逻辑，逐条校验后能删的删、不能删的跳过并回报：
      - 权限：can_mes_{key}_batch_delete（独立权限，便于单独授权）
      - 业体隔离：非管理员仅能命中授权业体，越权 id 忽略
      - 工序顺序保护：计划登录/生产入库沿用单条删除的禁删规则
    """
    cfg = PAGES[key]
    perm_batch = f'can_mes_{key}_batch_delete'

    def view():
        user, err = _require_perm(perm_batch)
        if err:
            return err
        err = _tenant_blocked(user, cfg)
        if err:
            return err

        from app_factory import db
        Model = cfg['model_get']()

        data = request.get_json(silent=True) or {}
        ids = list(dict.fromkeys(int(i) for i in (data.get('ids') or [])
                                 if str(i).isdigit()))
        if not ids:
            return jsonify({'success': False, 'message': '未选择要删除的记录'}), 400

        query = Model.query.filter(Model.id.in_(ids))
        # 业体隔离：非管理员仅能删除授权业体内记录
        if cfg.get('tenant_field') and not getattr(user, 'is_admin', False):
            tenant_col = getattr(Model, cfg['tenant_field'])
            query = query.filter(tenant_col.in_(_tenant_list(user)))
        records = query.all()
        if not records:
            return jsonify({'success': False, 'message': '记录不存在或无权删除'}), 404

        deleted, skipped = 0, []
        for record in records:
            record_tenant = _record_tenant(record, cfg)
            # 工序顺序保护：与单条删除保持一致
            if key == 'plan':
                if (record.status or '') == 'done':
                    skipped.append({'id': record.id, 'reason': '该计划已「完成」，禁止删除'})
                    continue
                if _lot_has_production(record.lot_no, record_tenant) or \
                        _lot_has_quality(record.lot_no, record_tenant):
                    skipped.append({'id': record.id,
                                    'reason': '该 LOT 已进入生产入库/品质检查工序，禁止删除'})
                    continue
            elif key == 'production':
                if _lot_has_quality(record.lot_no, record_tenant):
                    skipped.append({'id': record.id,
                                    'reason': '该 LOT 已进入品质检查(包装)工序，禁止删除'})
                    continue

            lot_no = getattr(record, 'lot_no', None)
            db.session.delete(record)
            if key in ('quality', 'plan') and lot_no:
                db.session.flush()
                _sync_plan_status(lot_no, record_tenant)
            deleted += 1

        db.session.commit()
        _mes_log('mes_batch_delete',
                 f"批量删除{PAGES[key]['title']} {deleted} 条（跳过 {len(skipped)} 条）",
                 f"key={key}; ids={ids}; deleted={deleted}; skipped={skipped}")
        return jsonify({'success': True, 'deleted': deleted,
                        'skipped': skipped, 'total': len(ids)})

    view.__name__ = f'{key}_batch_delete'
    return view


def _make_export_view(key):
    cfg = PAGES[key]
    _, _, _, _, perm_download = _perm_codes(key)

    def view():
        user, err = _require_perm(perm_download)
        if err:
            return err

        Model = cfg['model_get']()
        query = _apply_filters(Model.query, Model, cfg, user)

        order_col = getattr(Model, cfg['date_field']) if cfg['date_field'] else Model.id
        records = query.order_by(order_col.desc(), Model.id.desc()).all()
        names = _operator_names(records)

        # 导出表头：模型 to_dict 的键 -> 中文名
        headers = cfg.get('export_headers') or _default_headers(cfg)
        # 生产入库：无「查看单价」权限时导出同样脱敏
        mask_price = key == 'production' and not _has_perm(user, PERM_PRODUCTION_UNMASK)
        # 计划登录：与列表页一致，补充生产/包装/剩余数量进度
        items = [r.to_dict(names) for r in records]
        if key == 'plan':
            _attach_plan_progress(records, items)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([label for _k, label in headers])
        for d in items:
            if mask_price:
                d['unit_price'] = '***'  # 无权限导出：单价列打码
            if key == 'plan':
                # 状态与列表页徽章文案保持一致
                d['status_label'] = '已完成' if (d.get('status') or '') == 'done' else '未完成'
            writer.writerow(['' if d.get(k) is None else d.get(k) for k, _label in headers])

        content = '\ufeff' + buf.getvalue()  # UTF-8 BOM 保证 Excel 正确识别中文
        resp = make_response(content)
        resp.headers['Content-Type'] = 'text/csv; charset=utf-8'
        resp.headers['Content-Disposition'] = f'attachment; filename=mes_{key}.csv'
        return resp

    view.__name__ = f'{key}_export'
    return view


# --------------------------------------------------------------------------
# Excel 导入：按中文表头名识别列（列顺序无关），按 upload_required 校验必填
# --------------------------------------------------------------------------
def _cell_text(v):
    """单元格值转字符串：去掉首尾空白，NaN/None 归一为空串。"""
    if v is None:
        return ''
    # pandas 空值（NaN）判断，避免依赖 numpy 类型
    if isinstance(v, float) and v != v:
        return ''
    s = str(v).strip()
    return '' if s.lower() in ('nan', 'nat', 'none') else s


def _parse_rows(file_bytes):
    """解析上传的 Excel，返回 [(行号, {表头: 值}), ...]。

    只读取第一个工作表；跳过完全空行；列名去除首尾空白。
    """
    import pandas as pd
    df = pd.read_excel(io.BytesIO(file_bytes), sheet_name=0, dtype=object)
    if df is None or df.empty:
        return []
    # 表头去空白，便于按中文名精确匹配（列顺序任意）
    headers = [_cell_text(c) for c in df.columns]
    rows = []
    for i, row in df.iterrows():
        cells = {headers[j]: _cell_text(row.iloc[j]) for j in range(len(headers))}
        if any(cells.values()):  # 跳过整行空值
            rows.append((i + 2, cells))  # +2：Excel 行号（含表头行）
    return rows


def _map_columns(headers, upload_map):
    """把中文表头映射为模型字段：返回 {字段: 表头中文名}。

    同名多列（如「数量」「计划数量」都映射 plan_qty）时保留先出现的表头。
    """
    field_to_header = {}
    for header in headers:
        field = upload_map.get(header)
        if field and field not in field_to_header:
            field_to_header[field] = header
    return field_to_header


def _make_template_view(key):
    """通用模板下载视图工厂：GET /mes/api/{key}/template。

    依据 upload_map / upload_required 动态生成带标准中文表头的 Excel 模板，
    必填列以红色表头标注，并附一行示例 + 「填写说明」工作表。
    """
    cfg = PAGES[key]

    def view():
        user, err = _require_perm(_perm_codes(key)[0])
        if err:
            return err

        from flask import send_file
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill, Alignment
        except ImportError:
            return jsonify({'success': False, 'message': '服务器缺少 openpyxl 依赖'}), 500

        # 表头顺序：按 upload_map 出现顺序去重字段，再取其中文名
        upload_map = cfg.get('upload_map') or {}
        required = cfg.get('upload_required') or {}
        headers, seen = [], set()
        for cn, field in upload_map.items():
            if field in seen:
                continue
            seen.add(field)
            headers.append(cn)

        wb = Workbook()
        ws = wb.active
        ws.title = cfg['title']
        ws.append(headers)

        fill_optional = PatternFill('solid', fgColor='4A6FA5')  # 普通列
        fill_required = PatternFill('solid', fgColor='C00000')  # 必填列（红色提示）
        font_white = Font(color='FFFFFF', bold=True)
        center = Alignment(horizontal='center', vertical='center')
        for idx, cn in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=idx)
            field = upload_map.get(cn)
            cell.fill = fill_required if field in required else fill_optional
            cell.font = font_white
            cell.alignment = center

        # 示例行：按字段类型给出合理占位值，提示用户删除后填写
        samples = {
            'pno': 'EXAMPLE-001', 'lot_no': 'LOT-EXAMPLE-001',
            'plan_qty': 100, 'inbound_qty': 100, 'check_qty': 100,
            'unit_price': 9.5,
            # customer 字段在各页面统一承载业体（历史列名保留兼容）
            'currency': 'CNY',
            'customer': '示例业体',
            'operator': '示例作业者', 'checker': '示例检查员',
            'remark': '示例行，请删除',
            'plan_date': datetime.now().strftime('%Y-%m-%d'),
            'inbound_date': datetime.now().strftime('%Y-%m-%d'),
            'check_date': datetime.now().strftime('%Y-%m-%d'),
            'check_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'effective_date': datetime.now().strftime('%Y-%m-%d'),
        }
        sample_row = []
        for cn in headers:
            field = upload_map.get(cn)
            sample_row.append(samples.get(field, ''))
        ws.append(sample_row)

        for i, _cn in enumerate(headers, start=1):
            ws.column_dimensions[chr(64 + i)].width = 18

        # 填写说明工作表：逐字段标注必填与含义
        tips = wb.create_sheet('填写说明')
        tips.append(['列名', '是否必填', '说明'])
        for cn in headers:
            field = upload_map.get(cn)
            is_req = '是' if field in required else '否'
            note = _TEMPLATE_NOTES.get(field, '')
            tips.append([cn, is_req, note])
        tips.append(['', '', ''])
        tips.append(['提示', '', '示例行请删除后再填写实际数据；日期格式 YYYY-MM-DD。'])
        for i, w in enumerate([18, 10, 46], start=1):
            tips.column_dimensions[chr(64 + i)].width = w

        bio = io.BytesIO()
        wb.save(bio)
        bio.seek(0)
        return send_file(
            bio,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            as_attachment=True,
            download_name=f'{cfg["title"]}导入模板.xlsx',
        )

    view.__name__ = f'{key}_template'
    return view


# 模板「填写说明」中各字段的说明文本
_TEMPLATE_NOTES = {
    'pno': '品番，系统内用于关联单价、计划等数据',
    'lot_no': 'LOT NO，建议与扫码/LOT 登录保持一致',
    'plan_qty': '计划数量，整数',
    'inbound_qty': '入库数量，整数，不得超过计划登录数量',
    'check_qty': '包装数量，整数，不得超过计划登录数量',
    'unit_price': '单价，数字；生产入库单价由系统自动计算，无需填写',
    'currency': '币种，如 CNY / JPY / USD，缺省 CNY',
    'customer': '业体名称，需与业体主数据一致；单价登陆必填，不同业体可有不同单价',
    # 车种已改为按品番绑定计划登录，生产/品质/单价导入模板不再提供该列
    'operator': '作业者姓名',
    'checker': '检查员姓名',
    'remark': '备注',
    'plan_date': '计划日期，格式 YYYY-MM-DD',
    'inbound_date': '入库日期，格式 YYYY-MM-DD，缺省今天',
    'check_date': '检查日期，格式 YYYY-MM-DD，缺省今天',
    'check_at': '包装日期，格式 YYYY-MM-DD HH:MM:SS，缺省取当前时间',
    'effective_date': '生效日期，格式 YYYY-MM-DD，缺省今天',
}


def _make_upload_view(key):
    """通用 Excel 导入视图工厂：POST /mes/api/{key}/upload（multipart 文件域 file）。"""
    cfg = PAGES[key]
    _, perm_add, _, _, _ = _perm_codes(key)

    def view():
        user, err = _require_perm(perm_add)
        if err:
            return err
        # 业体隔离：未绑定业体的非管理员禁止导入
        err = _tenant_blocked(user, cfg)
        if err:
            return err

        file = request.files.get('file')
        if file is None or not file.filename:
            return jsonify({'success': False, 'message': '请选择要上传的 Excel 文件'}), 400

        try:
            file_bytes = file.read()
            rows = _parse_rows(file_bytes)
        except Exception as exc:  # 文件损坏/格式不支持
            logger.warning('MES %s Excel 解析失败: %s', key, exc)
            return jsonify({'success': False, 'message': '文件解析失败，请确认是有效的 Excel 文件'}), 400

        if not rows:
            return jsonify({'success': False, 'message': '未读取到有效数据行'}), 400

        field_to_header = _map_columns(list(rows[0][1].keys()), cfg.get('upload_map') or {})
        # 旧模板可能没有业体列：管理员留空作为通用价，其他用户回填授权业体
        allow_blank_price = cfg is PAGES.get('price') and 'customer' not in field_to_header
        # 非管理员无论模板是否含业体列，均按授权业体回填，不允许导入通用价
        if allow_blank_price and not getattr(user, 'is_admin', False):
            field_to_header['customer'] = next(
                (cn for cn, field in (cfg.get('upload_map') or {}).items() if field == 'customer'),
                '业体')
        required = {k: v for k, v in (cfg.get('upload_required') or {}).items()
                    if not (allow_blank_price and not field_to_header.get('customer')
                            and k == 'customer')}
        missing_cols = [cn for field, cn in required.items() if field not in field_to_header]
        if missing_cols:
            return jsonify({'success': False,
                            'message': f'Excel 缺少必需列：{"、".join(missing_cols)}'}), 400

        success, errors, warnings = _import_rows(
            user, cfg, rows, field_to_header, required, allow_blank_price=allow_blank_price)
        return jsonify({
            'success': True,
            'imported': len(success),
            'failed': len(errors),
            'errors': errors[:100],       # 最多回传 100 条错误明细
            'error_total': len(errors),
            'warnings': warnings[:100],   # 非阻断提醒（如品番未登录单价）
            'warning_total': len(warnings),
        })

    view.__name__ = f'{key}_upload'
    return view


def _import_rows(user, cfg, rows, field_to_header, required, allow_blank_price=False):
    """逐行导入：返回 (成功写入的 dict 列表, 错误明细列表)。"""
    from app_factory import db
    Model = cfg['model_get']()
    success, errors, warnings = [], [], []
    # 同一批次内按 LOT 累加已导入数量：commit 前 SUM 查询看不到未提交行，
    # 需自行累计，避免同文件多行合计超量却逐行校验通过。
    batch_lot_qty = {}
    # 计划登录：同批次已出现的 LOT，用于同文件重复登录去重
    batch_plan_lots = set()
    # 计划登录：品番单价检查结果缓存 {(pno, tenant): bool}，未登录单价仅告警不阻断
    plan_price_cache = {}
    # 单价导入：本批次已出现的 (业体, 品番, 生效日期)，防止同文件重复
    batch_price_keys = set()
    # 品质检查：记录本批次涉及 (LOT, 业体)，提交后统一联动计划状态
    quality_lots = {}
    can_unmask = _has_perm(user, PERM_PRODUCTION_UNMASK)

    for row_no, cells in rows:
        data = {field: cells.get(header, '') for field, header in field_to_header.items()}
        # 单价缺省生效日期为今天，保证「已存在单价」校验与落库口径一致
        if cfg is PAGES.get('price') and not (data.get('effective_date') or '').strip():
            data['effective_date'] = datetime.now().strftime('%Y-%m-%d')

        # 业体隔离：非管理员强制归属本人业体，忽略表格中填写的业体值；
        # 计划登录提前回填业体，避免非管理员因必填「业体」列留空而整行失败
        tenant = _target_tenant(user, cfg, data)
        if cfg.get('tenant_field'):
            if tenant:
                data[cfg['tenant_field']] = tenant
            elif cfg is PAGES.get('price') and getattr(user, 'is_admin', False) and allow_blank_price:
                pass  # 管理员导入旧模板可留空，作为通用价兼容
        # 单价导入：同一业体+品番+生效日期不可重复（含本批次内重复）；
        # 旧模板无业体列时仅管理员允许空值（通用价），其他用户必须带业体
        if cfg is PAGES.get('price'):
            msg = _validate_price_customer(cfg, data, user=user,
                                           allow_blank=allow_blank_price
                                           and getattr(user, 'is_admin', False))
            if msg:
                errors.append({'row': row_no, 'message': msg})
                continue
            batch_key = ((data.get('customer') or '').strip(), (data.get('pno') or '').strip(),
                         str(data.get('effective_date') or ''))
            if batch_key in batch_price_keys:
                errors.append({'row': row_no, 'message': '同一业体+品番+生效日期在本文件中重复'})
                continue
            batch_price_keys.add(batch_key)

        # 行级必填校验：逐字段收集缺失项，附行号便于用户定位
        blanks = [cn for field, cn in required.items() if not _cell_text(data.get(field))]
        if blanks:
            errors.append({'row': row_no, 'message': f'缺少必填：{"、".join(blanks)}'})
            continue

        # 品质检查：包装数量不得超过计划登录数量（扣除本批次已导入部分）；
        # 该 LOT 未登录计划时整行报错，等待生管登录计划后再导入
        if cfg is PAGES.get('quality'):
            lot_no = (data.get('lot_no') or '').strip()
            try:
                row_qty = int(float(data.get('check_qty') or 0))
            except (TypeError, ValueError):
                row_qty = 0
            limit, source, _ = _quality_qty_limit(lot_no, tenant=tenant)
            if limit is None:
                errors.append({'row': row_no,
                               'message': _PLAN_MISSING_MSG.format(lot_no=lot_no)})
                continue
            remain = max(limit - batch_lot_qty.get(lot_no, 0), 0)
            if row_qty > remain:
                errors.append({'row': row_no,
                               'message': f'包装数量（{row_qty}）超出「{source}」可包装上限（{remain}）'})
                continue

        # 生产入库：入库数量不得超过计划登录数量（扣除本批次已占用部分）；
        # 该 LOT 未登录计划时整行报错，等待生管登录计划后再导入
        if cfg is PAGES.get('production'):
            lot_no = (data.get('lot_no') or '').strip()
            try:
                row_qty = int(float(data.get('inbound_qty') or 0))
            except (TypeError, ValueError):
                row_qty = 0
            limit, source, _ = _prod_inbound_qty_limit(lot_no, tenant=tenant)
            if limit is None:
                errors.append({'row': row_no,
                               'message': _PLAN_MISSING_MSG.format(lot_no=lot_no)})
                continue
            remain = max(limit - batch_lot_qty.get(lot_no, 0), 0)
            if row_qty > remain:
                errors.append({'row': row_no,
                               'message': f'入库数量（{row_qty}）超出「{source}」可入库上限（{remain}）'})
                continue

        # 计划登录：同一 LOT 默认只允许登录一次（DB 已有或本批次重复）
        if cfg is PAGES.get('plan'):
            lot_no = (data.get('lot_no') or '').strip()
            # Excel 导入强制判重：重复上传/同文件重复行均不得新增计划
            msg = _plan_lot_duplicate_error(user, lot_no, batch_lots=batch_plan_lots,
                                            tenant=tenant, allow_multi=False)
            if msg:
                errors.append({'row': row_no, 'message': msg})
                continue
            batch_plan_lots.add((lot_no, (tenant or '').strip()))
            # 计划登录：品番未登录单价时告警（仍允许导入），避免结算时才发现无价
            pno = (data.get('pno') or '').strip()
            cache_key = (pno, tenant or '')
            if pno and cache_key not in plan_price_cache:
                price, _eff, _cur = _lot_unit_price(pno, datetime.now().date(), tenant)
                plan_price_cache[cache_key] = price is not None
            if pno and not plan_price_cache[cache_key]:
                warnings.append({'row': row_no,
                                 'message': f'第 {row_no} 行品番「{pno}」未登录单价，'
                                            f'请先到「单价登陆」页面登录后再结算'})

        try:
            record = Model()
            _apply_payload(record, cfg, data)
            # 业体归属：写入隔离字段（计划登录为 customer，生产/品质为 tenant）
            _assign_tenant(record, cfg, tenant)
            # 车种与品番绑定：导入同样以计划登录车种为准
            _bind_vehicle_by_pno(record, cfg, tenant)
            _fill_upload_defaults(key=cfg['route'], record=record, data=data)
            record.created_by = user.id
            record.created_by_name = getattr(user, 'username', None) or getattr(user, 'full_name', None)
            # 生产入库：单价由服务端按 品番生效单价 × 倍数 重算；
            # 无「查看单价」权限时不写入真实单价（保持 0），避免越权读取。
            if cfg is PAGES.get('production'):
                if can_unmask:
                    _apply_prod_unit_price(record, cfg, data, tenant)
                else:
                    record.unit_price = 0
                lot_no = (data.get('lot_no') or '').strip()
                batch_lot_qty[lot_no] = batch_lot_qty.get(lot_no, 0) + max(
                    int(float(data.get('inbound_qty') or 0) or 0), 0)
            # 品质检查：累计本批次同 LOT 已导入包装数量，避免同文件多行合计超量
            if cfg is PAGES.get('quality'):
                lot_no = (data.get('lot_no') or '').strip()
                batch_lot_qty[lot_no] = batch_lot_qty.get(lot_no, 0) + max(
                    int(float(data.get('check_qty') or 0) or 0), 0)
                if lot_no:
                    quality_lots[lot_no] = tenant
            db.session.add(record)
            success.append(record)
        except Exception as exc:  # 单行失败不影响其它行
            db.session.rollback()
            logger.warning('MES %s 第 %s 行导入失败: %s', cfg['route'], row_no, exc)
            errors.append({'row': row_no, 'message': '数据格式不正确'})

    if success:
        db.session.commit()
        # 包装数据导入后同样按进度联动计划状态（包满即「完成」）
        if quality_lots:
            for lot_no, lot_tenant in quality_lots.items():
                _sync_plan_status(lot_no, lot_tenant)
            db.session.commit()
    return success, errors, warnings


def _fill_upload_defaults(key, record, data):
    """Excel 导入缺省值：日期缺省为今天、币种缺省为 CNY。"""
    from datetime import date as _date
    # 各页面主日期缺省为今天（inbound_date 为 NOT NULL，缺失时必须补默认值）
    for date_field in ('plan_date', 'inbound_date', 'check_date', 'effective_date'):
        if hasattr(record, date_field) and not getattr(record, date_field):
            setattr(record, date_field, _date.today())
    if hasattr(record, 'currency') and not (record.currency or '').strip():
        record.currency = 'CNY'
    # 包装时间：导入未填时默认取当前时间，保证结算清单包装时间有值
    if hasattr(record, 'check_at') and not getattr(record, 'check_at'):
        record.check_at = datetime.now()


def _default_headers(cfg):
    """由字段配置推导导出表头。"""
    date_label = {
        'plan_date': '计划日期', 'inbound_date': '入库日期',
        'check_date': '检查日期', 'effective_date': '生效日期',
    }
    cols = []
    if cfg['date_field']:
        cols.append((cfg['date_field'], date_label.get(cfg['date_field'], '日期')))
    cols.extend([
        ('pno', '品番'), ('vehicle_type', '车种'),
    ])
    for f in cfg['int_fields']:
        cols.append((f, _CN_LABELS.get(f, f)))
    for f in cfg['float_fields']:
        cols.append((f, _CN_LABELS.get(f, f)))
    cols.append(('remark', '备注'))
    cols.append(('created_by_name', '操作人'))
    cols.append(('created_at', '创建时间'))
    cols.append(('updated_at', '更新时间'))
    return cols


_CN_LABELS = {
    'plan_qty': '计划数量', 'inbound_qty': '入库数量',
    'check_qty': '检查数量',
    'unit_price': '单价', 'currency': '币种', 'customer': '业体',
    'checker': '检查员',
}


def db_or(*conditions):
    """延迟导入 or_，避免模块级循环导入。"""
    from sqlalchemy import or_ as _or
    return _or(*conditions)


# --------------------------------------------------------------------------
# LOT 反查：
#   - 计划登录页：从 lot_login_info（LOT 登录）带出品番/车种/数量
#   - 生产入库/品质检查：从 plan_login（计划登录）带出，无计划即阻断
# --------------------------------------------------------------------------
def _query_lot_info(lot_no):
    """按 LOT NO 查询 LOT 登录资料，返回 dict 或 None（计划登录页专用）。"""
    from models.lot_login_info import LotLoginInfo
    li = LotLoginInfo.query.filter_by(lot_no=lot_no).first()
    if not li:
        return None

    return {
        'lot_no': li.lot_no or '',
        'pno': li.part_no or '',
        'vehicle_type': li.vehicle_type or '',
        'item_name': li.item_name or '',
        'qty': li.quantity or 0,
    }


def _query_plan_lot_info(lot_no, tenant=''):
    """按 LOT NO 查询计划登录资料（生产入库/品质检查反查用）。

    同 LOT 多笔计划时数量按合计返回；无计划记录返回 None，
    由调用方阻断并提示「联系生管登录计划」。
    tenant 非空时仅统计该业体的计划，避免跨业体串数据。
    """
    from models.plan_login import PlanLogin

    q = PlanLogin.query.filter_by(lot_no=lot_no)
    if tenant:
        q = q.filter(PlanLogin.customer == tenant)
    rows = q.order_by(PlanLogin.id.asc()).all()
    if not rows:
        return None

    first = rows[0]
    plan_qty = sum(int(r.plan_qty or 0) for r in rows)
    return {
        'lot_no': first.lot_no or '',
        'pno': first.pno or '',
        'vehicle_type': first.vehicle_type or '',
        'item_name': first.part_name or '',
        'qty': plan_qty,          # 兼容前端既有字段：数量即计划合计
        'plan_qty': plan_qty,
        'customer': first.customer or '',
        'plan_count': len(rows),
    }


def _prod_inbound_qty_limit(lot_no, exclude_id=None, tenant=''):
    """生产入库数量上限校验。

    口径：仅取「计划登录」该 LOT 的计划数量（同 LOT 多笔按合计），
    不再回退 LOT 登录的入荷数量；未登录计划时不提供上限，
    由调用方阻断并提示联系生管登录计划。

    返回 (剩余可入库上限, 上限来源说明, 明细)：
        明细 = {'plan_total': 计划合计, 'used': 已入库合计}
    未登录计划时返回 (None, '', {})。
    exclude_id：编辑场景下排除当前记录本身已占用的入库数量，避免误判超量。
    tenant：非空时计划与入库均按该业体统计，实现业体间数量互不占用。
    """
    from app_factory import db
    from models.plan_login import PlanLogin
    from models.production_inbound import ProductionInbound

    lot_no = (lot_no or '').strip()
    if not lot_no:
        return None, '', {}

    # 查询前禁用自动 flush：Excel 导入同批次已 add 未提交的行由调用方
    # 用 batch_lot_qty 单独累计，若此处自动 flush 会重复扣减导致上限被低估
    with db.session.no_autoflush:
        plan_q = db.session.query(
            db.func.coalesce(db.func.sum(PlanLogin.plan_qty), 0)
        ).filter(PlanLogin.lot_no == lot_no)
        if tenant:
            plan_q = plan_q.filter(PlanLogin.customer == tenant)
        plan_total = int(plan_q.scalar() or 0)
        if plan_total <= 0:
            return None, '', {}

        # 该 LOT 已入库总量（编辑时排除当前记录），防止多笔累计超量
        used_q = db.session.query(
            db.func.coalesce(db.func.sum(ProductionInbound.inbound_qty), 0)
        ).filter(ProductionInbound.lot_no == lot_no)
        if tenant:
            used_q = used_q.filter(ProductionInbound.tenant == tenant)
        if exclude_id is not None:
            used_q = used_q.filter(ProductionInbound.id != exclude_id)
        used = int(used_q.scalar() or 0)
    return (max(plan_total - used, 0), '计划登录数量',
            {'plan_total': plan_total, 'used': used})


def _check_prod_inbound_qty(record, cfg, data, exclude_id=None, tenant=''):
    """生产入库保存前校验：入库数量不得超过计划登录数量；
    未登录计划时阻断保存并提示联系生管登录计划。

    校验不通过时返回 jsonify 响应，通过返回 None。
    """
    if cfg is not PAGES.get('production'):
        return None
    lot_no = (data.get('lot_no') or '').strip()
    try:
        qty = int(data.get('inbound_qty') or 0)
    except (TypeError, ValueError):
        qty = 0

    limit, source, detail = _prod_inbound_qty_limit(lot_no, exclude_id, tenant)
    if limit is None:
        # 该 LOT 未登录计划：阻断，必须等待生管登录计划后再继续
        return jsonify({'success': False,
                        'message': _PLAN_MISSING_MSG.format(lot_no=lot_no)}), 400
    if qty > limit:
        return jsonify({'success': False,
                        'message': (f'入库数量（{qty}）超出「{source}」可入库上限（剩余 {limit}）：'
                                    f'计划合计 {detail.get("plan_total", 0)}，'
                                    f'已入库 {detail.get("used", 0)}。')}), 400
    return None


def _quality_qty_limit(lot_no, exclude_id=None, tenant=''):
    """品质检查(包装)数量上限。

    口径：仅取「计划登录」该 LOT 的计划数量（同 LOT 多笔计划按合计），
    不再回退 LOT 登录的入荷数量；未登录计划时不提供上限，
    由调用方阻断并提示联系生管登录计划。
    已包装数量按 LOT 汇总（不区分作业者），保证同一 LOT 多人作业合计不超上限。

    exclude_id：编辑场景下排除当前记录自身已占用的检查数量，避免误判超量。
    tenant：非空时计划与包装均按该业体统计，实现业体间数量互不占用。
    返回 (剩余可包装上限, 上限来源说明, 明细)：
        明细 = {'plan_total': 计划合计, 'used': 已包装合计}
    未登录计划时返回 (None, '', {})。
    """
    from app_factory import db

    lot_no = (lot_no or '').strip()
    if not lot_no:
        return None, '', {}

    # 查询前禁用自动 flush：Excel 导入同批次已 add 未提交的行由调用方
    # 用 batch_lot_qty 单独累计，若此处自动 flush 会重复扣减导致上限被低估
    from models.plan_login import PlanLogin
    from models.quality_check import QualityCheck
    with db.session.no_autoflush:
        # 计划登录数量（同 LOT 多笔计划按合计，与结算口径一致）
        plan_q = db.session.query(
            db.func.coalesce(db.func.sum(PlanLogin.plan_qty), 0)
        ).filter(PlanLogin.lot_no == lot_no)
        if tenant:
            plan_q = plan_q.filter(PlanLogin.customer == tenant)
        plan_total = int(plan_q.scalar() or 0)
        if plan_total <= 0:
            return None, '', {}

        # 该 LOT 已登记的包装数量（编辑时排除当前记录），防止多笔/多人累计超量
        used_q = db.session.query(
            db.func.coalesce(db.func.sum(QualityCheck.check_qty), 0)
        ).filter(QualityCheck.lot_no == lot_no)
        if tenant:
            used_q = used_q.filter(QualityCheck.tenant == tenant)
        if exclude_id is not None:
            used_q = used_q.filter(QualityCheck.id != exclude_id)
        used = int(used_q.scalar() or 0)
    return (max(plan_total - used, 0), '计划登录数量',
            {'plan_total': plan_total, 'used': used})


def _check_quality_qty(record, cfg, data, exclude_id=None, tenant=''):
    """品质检查(包装)保存前校验：包装数量不得超过计划登录数量；
    未登录计划时阻断保存并提示联系生管登录计划，
    同一 LOT 多人作业按合计控制。

    校验不通过时返回 jsonify 响应，通过返回 None。
    """
    if cfg is not PAGES.get('quality'):
        return None
    lot_no = (data.get('lot_no') or '').strip()
    try:
        qty = int(float(data.get('check_qty') or 0))
    except (TypeError, ValueError):
        qty = 0

    limit, source, detail = _quality_qty_limit(lot_no, exclude_id, tenant)
    if limit is None:
        # 该 LOT 未登录计划：阻断，必须等待生管登录计划后再继续
        return jsonify({'success': False,
                        'message': _PLAN_MISSING_MSG.format(lot_no=lot_no)}), 400
    if qty > limit:
        return jsonify({'success': False,
                        'message': (f'包装数量（{qty}）超出「{source}」可包装上限（剩余 {limit}）：'
                                    f'计划合计 {detail.get("plan_total", 0)}，'
                                    f'已包装 {detail.get("used", 0)}。')}), 400
    return None


def _plan_lot_duplicate_error(user, lot_no, exclude_id=None, batch_lots=None,
                              tenant='', allow_multi=True):
    """计划登录唯一性校验：同一 LOT 默认只允许登录一次。

    具备「同LOT多次计划登录」权限时手工新增/编辑可直接放行；Excel 导入传
    allow_multi=False 强制判重，避免重复上传造成计划数据膨胀。batch_lots 为
    Excel 导入同批次已出现的 (LOT, 业体) 集合（commit 前查询看不到未提交行，
    需单独去重）。tenant 非空时仅在同一业体内判重：不同业体可各自登录同一 LOT。
    返回错误文案，允许登录返回 None。
    """
    lot_no = (lot_no or '').strip()
    if not lot_no:
        return None
    if allow_multi and _has_perm(user, PERM_PLAN_MULTI):
        return None
    batch_key = (lot_no, (tenant or '').strip())
    if batch_lots is not None and batch_key in batch_lots:
        return (f'该 LOT「{lot_no}」在本批次中重复登录，'
                'Excel 导入不支持同一 LOT 重复登录')
    from app_factory import db
    from models.plan_login import PlanLogin
    with db.session.no_autoflush:
        q = db.session.query(PlanLogin.id).filter(PlanLogin.lot_no == lot_no)
        if tenant:
            q = q.filter(PlanLogin.customer == tenant)
        if exclude_id is not None:
            q = q.filter(PlanLogin.id != exclude_id)
        if q.first() is not None:
            return (f'该 LOT「{lot_no}」已登录计划，'
                    '如需多次登录请开启「同LOT多次计划登录」权限')
    return None


def _lot_has_production(lot_no, tenant=''):
    """该 LOT 是否存在生产入库记录（判断计划登录是否已有下游工序）。

    tenant 非空时仅统计该业体，避免其他业体作业阻断本业体删除。
    """
    from app_factory import db
    from models.production_inbound import ProductionInbound
    lot_no = (lot_no or '').strip()
    if not lot_no:
        return False
    q = db.session.query(ProductionInbound.id).filter(
        ProductionInbound.lot_no == lot_no)
    if tenant:
        q = q.filter(ProductionInbound.tenant == tenant)
    return q.first() is not None


def _lot_has_quality(lot_no, tenant=''):
    """该 LOT 是否存在品质检查(包装)记录（判断上游工序是否已有下游）。

    tenant 非空时仅统计该业体，避免其他业体作业阻断本业体删除。
    """
    from app_factory import db
    from models.quality_check import QualityCheck
    lot_no = (lot_no or '').strip()
    if not lot_no:
        return False
    q = db.session.query(QualityCheck.id).filter(QualityCheck.lot_no == lot_no)
    if tenant:
        q = q.filter(QualityCheck.tenant == tenant)
    return q.first() is not None


def _sync_plan_status(lot_no, tenant=''):
    """按包装进度同步计划登录状态：包装数量合计 ≥ 计划数量合计则置为 done，否则 pending。

    同一 LOT 可能有多笔计划记录，状态统一联动（与结算口径一致，按 LOT 汇总）。
    tenant 非空时计划与包装均按该业体统计，避免其他业体包装进度误改本业体状态。
    仅在能查到计划数量（>0）时才变更，避免误置。
    """
    from app_factory import db
    from models.plan_login import PlanLogin
    from models.quality_check import QualityCheck

    lot_no = (lot_no or '').strip()
    if not lot_no:
        return

    plan_q = db.session.query(
        db.func.coalesce(db.func.sum(PlanLogin.plan_qty), 0)
    ).filter(PlanLogin.lot_no == lot_no)
    if tenant:
        plan_q = plan_q.filter(PlanLogin.customer == tenant)
    plan_total = int(plan_q.scalar() or 0)
    if plan_total <= 0:
        return  # 未登录计划或无计划数量：不联动状态

    pack_q = db.session.query(
        db.func.coalesce(db.func.sum(QualityCheck.check_qty), 0)
    ).filter(QualityCheck.lot_no == lot_no)
    if tenant:
        pack_q = pack_q.filter(QualityCheck.tenant == tenant)
    pack_total = pack_q.scalar()
    new_status = 'done' if int(pack_total or 0) >= plan_total else 'pending'

    # 批量更新该 LOT 下所有计划记录的状态（仅在需要变更时写库）
    update_q = db.session.query(PlanLogin).filter(
        PlanLogin.lot_no == lot_no, PlanLogin.status != new_status)
    if tenant:
        update_q = update_q.filter(PlanLogin.customer == tenant)
    update_q.update({'status': new_status}, synchronize_session=False)


def _lot_unit_price(pno, on_date, customer=None):
    """按品番+业体取生效日期 <= on_date 的最新单价。

    优先精确业体价；无精确价时回退历史空业体通用价，避免串用其他业体价格。
    返回 (单价float, 生效日期str, 币种) 或 (None, '', '')。
    """
    if not pno:
        return None, '', ''
    from models.unit_price import UnitPrice
    customer = (customer or '').strip()
    q = UnitPrice.query.filter(UnitPrice.pno == pno)
    if on_date:
        # 只取不晚于入库日期的单价，保证历史单价可复现
        q = q.filter(UnitPrice.effective_date <= on_date)
    orders = (UnitPrice.effective_date.desc(), UnitPrice.id.desc())
    if customer:
        # SQLite 中 CASE 排序让精确业体价优先于空业体通用价
        row = q.filter((UnitPrice.customer == customer) | (UnitPrice.customer.in_(['', None]))) \
               .order_by((UnitPrice.customer == customer).desc(), *orders).first()
    else:
        row = q.filter(UnitPrice.customer.in_(['', None])) \
               .order_by(*orders).first()
    if not row:
        return None, '', ''
    return (float(row.unit_price) if row.unit_price is not None else 0,
            row.effective_date.strftime('%Y-%m-%d') if row.effective_date else '',
            row.currency or '')


def _default_operator(user):
    """登录账号默认作业者：优先姓名 full_name，退化为 username。"""
    if user is None:
        return ''
    return (getattr(user, 'full_name', '') or getattr(user, 'username', '') or '').strip()


def _match_price_multiplier(operator, on_date, pno=None):
    """按 作业者+日期(+品番) 匹配单价倍数规则。

    匹配规则：
      1) 日期落在 [start_date, end_date] 区间内；
      2) 作业者匹配：优先精确匹配该作业者，其次通用规则(operator 为空)；
      3) 品番：优先匹配指定品番，其次通用规则(pno 为空)。
    优先级：作业者精确 > 通用；同优先级下品番精确 > 通用；再按开始日期最新、id 最大。
    返回 (倍数float, 规则dict) 或 (None, None) 表示无匹配。
    """
    if not on_date:
        return None, None
    from models.price_multiplier import PriceMultiplier
    q = PriceMultiplier.query.filter(
        PriceMultiplier.start_date <= on_date,
        PriceMultiplier.end_date >= on_date,
    )
    # 作业者候选：指定作业者 + 通用(空)，用 OR 兼顾
    op_cond = [PriceMultiplier.operator == operator, PriceMultiplier.operator.is_(None),
               PriceMultiplier.operator == '']
    if operator:
        q = q.filter(db_or(*op_cond))
    # 品番候选同理
    if pno:
        q = q.filter(db_or(PriceMultiplier.pno == pno, PriceMultiplier.pno.is_(None),
                           PriceMultiplier.pno == ''))

    rows = q.all()
    if not rows:
        return None, None

    def _rank(r):
        # 作业者精确匹配记 0（优先），通用记 1；品番精确记 0，通用记 1
        op_score = 0 if (operator and r.operator == operator) else 1
        pno_score = 0 if (pno and r.pno == pno) else 1
        return (op_score, pno_score, -r.start_date.toordinal(), -r.id)

    row = sorted(rows, key=_rank)[0]
    return (float(row.multiplier) if row.multiplier is not None else 1), row.to_dict()


def _make_lot_lookup_view(perm_code, with_operator=False, with_price=False,
                          with_price_check=False, from_plan=False):
    """LOT 反查视图工厂。

    from_plan=False：计划登录页用，数据源为 lot_login_info（LOT 登录）；
    from_plan=True：生产入库用，数据源为 plan_login，无计划即阻断并提示联系生管。
    """
    def view():
        user, err = _require_perm(perm_code)
        if err:
            return err
        # 业体隔离：非管理员未绑定业体时阻断反查，避免绕过页面直接取数
        blocked = _tenant_blocked(user, PAGES['production' if from_plan else 'plan'])
        if blocked:
            return blocked
        lot_no = (request.args.get('lot_no') or '').strip()
        if not lot_no:
            return jsonify({'success': False, 'message': 'LOT NO 不能为空'}), 400
        # 业体归属：多业体账号在授权集合内定位该 LOT 的计划业体
        tenant = _resolve_lot_tenant(user, lot_no)
        # 生产入库：同一 LOT 多业体作业时按所选作业人确定业体，保证单价与数量取本业体
        if from_plan:
            op_tenant = _operator_tenant(request.args.get('operator'),
                                         _tenant_list(user) or None)
            if op_tenant:
                tenant = op_tenant
        # 管理员默认不限业体；指定业体或 LOT 计划只有唯一业体时按该业体取价
        if getattr(user, 'is_admin', False):
            tenant = (request.args.get('tenant') or request.args.get('customer')
                      or tenant or _unique_plan_tenant(lot_no))
        # 多业体同 LOT 未定位业体时：不跨业体合计数量，返回候选业体/作业者由用户先选
        multi_tenants = _multi_tenant_lot_tenants(lot_no, tenant) if from_plan else []
        if multi_tenants:
            return jsonify({'success': True, 'found': True,
                            'data': {'need_tenant': True, 'tenants': multi_tenants,
                                     'operators': _all_operator_names(user, multi_tenants),
                                     'tenant_operators': _all_operator_names(user, multi_tenants, with_team=True),
                                     'plan_qty': 0, 'qty': 0, 'unit_price': 0}})

        # 生产入库改用计划登录数据源：无计划记录直接阻断，必须等生管登录计划
        # 计划登录页数据源 lot_login_info 为共享主数据，不做业体过滤
        data = _query_plan_lot_info(lot_no, tenant) if from_plan else _query_lot_info(lot_no)
        if not data:
            if from_plan:
                return jsonify({'success': False, 'found': False,
                                'message': _PLAN_MISSING_MSG.format(lot_no=lot_no)})
            return jsonify({'success': False, 'found': False,
                            'message': f'未找到 LOT「{lot_no}」的登录资料'})

        # 生产入库专用：附加默认作业者（按账号绑定）与按品番拉取的单价
        if with_operator:
            data['operator'] = _default_operator(user)
        # 计划登录专用：仅判断该品番是否已登录单价，未登录时前端提示去登录
        if with_price_check:
            on_date = _to_date(request.args.get('date')) or datetime.now().date()
            price, eff, currency = _lot_unit_price(data.get('pno'), on_date,
                                                   tenant or data.get('customer'))
            data['price_registered'] = price is not None
            data['price_effective_date'] = eff
            data['price_currency'] = currency
        if with_price:
            on_date = _to_date(request.args.get('date')) or datetime.now().date()
            # 无「查看单价」权限时不回传真实单价（倍数规则仍返回，但单价置空）
            can_unmask = _has_perm(user, PERM_PRODUCTION_UNMASK)
            price, eff, currency = _lot_unit_price(data.get('pno'), on_date,
                                                   tenant or data.get('customer'))
            data['unit_price'] = (price if price is not None else '') if can_unmask else ''
            data['price_effective_date'] = eff if can_unmask else ''
            data['currency'] = currency if can_unmask else ''
            data['price_masked'] = not can_unmask
            # 按 作业者+入库日期(+品番) 匹配单价倍数规则，供前端自动带出倍数
            op = (request.args.get('operator') or data.get('operator') or '').strip()
            mult, rule = _match_price_multiplier(op, on_date, data.get('pno'))
            data['multiplier'] = mult if mult is not None else 1
            data['multiplier_matched'] = mult is not None
            data['multiplier_rule'] = rule
            # 可入库上限：计划登录数量 − 已入库数量（编辑时排除当前记录自身，
            # 避免已全量入库的记录在编辑时被算成剩余 0）
            exclude_id = _to_int_arg(request.args.get('exclude_id'))
            limit, source, detail = _prod_inbound_qty_limit(lot_no, exclude_id, tenant)
            data['qty_limit'] = limit
            data['qty_limit_source'] = source
            data['plan_total'] = detail.get('plan_total', 0)
            data['used_qty'] = detail.get('used', 0)

        # 生产入库/品质：按该 LOT 的计划业体过滤作业者候选，
        # 计划分配业体后仅显示该业体的作业者，避免跨业体人员出现在下拉
        if from_plan:
            lot_plan_tenants = _plan_tenants_for_lot(lot_no, _tenant_list(user) or None)
            scope_tenants = [tenant] if tenant else lot_plan_tenants
            data['tenant_operators'] = _all_operator_names(user, scope_tenants,
                                                           with_team=True) if scope_tenants else []

        return jsonify({'success': True, 'found': True, 'data': data})

    return view


def _lot_suggestions(cfg_key, qty_limit_func, perm_code):
    """未完结（pending 且有剩余数量）LOT 输入联想公共查询。"""
    user, err = _require_perm(perm_code)
    if err:
        return err
    blocked = _tenant_blocked(user, PAGES[cfg_key])
    if blocked:
        return blocked

    from app_factory import db
    from models.plan_login import PlanLogin

    keyword = (request.args.get('q') or request.args.get('keyword') or '').strip()
    if not keyword:
        return jsonify({'success': True, 'items': []})

    query = db.session.query(
        PlanLogin.lot_no, PlanLogin.pno, PlanLogin.vehicle_type,
        PlanLogin.customer, db.func.sum(PlanLogin.plan_qty).label('plan_total')
    ).filter(
        PlanLogin.lot_no.isnot(None),
        PlanLogin.lot_no != '',
        PlanLogin.status != 'done',
        PlanLogin.lot_no.like(f'%{keyword}%')
    )
    tenants = _tenant_list(user)
    if tenants:
        query = query.filter(PlanLogin.customer.in_(tenants))
    rows = query.group_by(PlanLogin.lot_no, PlanLogin.pno,
                          PlanLogin.vehicle_type, PlanLogin.customer).all()

    items = []
    for lot_no, pno, vehicle_type, customer, plan_total in rows:
        if any(item['lot_no'] == lot_no for item in items):
            continue
        tenant = (customer or '').strip()
        limit, _source, _detail = qty_limit_func(lot_no, tenant=tenant)
        if not limit or limit <= 0:
            continue
        items.append({
            'lot_no': lot_no or '',
            'pno': pno or '',
            'vehicle_type': vehicle_type or '',
            'customer': tenant,
            'plan_qty': plan_total or 0,
            'remaining_qty': limit,
        })
        if len(items) >= 10:
            break
    return jsonify({'success': True, 'items': items})


def production_lot_suggestions():
    """GET /mes/api/production/lot_suggestions?q=xxx 未完结 LOT 输入联想。"""
    return _lot_suggestions('production', _prod_inbound_qty_limit, 'can_mes_production')


def quality_lot_suggestions():
    """GET /mes/api/quality/lot_suggestions?q=xxx 未完结 LOT 输入联想。"""
    return _lot_suggestions('quality', _quality_qty_limit, 'can_mes_quality')


def plan_lot_lookup():
    """GET /mes/api/plan/lot_lookup?lot_no=xxx 计划登录用 LOT 反查。

    额外返回该品番是否已登录单价（price_registered），未登录时前端提示补登录。
    """
    return _make_lot_lookup_view('can_mes_plan', with_price_check=True)()


def plan_price_check():
    """GET /mes/api/plan/price_check?pno=xxx&tenant=yyy&date=YYYY-MM-DD

    检查品番是否已登录单价：供计划登录「手动新增」弹窗保存前提醒，
    未登录也允许继续登录（仅告警，不阻断）。
    """
    user, err = _require_perm('can_mes_plan')
    if err:
        return err
    pno = (request.args.get('pno') or '').strip()
    if not pno:
        return jsonify({'success': False, 'message': '品番不能为空'}), 400
    tenant = (request.args.get('tenant') or request.args.get('customer') or '').strip()
    if not getattr(user, 'is_admin', False):
        tenant = _target_tenant(user, PAGES['plan'], {'customer': tenant}) or ''
    on_date = _to_date(request.args.get('date')) or datetime.now().date()
    price, eff, currency = _lot_unit_price(pno, on_date, tenant)
    return jsonify({'success': True, 'registered': price is not None,
                    'effective_date': eff, 'currency': currency})


def production_lot_lookup():
    """GET /mes/api/production/lot_lookup?lot_no=xxx&date=YYYY-MM-DD 生产入库用 LOT 反查。

    数据源为计划登录（plan_login）：未登录计划直接阻断并提示联系生管登录计划。
    额外返回默认作业者（按登录账号）与按品番匹配的最新生效单价，供前端自动带出。
    """
    return _make_lot_lookup_view('can_mes_production', with_operator=True, with_price=True,
                                 from_plan=True)()


def quality_lot_lookup():
    """GET /mes/api/quality/lot_lookup?lot_no=xxx 品质检查用 LOT 反查。

    数据源为计划登录（plan_login）：未登录计划直接阻断并提示联系生管登录计划。
    自动带出：品番/车种/业体、计划数量（同 LOT 合计）、已生产入库数量，
    以及可包装上限（计划数量 − 已登记包装数量），供前端提示与提交前校验。
    """
    user, err = _require_perm('can_mes_quality')
    if err:
        return err
    # 业体隔离：非管理员未绑定业体时阻断反查
    blocked = _tenant_blocked(user, PAGES['quality'])
    if blocked:
        return blocked
    lot_no = (request.args.get('lot_no') or '').strip()
    if not lot_no:
        return jsonify({'success': False, 'message': 'LOT NO 不能为空'}), 400
    # 业体归属：多业体账号在授权集合内定位该 LOT 的计划业体
    tenant = _resolve_lot_tenant(user, lot_no)
    # 同一 LOT 多业体作业时按所选作业人确定业体，保证作业者清单与数量上限取本业体
    op_tenant = _operator_tenant(request.args.get('operator'),
                                 _tenant_list(user) or None)
    if op_tenant:
        tenant = op_tenant
    if getattr(user, 'is_admin', False):
        tenant = (request.args.get('tenant') or request.args.get('customer')
                  or tenant or _unique_plan_tenant(lot_no))
    # 多业体同 LOT 未定位业体时：不跨业体合计数量，返回候选业体/作业者由用户先选
    multi_tenants = _multi_tenant_lot_tenants(lot_no, tenant)
    if multi_tenants:
        return jsonify({'success': True, 'found': True,
                        'data': {'need_tenant': True, 'tenants': multi_tenants,
                                 'operators': _all_operator_names(user, multi_tenants),
                                 'tenant_operators': _all_operator_names(user, multi_tenants, with_team=True),
                                 'plan_qty': 0, 'qty': 0,
                                 'pack_qty_limit': 0, 'inbound_qty': 0}})

    from app_factory import db
    from models.production_inbound import ProductionInbound

    # 计划登录资料：无计划记录即阻断，必须等待生管登录计划后再继续
    # tenant 非空时只取本业体的计划，同 LOT 另一业体的计划不参与数量与资料推导
    data = _query_plan_lot_info(lot_no, tenant)
    if not data:
        return jsonify({'success': False, 'found': False,
                        'message': _PLAN_MISSING_MSG.format(lot_no=lot_no)})

    inbound_q = db.session.query(
        db.func.coalesce(db.func.sum(ProductionInbound.inbound_qty), 0)
    ).filter(ProductionInbound.lot_no == lot_no)
    if tenant:
        inbound_q = inbound_q.filter(ProductionInbound.tenant == tenant)
    inbound = inbound_q.scalar()
    data['inbound_qty'] = int(inbound or 0)

    # 该 LOT 的生产作业者清单：同一 LOT 多人作业时，包装需选择归属作业者
    # 非管理员只取本业体入库记录里的作业者，避免看到另一业体的作业者
    op_q = (db.session.query(ProductionInbound.operator)
            .filter(ProductionInbound.lot_no == lot_no)
            .filter(ProductionInbound.operator.isnot(None)))
    if tenant:
        op_q = op_q.filter(ProductionInbound.tenant == tenant)
    op_rows = op_q.distinct().all()
    data['operators'] = sorted({(o or '').strip() for (o,) in op_rows if (o or '').strip()})

    # 可包装上限 = 计划数量 − 已登记包装数量（编辑时排除当前记录自身）
    exclude_id = _to_int_arg(request.args.get('exclude_id'))
    limit, source, detail = _quality_qty_limit(lot_no, exclude_id, tenant)
    data['pack_qty_limit'] = limit
    data['pack_qty_limit_source'] = source
    data['plan_total'] = detail.get('plan_total', 0)
    data['packed_qty'] = detail.get('used', 0)

    # 作业者候选按该 LOT 计划业体过滤，计划分配业体后不显示其他业体作业者
    lot_plan_tenants = _plan_tenants_for_lot(lot_no, _tenant_list(user) or None)
    scope_tenants = [tenant] if tenant else lot_plan_tenants
    data['tenant_operators'] = (_all_operator_names(user, scope_tenants, with_team=True)
                                if scope_tenants else [])

    return jsonify({'success': True, 'found': True, 'data': data})


def _collect_quality_pending(user):
    """收集已入库未包装完的 LOT 清单（供页面展示与 Excel 导出共用）。"""
    from app_factory import db
    from models.plan_login import PlanLogin
    from models.production_inbound import ProductionInbound
    from models.quality_check import QualityCheck

    tenants = _tenant_list(user)

    def _grouped(model, qty_field, tenant_field):
        q = db.session.query(
            model.lot_no, tenant_field, db.func.coalesce(db.func.sum(qty_field), 0)
        ).filter(model.lot_no.isnot(None), model.lot_no != '')
        if tenants:
            q = q.filter(tenant_field.in_(tenants))
        return {(lot, (t or '')): int(total or 0)
                for lot, t, total in q.group_by(model.lot_no, tenant_field).all()}

    inbound_map = _grouped(ProductionInbound, ProductionInbound.inbound_qty,
                           ProductionInbound.tenant)
    packed_map = _grouped(QualityCheck, QualityCheck.check_qty, QualityCheck.tenant)
    plan_map = _grouped(PlanLogin, PlanLogin.plan_qty, PlanLogin.customer)
    # 品番/车种按 LOT + 业体取计划登录资料（同 LOT 多笔取任一）
    info_map = {}
    plan_q = db.session.query(PlanLogin.lot_no, PlanLogin.customer,
                              PlanLogin.pno, PlanLogin.vehicle_type)
    if tenants:
        plan_q = plan_q.filter(PlanLogin.customer.in_(tenants))
    for lot, tenant, pno, vehicle in plan_q.all():
        info_map.setdefault((lot, (tenant or '')), (pno or '', vehicle or ''))

    # 入库记录也可能未登录计划：此时计划数量为 0，无法判定完成，按未包装完展示
    items = []
    for key in sorted(set(inbound_map) | set(packed_map)):
        lot, tenant = key
        inbound = inbound_map.get(key, 0)
        packed = packed_map.get(key, 0)
        plan = plan_map.get(key, 0)
        if inbound <= 0:
            continue
        # 已包装达到计划数量视为完成；计划数量为 0（未登录计划）时持续展示
        if plan > 0 and packed >= plan:
            continue
        pno, vehicle = info_map.get(key, ('', ''))
        items.append({
            'lot_no': lot, 'tenant': tenant, 'pno': pno, 'vehicle_type': vehicle,
            'plan_qty': plan, 'inbound_qty': inbound, 'packed_qty': packed,
            'remain_qty': max(plan - packed, 0) if plan > 0 else None,
        })
    items.sort(key=lambda it: (it['lot_no'], it['tenant']))
    return items


def quality_pending_lots():
    """GET /mes/api/quality/pending_lots 已入库未包装完的 LOT 清单。

    口径：按 LOT + 业体统计
      生产入库数量 = ProductionInbound.inbound_qty 合计
      包装数量 = QualityCheck.check_qty 合计
      计划数量 = PlanLogin.plan_qty 合计（未登录计划按 0，仍允许展示待包装）
    只返回已生产入库（inbound > 0）且 包装数量 < 计划数量 的 LOT，
    包装达到计划数量后自动从清单消失（"长久显示"直到完成）。
    非管理员按授权业体隔离。
    """
    user, err = _require_perm('can_mes_quality')
    if err:
        return err
    blocked = _tenant_blocked(user, PAGES['quality'])
    if blocked:
        return blocked
    return jsonify({'success': True, 'items': _collect_quality_pending(user)})


def quality_pending_lots_export():
    """GET /mes/api/quality/pending_lots/export 待包装清单导出 Excel。"""
    user, err = _require_perm('can_mes_quality_download')
    if err:
        return err
    blocked = _tenant_blocked(user, PAGES['quality'])
    if blocked:
        return blocked

    from flask import send_file
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
    except ImportError:
        return jsonify({'success': False, 'message': '服务器缺少 openpyxl 依赖'}), 500

    items = _collect_quality_pending(user)
    wb = Workbook()
    ws = wb.active
    ws.title = '待包装清单'
    headers = ['LOT NO', '业体', '品番', '车种', '计划数量', '已入库', '已包装', '剩余待包装']
    ws.append(headers)
    head_font = Font(bold=True, color='FFFFFF')
    head_fill = PatternFill('solid', fgColor='2E7D32')
    center = Alignment(horizontal='center', vertical='center')
    for cell in ws[1]:
        cell.font = head_font
        cell.fill = head_fill
        cell.alignment = center
    for item in items:
        ws.append([
            item['lot_no'], item['tenant'], item['pno'], item['vehicle_type'],
            item['plan_qty'], item['inbound_qty'], item['packed_qty'],
            item['remain_qty'] if item['remain_qty'] is not None else '未登录计划',
        ])
    for i, width in enumerate([22, 18, 20, 14, 12, 12, 12, 14], start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = width
    ws.freeze_panes = 'A2'

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(
        buf, as_attachment=True,
        download_name='待包装清单.xlsx',
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


def production_operators():
    """GET /mes/api/production/operators 作业者候选列表。

    仅返回被标记为「作业者」(is_operator=True) 的账号，避免把全部账号列出；
    附带其部门(作为默认班组)，供前端「作业者」下拉选择后自动带出班组。
    """
    user, err = _require_perm('can_mes_production')
    if err:
        return err

    from models.user_info import UserInfo
    q = UserInfo.query.filter(UserInfo.is_operator.is_(True), UserInfo.is_active.is_(True))
    rows = q.order_by(UserInfo.full_name.asc()).all()
    # 业体隔离：非管理员只列出授权业体内的作业者，避免跨业体人员信息泄露
    if not getattr(user, 'is_admin', False):
        tenants = set(_tenant_list(user))
        if not tenants:
            # 未绑定业体的非管理员：返回空列表，不暴露任何业体的人员
            return jsonify({'success': True, 'items': []})
        # 作业者可绑定多个业体（tenant_scope 为逗号文本），在 Python 侧按集合交集过滤
        from utils.tenant_scope import user_tenants
        rows = [u for u in rows if tenants & set(user_tenants(u))]
    seen, operators = set(), []
    for u in rows:
        name = (getattr(u, 'full_name', '') or getattr(u, 'username', '') or '').strip()
        if not name or name in seen:
            continue
        seen.add(name)
        operators.append({'name': name, 'team': (u.department or '').strip()})
    return jsonify({'success': True, 'items': operators})


# --------------------------------------------------------------------------
# 业体主数据接口：下拉列表（复用 Customer 表作为业体主数据）
# --------------------------------------------------------------------------
def pno_vehicle():
    """GET /mes/api/pno/vehicle?pno=xxx 按品番取计划登录已录入的车种。

    生产入库 / 品质检查 / 单价登陆的车种与品番绑定：前端输入品番后只读带出，
    数据来源为 plan_login.vehicle_type，并按当前账号授权业体隔离。
    """
    user, err = _require_perm_any([
        'can_mes_plan', 'can_mes_production', 'can_mes_quality', 'can_mes_price'])
    if err:
        return err

    pno = (request.args.get('pno') or '').strip()
    if not pno:
        return jsonify({'success': True, 'vehicle_type': ''})
    customer = (request.args.get('customer') or request.args.get('tenant') or '').strip()
    allowed = None
    if not getattr(user, 'is_admin', False):
        allowed = _tenant_list(user)
        if not allowed:
            return jsonify({'success': True, 'vehicle_type': ''})
        if customer and customer not in allowed:
            customer = ''
    vehicle = _vehicle_by_pno(pno, customer, allowed)
    return jsonify({'success': True, 'vehicle_type': vehicle})


def customer_list():
    """GET /mes/api/customers 供计划登录/单价登陆业体下拉使用。"""
    user, err = _require_perm_any(['can_mes_plan', 'can_mes_price'])
    if err:
        return err

    from models.customer import Customer
    q = Customer.query.filter_by(is_active=True)
    # 业体隔离：非管理员只返回授权业体对应的业体主数据，无法选到其他业体
    if not getattr(user, 'is_admin', False):
        tenants = _tenant_list(user)
        if not tenants:
            # 未绑定业体的非管理员：返回空列表，避免看到全部业体主数据
            return jsonify({'success': True, 'items': []})
        q = q.filter(Customer.cust_name.in_(tenants))
    rows = q.order_by(Customer.sort_no.asc(), Customer.id.asc()).all()
    return jsonify({
        'success': True,
        'items': [{'cust_code': r.cust_code, 'cust_name': r.cust_name} for r in rows],
    })


# --------------------------------------------------------------------------
# 业体主数据维护：列表 / 新增 / 编辑 / 删除
# 入口在单价登陆页，使用独立权限项 can_mes_price_customer 控制
# --------------------------------------------------------------------------
PERM_PRICE_CUSTOMER = 'can_mes_price_customer'


def _customer_require(extra_perm=None):
    """业体维护权限：需单独授予「业体维护」权限（can_mes_price_customer）。"""
    return _require_perm(extra_perm or PERM_PRICE_CUSTOMER)


def customer_admin_list():
    """GET /mes/api/customers/admin 业体维护列表（含停用）。"""
    user, err = _customer_require()
    if err:
        return err

    from models.customer import Customer
    rows = Customer.query.order_by(Customer.sort_no.asc(), Customer.id.asc()).all()
    return jsonify({'success': True, 'items': [r.to_dict() for r in rows]})


def customer_admin_save():
    """POST /mes/api/customers/admin 新增或更新业体（带 id 则更新）。"""
    user, err = _customer_require()
    if err:
        return err

    from app_factory import db
    from models.customer import Customer

    data = request.get_json(silent=True) or {}
    cust_code = (data.get('cust_code') or '').strip()
    cust_name = (data.get('cust_name') or '').strip()
    if not cust_code or not cust_name:
        return jsonify({'success': False, 'message': '业体代码与名称均为必填'}), 400

    rec_id = data.get('id')
    if rec_id:
        record = db.session.get(Customer, int(rec_id))
        if not record:
            return jsonify({'success': False, 'message': '业体不存在'}), 404
    else:
        record = Customer()
        record.created_by = user.id
        # 操作人姓名快照：账号删除后记录仍可显示文本
        record.created_by_name = getattr(user, 'username', None) or getattr(user, 'full_name', None)
        if Customer.query.filter_by(cust_code=cust_code).first():
            return jsonify({'success': False, 'message': f'业体代码「{cust_code}」已存在'}), 400

    dupe = Customer.query.filter(Customer.cust_code == cust_code,
                                 Customer.id != (record.id or 0)).first()
    if dupe:
        return jsonify({'success': False, 'message': f'业体代码「{cust_code}」已存在'}), 400

    record.cust_code = cust_code
    record.cust_name = cust_name
    try:
        record.sort_no = int(data.get('sort_no') or 0)
    except (TypeError, ValueError):
        record.sort_no = 0
    record.is_active = bool(data.get('is_active', True))
    record.remark = (data.get('remark') or '').strip() or None

    db.session.add(record)
    db.session.commit()
    return jsonify({'success': True, 'item': record.to_dict()})


def customer_admin_delete(record_id):
    """DELETE /mes/api/customers/admin/<id> 删除业体。"""
    user, err = _customer_require()
    if err:
        return err

    from app_factory import db
    from models.customer import Customer

    record = db.session.get(Customer, record_id)
    if not record:
        return jsonify({'success': False, 'message': '业体不存在'}), 404
    deleted_name = (record.cust_name or '').strip()
    db.session.delete(record)
    # 联动清理用户对该业体的残留绑定：已删除业体不应继续留在用户的 tenant / tenant_scope，
    # 否则该账号会因绑定不存在的业体而查不到任何 MES 数据
    removed_users = _strip_tenant_from_users(deleted_name) if deleted_name else 0
    db.session.commit()
    resp = {'success': True}
    if removed_users:
        resp['message'] = '已删除业体，并解除 %d 个账号的绑定' % removed_users
    return jsonify(resp)


def _strip_tenant_from_users(tenant_name):
    """从所有用户绑定中移除指定业体，返回受影响用户数。

    tenant_scope 为逗号分隔集合，移除后重新写入（tenant 取剩余首个）；
    无剩余业体时二者置空。命中用户会同步失效权限/业体缓存。
    """
    from models.user_info import UserInfo
    from utils.tenant_scope import parse_tenants, apply_tenants

    affected = 0
    for u in UserInfo.query.all():
        # 保序合并：主业体在前，其余按 tenant_scope 原顺序
        ordered = parse_tenants(u.tenant_scope)
        primary = (u.tenant or '').strip()
        if primary and primary not in ordered:
            ordered.insert(0, primary)
        if tenant_name not in ordered:
            continue
        ordered.remove(tenant_name)
        apply_tenants(u, ordered)
        affected += 1
    return affected


# --------------------------------------------------------------------------
# 单价倍数规则维护：列表 / 新增 / 编辑 / 删除（复用单价登陆页面权限）
# --------------------------------------------------------------------------
def price_multiplier_list():
    """GET /mes/api/price/multipliers 倍数规则列表（支持作业者筛选，分页返回）。"""
    user, err = _require_perm('can_mes_price')
    if err:
        return err

    from models.price_multiplier import PriceMultiplier
    q = PriceMultiplier.query
    op = (request.args.get('operator') or '').strip()
    if op:
        q = q.filter(PriceMultiplier.operator == op)
    # 统一分页参数解析（page >= 1，per_page 上限 100），默认展示全部数据
    page, per_page = parse_page_per_page()
    pagination = (q.order_by(PriceMultiplier.start_date.desc(), PriceMultiplier.id.desc())
                  .paginate(page=page, per_page=per_page, error_out=False))
    return jsonify({
        'success': True,
        'items': [r.to_dict() for r in pagination.items],
        'page': pagination.page,
        'pages': pagination.pages,
        'total': pagination.total,
    })


def price_multiplier_save():
    """POST /mes/api/price/multipliers 新增或更新倍数规则（带 id 则更新）。"""
    user, err = _require_perm('can_mes_price')
    if err:
        return err

    from app_factory import db
    from models.price_multiplier import PriceMultiplier

    data = request.get_json(silent=True) or {}
    start_date = _to_date(data.get('start_date'))
    end_date = _to_date(data.get('end_date'))
    if not start_date or not end_date:
        return jsonify({'success': False, 'message': '生效开始/结束日期为必填'}), 400
    if end_date < start_date:
        return jsonify({'success': False, 'message': '结束日期不能早于开始日期'}), 400
    try:
        multiplier = float(data.get('multiplier') or 0)
    except (TypeError, ValueError):
        multiplier = 0
    if multiplier <= 0:
        return jsonify({'success': False, 'message': '倍数必须大于 0'}), 400

    rec_id = data.get('id')
    if rec_id:
        record = db.session.get(PriceMultiplier, int(rec_id))
        if not record:
            return jsonify({'success': False, 'message': '倍数规则不存在'}), 404
    else:
        record = PriceMultiplier()
        record.created_by = user.id
        record.created_by_name = getattr(user, 'username', None) or getattr(user, 'full_name', None)

    record.start_date = start_date
    record.end_date = end_date
    record.operator = (data.get('operator') or '').strip() or None
    record.multiplier = multiplier
    record.pno = (data.get('pno') or '').strip() or None
    record.remark = (data.get('remark') or '').strip() or None

    if not rec_id:
        db.session.add(record)
    db.session.commit()
    return jsonify({'success': True, 'item': record.to_dict()})


def price_multiplier_delete(record_id):
    """DELETE /mes/api/price/multipliers/<id> 删除倍数规则。"""
    user, err = _require_perm('can_mes_price')
    if err:
        return err

    from app_factory import db
    from models.price_multiplier import PriceMultiplier

    record = db.session.get(PriceMultiplier, record_id)
    if not record:
        return jsonify({'success': False, 'message': '倍数规则不存在'}), 404
    db.session.delete(record)
    db.session.commit()
    return jsonify({'success': True})


# --------------------------------------------------------------------------
# 注册 4 个页面的路由
# --------------------------------------------------------------------------
for _key, _cfg in PAGES.items():
    mes_mod_bp.add_url_rule(
        _cfg['route'], endpoint=f'{_key}_page', view_func=_make_page_view(_key))
    mes_mod_bp.add_url_rule(
        f'/api/{_key}', endpoint=f'{_key}_list', view_func=_make_list_view(_key),
        methods=['GET'])
    mes_mod_bp.add_url_rule(
        f'/api/{_key}', endpoint=f'{_key}_create', view_func=_make_create_view(_key),
        methods=['POST'])
    mes_mod_bp.add_url_rule(
        f'/api/{_key}/<int:record_id>', endpoint=f'{_key}_update',
        view_func=_make_update_view(_key), methods=['PUT'])
    if _key in ('production', 'quality'):
        # 单条查询 / 局部更新 / 提交前状态校验：本次仅生产与品质两个业务模块开放
        mes_mod_bp.add_url_rule(
            f'/api/{_key}/<int:record_id>', endpoint=f'{_key}_patch',
            view_func=_make_update_view(_key, partial=True), methods=['PATCH'])
        mes_mod_bp.add_url_rule(
            f'/api/{_key}/<int:record_id>', endpoint=f'{_key}_get',
            view_func=_make_get_view(_key), methods=['GET'])
        mes_mod_bp.add_url_rule(
            f'/api/{_key}/status-check', endpoint=f'{_key}_status_check',
            view_func=_make_status_check_view(_key), methods=['GET'])
        mes_mod_bp.add_url_rule(
            f'/api/{_key}/<int:record_id>/status-check', endpoint=f'{_key}_record_status_check',
            view_func=_make_status_check_view(_key, by_record=True), methods=['GET'])
    mes_mod_bp.add_url_rule(
        f'/api/{_key}/<int:record_id>', endpoint=f'{_key}_delete',
        view_func=_make_delete_view(_key), methods=['DELETE'])
    # 批量删除：plan/production/quality 新增独立权限；price 已在下方单独注册
    if _key in ('plan', 'production', 'quality'):
        mes_mod_bp.add_url_rule(
            f'/api/{_key}/batch_delete', endpoint=f'{_key}_batch_delete',
            view_func=_make_batch_delete_view(_key), methods=['POST'])
    mes_mod_bp.add_url_rule(
        f'/api/{_key}/export', endpoint=f'{_key}_export',
        view_func=_make_export_view(_key), methods=['GET'])
    # Excel 导入（仅配置了 upload_map 的页面注册）
    if _cfg.get('upload_map'):
        mes_mod_bp.add_url_rule(
            f'/api/{_key}/upload', endpoint=f'{_key}_upload',
            view_func=_make_upload_view(_key), methods=['POST'])
        # 模板下载（与导入共用 upload_map，保证模板列头与解析规则一致）
        mes_mod_bp.add_url_rule(
            f'/api/{_key}/template', endpoint=f'{_key}_template',
            view_func=_make_template_view(_key), methods=['GET'])

# 移动端填报页（生产入库 / 品质检查）
mes_mod_bp.add_url_rule(
    '/production/mobile', endpoint='production_mobile_page',
    view_func=_make_mobile_page_view('production'), methods=['GET'])
mes_mod_bp.add_url_rule(
    '/quality/mobile', endpoint='quality_mobile_page',
    view_func=_make_mobile_page_view('quality'), methods=['GET'])

# 计划登录专属：LOT 反查 + 单价提醒 + 业体主数据
mes_mod_bp.add_url_rule(
    '/api/plan/lot_lookup', endpoint='plan_lot_lookup',
    view_func=plan_lot_lookup, methods=['GET'])
mes_mod_bp.add_url_rule(
    '/api/plan/price_check', endpoint='plan_price_check',
    view_func=plan_price_check, methods=['GET'])
mes_mod_bp.add_url_rule(
    '/api/production/lot_suggestions', endpoint='production_lot_suggestions',
    view_func=production_lot_suggestions, methods=['GET'])
mes_mod_bp.add_url_rule(
    '/api/quality/lot_suggestions', endpoint='quality_lot_suggestions',
    view_func=quality_lot_suggestions, methods=['GET'])
mes_mod_bp.add_url_rule(
    '/api/quality/pending_lots', endpoint='quality_pending_lots',
    view_func=quality_pending_lots, methods=['GET'])
mes_mod_bp.add_url_rule(
    '/api/quality/pending_lots/export', endpoint='quality_pending_lots_export',
    view_func=quality_pending_lots_export, methods=['GET'])
mes_mod_bp.add_url_rule(
    '/api/production/lot_lookup', endpoint='production_lot_lookup',
    view_func=production_lot_lookup, methods=['GET'])
mes_mod_bp.add_url_rule(
    '/api/quality/lot_lookup', endpoint='quality_lot_lookup',
    view_func=quality_lot_lookup, methods=['GET'])
mes_mod_bp.add_url_rule(
    '/api/production/operators', endpoint='production_operators',
    view_func=production_operators, methods=['GET'])
mes_mod_bp.add_url_rule(
    '/api/customers', endpoint='customer_list',
    view_func=customer_list, methods=['GET'])
mes_mod_bp.add_url_rule(
    '/api/pno/vehicle', endpoint='pno_vehicle',
    view_func=pno_vehicle, methods=['GET'])
mes_mod_bp.add_url_rule(
    '/api/customers/admin', endpoint='customer_admin_list',
    view_func=customer_admin_list, methods=['GET'])
mes_mod_bp.add_url_rule(
    '/api/customers/admin', endpoint='customer_admin_save',
    view_func=customer_admin_save, methods=['POST'])
mes_mod_bp.add_url_rule(
    '/api/customers/admin/<int:record_id>', endpoint='customer_admin_delete',
    view_func=customer_admin_delete, methods=['DELETE'])

# MES API 的 HTTP 异常统一返回 JSON；页面仍走全局错误页
@mes_mod_bp.errorhandler(HTTPException)
def _mes_api_http_error(e):
    """仅 /mes/api/ 路径返回 JSON，避免前端解析 HTML 错误页失败。"""
    if not request.path.startswith('/mes/api/'):
        return e
    return jsonify({'success': False, 'message': e.description or '请求失败'}), e.code


# 单价批量删除（单价登陆页列表勾选后一次删除多条）
mes_mod_bp.add_url_rule(
    '/api/price/batch_delete', endpoint='price_batch_delete',
    view_func=price_batch_delete, methods=['POST'])

# 单价倍数规则（单价登陆页维护）
mes_mod_bp.add_url_rule(
    '/api/price/multipliers', endpoint='price_multiplier_list',
    view_func=price_multiplier_list, methods=['GET'])
mes_mod_bp.add_url_rule(
    '/api/price/multipliers', endpoint='price_multiplier_save',
    view_func=price_multiplier_save, methods=['POST'])
mes_mod_bp.add_url_rule(
    '/api/price/multipliers/<int:record_id>', endpoint='price_multiplier_delete',
    view_func=price_multiplier_delete, methods=['DELETE'])
