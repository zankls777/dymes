# -*- coding: utf-8 -*-
"""MES 结算清单模块蓝图（原「MES 分组」页面改造而来）

功能：列出指定区间内作业的品番 / LOT / 作业者 / 计划数量 / 作业数量(生产入库) /
包装数量与包装时间(品质检查)，并显示单价与结算金额。

数据关联键：品番(pno) + LOT(lot_no) + 作业者(operator)。
    - 作业者：同一品番+LOT 下不同作业者单独成行，不合并
    - 计划数量：plan_login.plan_qty
    - 作业数量：production_inbound.inbound_qty 汇总（按作业者）
    - 包装数量/时间：每条 quality_check 记录独立成行，不跨记录/包装日期合并
    - 单价倍数：按 作业者 + 包装日期 + 品番 匹配 PriceMultiplier，无匹配按 1.0
    - 最终单价：品番基价 × 单价倍数；结算 = 包装数量 × 最终单价

币种处理：unit_price 存在 CNY/JPY/USD 多币种，按币种分组汇总金额，
          不做汇率换算，避免引入不准确的换算结果。

权限编码（与 utils/permission_catalog.py 一致）：
    页面访问 can_mes_group；导出 can_mes_group_download
"""
import csv
import io
import logging
from datetime import datetime, date

from flask import (
    Blueprint, request, jsonify, render_template, redirect, url_for,
    flash, session, make_response
)

logger = logging.getLogger(__name__)

mes_bp = Blueprint('mes', __name__, url_prefix='/mes')

# 权限编码（与 utils/permission_catalog.py 保持一致）
PERM_PAGE = 'can_mes_group'
PERM_DOWNLOAD = 'can_mes_group_download'
PERM_UNMASK = 'can_mes_group_unmask'   # 查看结算单价/金额（未授权则脱敏）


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


def _require_perm(perm_code):
    """校验权限，返回 (user, None) 或 (None, response)。"""
    user = _current_user()
    if user is None:
        return None, (jsonify({'success': False, 'message': '未登录'}), 401)
    if not _has_perm(user, perm_code):
        return None, (jsonify({'success': False, 'message': '权限不足'}), 403)
    return user, None


def _group_tenants(user):
    """当前用户可访问的业体列表；管理员返回空列表表示不限制。

    兼容单业体(tenant)与多业体(tenant_scope，逗号分隔)账号，
    自包含解析以避免依赖其他进行中模块。
    """
    if user is None or getattr(user, 'is_admin', False):
        return []
    scope = getattr(user, 'tenant_scope', '') or ''
    primary = (getattr(user, 'tenant', '') or '').strip()
    parts = [p.strip() for p in str(scope).replace('，', ',').replace('、', ',').split(',')
             if p.strip()]
    if primary and primary not in parts:
        parts.insert(0, primary)
    return parts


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
    """把包装时间筛选值解析为 datetime。

    兼容 'YYYY-MM-DDTHH:MM' / 'YYYY-MM-DD HH:MM' / 'YYYY-MM-DD' 三种写法，
    仅日期时按当天 00:00 处理（上界由调用方按 23:59:59 处理）。
    """
    val = (val or '').strip().replace('T', ' ')
    if not val:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(val, fmt)
        except ValueError:
            continue
    return None


# --------------------------------------------------------------------------
# 页面
# --------------------------------------------------------------------------
@mes_bp.route('/group')
def group_page():
    """MES 结算清单页面。未登录跳登录；无权限跳 403。"""
    if 'user_id' not in session:
        return redirect(url_for('main.login', next=request.url))

    user = _current_user()
    if not _has_perm(user, PERM_PAGE):
        flash('您没有 MES 结算清单页面的访问权限', 'error')
        from routes import forbidden_page
        return forbidden_page('您没有 MES 结算清单页面的访问权限')

    resp = make_response(render_template(
        'mes_group.html',
        page_title='MES 结算清单',
        can_download=_has_perm(user, PERM_DOWNLOAD),
        can_unmask=_has_perm(user, PERM_UNMASK),   # 单价/金额是否可见（否则前端打码）
    ))
    # 页面含交互逻辑，禁用缓存避免浏览器执行旧版本脚本
    resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return resp


# --------------------------------------------------------------------------
# 结算数据聚合
# --------------------------------------------------------------------------
def _sum_by_lot(Model, qty_field, date_field, date_from, date_to,
                extra_filters=None):
    """按 (pno, lot_no) 汇总某表数量：返回 {(pno, lot_no): 合计}。

    extra_filters 为额外等值筛选条件列表 [(column, value), ...]，
    用于按作业者(operator)、客户(customer)等维度过滤后再汇总。
    """
    from app_factory import db
    qty_col = getattr(Model, qty_field)
    q = db.session.query(Model.pno, Model.lot_no,
                         db.func.coalesce(db.func.sum(qty_col), 0))
    if date_field and (date_from or date_to):
        date_col = getattr(Model, date_field)
        if date_from:
            q = q.filter(date_col >= date_from)
        if date_to:
            q = q.filter(date_col <= date_to)
    # 附加等值筛选（作业者 / 客户）
    for col, val in (extra_filters or []):
        q = q.filter(col == val)
    q = q.group_by(Model.pno, Model.lot_no)
    return {(pno or '', lot or ''): int(total or 0) for pno, lot, total in q.all()}


def _pno_customer_map(pnos, date_from, date_to):
    """取品番对应的客户：返回 {pno: 客户}。

    客户来自 plan_login；同一品番取最新一条非空客户值。
    """
    if not pnos:
        return {}
    from app_factory import db
    from models.plan_login import PlanLogin

    q = db.session.query(PlanLogin.pno, PlanLogin.customer,
                         PlanLogin.plan_date).filter(PlanLogin.pno.in_(list(pnos)))
    if date_from:
        q = q.filter(PlanLogin.plan_date >= date_from)
    if date_to:
        q = q.filter(PlanLogin.plan_date <= date_to)
    # 按品番+日期倒序，第一个非空客户即为最新
    rows = q.order_by(PlanLogin.pno.asc(), PlanLogin.plan_date.desc()).all()
    result = {}
    for pno, customer, _d in rows:
        if pno in result:
            continue
        if customer:
            result[pno] = customer
    return result


def _pno_price_info_map(pnos):
    """批量取品番最新单价与币种：返回 {pno: (price, currency)}。

    作为「单价（基价）」列：取生效日期不晚于今天的最新一条。
    最终单价优先用生产入库快照；无入库记录时回退该基价。
    """
    if not pnos:
        return {}
    from app_factory import db
    from models.unit_price import UnitPrice
    today = date.today()
    result = {}
    rows = (UnitPrice.query.filter(UnitPrice.pno.in_(list(pnos)))
            .order_by(UnitPrice.pno.asc(), UnitPrice.effective_date.desc(), UnitPrice.id.desc())
            .all())
    for r in rows:
        if r.pno in result:
            continue
        if r.effective_date and r.effective_date > today:
            continue
        if r.unit_price is not None:
            result[r.pno] = (float(r.unit_price), (r.currency or 'CNY').upper())
    return result


def _lot_remark_map(date_from, date_to):
    """收集计划登录 / 生产入库 / 品质检查三个环节的备注。

    返回 {(pno, lot_no): [备注...]}：同一 LOT 内按环节顺序去重，
    由 _build_settlement 只在该 LOT 首行展示。
    """
    from app_factory import db
    from models.plan_login import PlanLogin
    from models.production_inbound import ProductionInbound
    from models.quality_check import QualityCheck

    result = {}

    def _collect(query, model, date_field):
        """按区间查询某表备注并合并去重。"""
        if date_field and (date_from or date_to):
            col = getattr(model, date_field)
            if date_from:
                query = query.filter(col >= date_from)
            if date_to:
                query = query.filter(col <= date_to)
        for pno, lot, remark in query.all():
            text = (remark or '').strip()
            if not text:
                continue
            lst = result.setdefault((pno or '', lot or ''), [])
            if text not in lst:
                lst.append(text)

    _collect(db.session.query(PlanLogin.pno, PlanLogin.lot_no, PlanLogin.remark),
             PlanLogin, 'plan_date')
    _collect(db.session.query(ProductionInbound.pno, ProductionInbound.lot_no,
                              ProductionInbound.remark),
             ProductionInbound, 'inbound_date')
    _collect(db.session.query(QualityCheck.pno, QualityCheck.lot_no,
                              QualityCheck.remark),
             QualityCheck, 'check_date')
    return result


def _prod_group(date_from, date_to):
    """按 (品番, LOT, 作业者) 汇总生产入库数量与最晚入库日期。

    生产数量只用于展示进度，不参与单价/金额计算；
    最晚入库日期用于「有生产无包装」行预览倍数规则。
    """
    from app_factory import db
    from models.production_inbound import ProductionInbound

    q = db.session.query(
        ProductionInbound.pno, ProductionInbound.lot_no, ProductionInbound.operator,
        db.func.coalesce(db.func.sum(ProductionInbound.inbound_qty), 0),
        db.func.max(ProductionInbound.inbound_date),
    )
    if date_from:
        q = q.filter(ProductionInbound.inbound_date >= date_from)
    if date_to:
        q = q.filter(ProductionInbound.inbound_date <= date_to)
    q = q.group_by(ProductionInbound.pno, ProductionInbound.lot_no,
                   ProductionInbound.operator)
    return {(pno or '', lot or '', (op or '').strip()):
            {'qty': int(qty or 0), 'last_date': last_date}
            for pno, lot, op, qty, last_date in q.all()}


def _pack_records(date_from, date_to, pack_from=None, pack_to=None):
    """取品质检查(包装)记录，每条记录独立返回，不合并。

    返回 [(记录, 包装时间 datetime 或 None), ...]，按包装时间升序。
    日期区间按 check_date 过滤；包装时间区间按 check_at 过滤，
    check_at 为空时回退 check_date 当天 00:00。
    """
    from models.quality_check import QualityCheck

    q = QualityCheck.query
    if date_from:
        q = q.filter(QualityCheck.check_date >= date_from)
    if date_to:
        q = q.filter(QualityCheck.check_date <= date_to)
    q = q.order_by(QualityCheck.check_date.asc(), QualityCheck.check_at.asc(),
                   QualityCheck.id.asc())

    # 上界为整点时补到 59 秒，避免漏掉同一分钟内的记录
    end = pack_to
    if end and end.second == 0 and end.microsecond == 0:
        end = end.replace(second=59)

    result = []
    for rec in q.all():
        if rec.check_at:
            pack_dt = rec.check_at
        elif rec.check_date:
            pack_dt = datetime.combine(rec.check_date, datetime.min.time())
        else:
            pack_dt = None
        if pack_from or end:
            if pack_dt is None:
                continue
            if pack_from and pack_dt < pack_from:
                continue
            if end and pack_dt > end:
                continue
        result.append((rec, pack_dt))
    return result


def _match_multiplier(operator, on_date, pno):
    """按 作业者 + 日期 + 品番 匹配单价倍数；无匹配或作业者为空按 1.0。"""
    if not operator or not on_date:
        return 1.0
    from routes_mes_modules import _match_price_multiplier
    value, _rule = _match_price_multiplier(operator, on_date, pno or '')
    return float(value) if value is not None else 1.0


def _build_settlement(date_from, date_to, operator=None, customer=None,
                      pack_from=None, pack_to=None, tenant=None, allowed_tenants=None):
    """生成结算清单：每条品质检查(包装)记录独立成行，不跨记录/包装日期合并。

    列口径（与页面 13 列一致）：
        LOT数量 / 计划数量：plan_login.plan_qty（同一 LOT 仅首行展示）
        生产数量：production_inbound.inbound_qty 汇总
                  （同一 品番+LOT+作业者 仅首行展示）
        包装数量 / 包装时间：该条 quality_check 记录的值，每条记录一行
        单价：品番最新生效单价（基价）
        单价倍数：按 作业者 + 包装日期 + 品番 匹配 PriceMultiplier，无匹配 1.0
        最终单价：单价 × 单价倍数
        结算：包装数量 × 最终单价（仅包装数量 > 0 时计算）
        备注：计划登录 / 生产入库 / 品质检查三环节备注，同一 LOT 仅首行展示

    行来源：包装记录逐条成行；有生产无包装的作业者补待包装行；
            仅有计划的 LOT 补一行（作业者为空），保证进度可见。
    """
    from models.plan_login import PlanLogin
    from app_factory import db

    # 计划数量属于 LOT 主数据，不应被结算日期裁剪：
    # 典型场景是计划登录在 11 月、生产/包装在 12 月，按结算区间过滤
    # plan_date 会让计划数量显示为 0。
    # plan_map_all 用于给已有明细行补充计划量（跨期也能取到）；
    # plan_map_period 仅用于「仅有计划」补行，避免历史所有计划 LOT 涌入本期清单。
    plan_map_all = _sum_by_lot(PlanLogin, 'plan_qty', 'plan_date', None, None)
    plan_map_period = _sum_by_lot(PlanLogin, 'plan_qty', 'plan_date', date_from, date_to)
    # 业体以计划登录为准（跨期全量），供行展示、筛选与隔离共用
    plan_tenant_rows = db.session.query(PlanLogin.pno, PlanLogin.lot_no, PlanLogin.customer).all()
    plan_tenant_map = {}
    for pno, lot, cust in plan_tenant_rows:
        key = ((pno or '').strip(), (lot or '').strip())
        plan_tenant_map.setdefault(key, (cust or '').strip())
    prod_group = _prod_group(date_from, date_to)
    pack_records = _pack_records(date_from, date_to, pack_from, pack_to)

    # 涉及到的品番：计划 / 生产 / 包装三处合并
    pnos = {pno for pno, _lot in plan_map_period}
    pnos |= {pno for pno, _lot, _op in prod_group}
    pnos |= {(rec.pno or '').strip() for rec, _dt in pack_records}
    pnos.discard('')

    price_info = _pno_price_info_map(pnos)
    remark_map = _lot_remark_map(date_from, date_to)

    # 客户过滤品番集合：基于本期涉及的品番（计划/生产/包装），避免历史计划全部涌入
    allowed_pnos = None
    if customer:
        customer_map = _pno_customer_map(pnos, date_from, date_to)
        allowed_pnos = {p for p in pnos if customer_map.get(p) == customer}

    def _tenant_ok(pno, lot):
        """业体过滤/隔离：以计划登录业体为准，空白计划归属未知业体。

        allowed_tenants 非空表示当前账号受限（多业体账号的白名单）；
        tenant 是页面手动筛选值。两者同时生效。
        """
        t = plan_tenant_map.get((pno, lot), '')
        if allowed_tenants and t not in allowed_tenants:
            return False
        if tenant and t != tenant:
            return False
        return True

    def _keep(pno, op, lot=''):
        """行级过滤：业体、客户（品番）、作业者。"""
        if not _tenant_ok(pno, lot):
            return False
        if allowed_pnos is not None and pno not in allowed_pnos:
            return False
        return not operator or (op or '') == operator

    # 同一 LOT 出现过的具名作业者，用于多人作业提示
    lot_ops = {}
    for pno, lot, op in prod_group:
        if op:
            lot_ops.setdefault((pno, lot), set()).add(op)
    for rec, _dt in pack_records:
        op = (rec.operator or '').strip()
        if op:
            lot_ops.setdefault(((rec.pno or '').strip(),
                                (rec.lot_no or '').strip()), set()).add(op)

    def _base_row(pno, lot, op):
        """构造一行公共字段：数量/金额由调用方按记录覆盖。"""
        base_price, currency = price_info.get(pno, (0.0, 'CNY'))
        # 计划量跨期取全量，保证「11月计划、12月包装」的 LOT 仍能显示计划数量
        plan_qty = int(plan_map_all.get((pno, lot), 0))
        return {
            'pno': pno, 'lot_no': lot, 'operator': op,
            'tenant': plan_tenant_map.get((pno, lot), ''),
            'lot_qty': plan_qty, 'plan_qty': plan_qty,
            'work_qty': 0, 'pack_qty': 0, 'pack_time': '',
            'price': round(base_price, 4) if base_price else '',
            'multiplier': 1.0 if base_price else '',
            'final_price': round(base_price, 4) if base_price else '',
            'amount': '', 'remark': '', 'currency': currency,
        }

    rows = []
    packed_keys = set()   # 已有包装记录的 (品番,LOT,作业者)

    # 1) 包装记录逐条成行：数量/时间/倍数均取该条记录，不合并
    for rec, pack_dt in pack_records:
        pno = (rec.pno or '').strip()
        lot = (rec.lot_no or '').strip()
        op = (rec.operator or '').strip()
        if not _keep(pno, op, lot):
            continue
        row = _base_row(pno, lot, op)
        base_price = float(row['price']) if row['price'] != '' else 0.0
        # 包装日期用于匹配倍数：优先 check_at 的日期，缺失回退 check_date
        on_date = pack_dt.date() if pack_dt else rec.check_date
        multiplier = _match_multiplier(op, on_date, pno)
        final_price = round(base_price * multiplier, 4) if base_price else 0.0
        pack_qty = int(rec.check_qty or 0)
        row.update({
            'pack_qty': pack_qty,
            'pack_time': pack_dt.strftime('%Y-%m-%d %H:%M') if pack_dt else '',
            'multiplier': round(multiplier, 4) if base_price else '',
            'final_price': round(final_price, 4) if final_price else '',
            'amount': (round(pack_qty * final_price, 2)
                       if (pack_qty > 0 and final_price > 0) else ''),
        })
        rows.append(row)
        packed_keys.add((pno, lot, op))

    # 2) 有生产但无包装的作业者：补待包装行（数量 0、金额空）
    for (pno, lot, op), info in prod_group.items():
        if (pno, lot, op) in packed_keys or not _keep(pno, op, lot):
            continue
        row = _base_row(pno, lot, op)
        base_price = float(row['price']) if row['price'] != '' else 0.0
        # 未包装时倍数按最晚入库日期预览，金额仍不计算
        multiplier = _match_multiplier(op, info.get('last_date'), pno)
        final_price = round(base_price * multiplier, 4) if base_price else 0.0
        row.update({
            'multiplier': round(multiplier, 4) if base_price else '',
            'final_price': round(final_price, 4) if final_price else '',
        })
        rows.append(row)

    # 3) 仅有计划的 LOT：补一行（作业者空），保证计划进度可见。
    # 仅按本结算区间内的计划补行，避免历史所有计划 LOT 都涌入清单。
    active_lots = {(r['pno'], r['lot_no']) for r in rows}
    for (pno, lot), _plan_qty in plan_map_period.items():
        if (pno, lot) in active_lots or operator or not _keep(pno, '', lot):
            continue
        rows.append(_base_row(pno, lot, ''))

    # 排序：品番 -> LOT -> 已包装在前按包装时间升序 -> 作业者
    rows.sort(key=lambda r: (r['pno'], r['lot_no'], r['pack_time'] == '',
                             r['pack_time'] or '', r['operator']))

    # 同一 LOT 仅首行展示 LOT数量/计划数量/备注；
    # 同一 品番+LOT+作业者 仅首行展示生产数量
    seen_lot = set()
    seen_work = set()
    for r in rows:
        lot_key = (r['pno'], r['lot_no'])
        if lot_key in seen_lot:
            r['lot_qty'] = ''
            r['plan_qty'] = ''
            r['remark'] = ''
        else:
            seen_lot.add(lot_key)
            lot_remarks = list(remark_map.get(lot_key, []))
            if len(lot_ops.get(lot_key) or ()) > 1 and not lot_remarks:
                lot_remarks.append('当同一个LOT多人作业时，包装时选择作业者')
            r['remark'] = '；'.join(lot_remarks)
        work_key = (r['pno'], r['lot_no'], r['operator'])
        if work_key in seen_work:
            r['work_qty'] = ''
        else:
            seen_work.add(work_key)
            r['work_qty'] = int((prod_group.get(work_key) or {}).get('qty', 0))
    return rows


def _mask_settlement(rows, summary):
    """脱敏：抹去单价/倍数/最终单价/币种/金额，仅保留数量等非敏感数据。

    未获「查看结算单价/金额」权限时，服务端必须移除敏感值，
    避免仅靠前端打码而被直接调用接口绕过。
    """
    for r in rows:
        r['price'] = ''
        r['multiplier'] = ''
        r['final_price'] = ''
        r['currency'] = ''
        r['amount'] = ''
    # 汇总仅保留包装数量，金额归空；按业体+币种分组
    masked = [{'tenant': s['tenant'], 'currency': '', 'pack_qty': s['pack_qty'], 'amount': ''}
              for s in summary]
    return rows, masked


def _currency_summary(rows):
    """按业体+币种汇总：返回 [{tenant, currency, pack_qty, amount}, ...]。

    口径与明细一致：包装数量合计 + 结算金额合计
    （结算 = 包装数量 × 最终单价，仅统计已包装的 LOT）。
    分开计费：不同业体即使币种相同也分别汇总。
    """
    buckets = {}
    for r in rows:
        pack_qty = int(r.get('pack_qty') or 0)
        # 未包装且无金额的行不计入汇总
        if pack_qty <= 0 and r['amount'] == '':
            continue
        tenant = r.get('tenant') or ''
        cur = r.get('currency') or 'CNY'
        b = buckets.setdefault((tenant, cur), {
            'tenant': tenant, 'currency': cur, 'pack_qty': 0, 'amount': 0.0,
        })
        b['pack_qty'] += pack_qty
        if r['amount'] != '':
            b['amount'] += r['amount']
    result = list(buckets.values())
    for b in result:
        b['amount'] = round(b['amount'], 2)
    result.sort(key=lambda x: (x['tenant'], x['currency']))
    return result


# --------------------------------------------------------------------------
# 结算清单 API
# --------------------------------------------------------------------------
@mes_bp.route('/api/settlement', methods=['GET'])
def settlement_list():
    """结算清单列表：区间内 品番/LOT 的计划/作业/包装数量 + 单价 + 结算金额。"""
    user, err = _require_perm(PERM_PAGE)
    if err:
        return err

    date_from = _to_date(request.args.get('date_from'))
    date_to = _to_date(request.args.get('date_to'))
    pack_from = _to_datetime(request.args.get('pack_from'))
    pack_to = _to_datetime(request.args.get('pack_to'))
    keyword = (request.args.get('keyword') or '').strip()
    operator = (request.args.get('operator') or '').strip()
    customer = (request.args.get('customer') or '').strip()
    tenant = (request.args.get('tenant') or '').strip()
    # 非管理员只能看自己所属业体；管理员不限制
    allowed_tenants = _group_tenants(user)

    rows = _build_settlement(date_from, date_to, operator=operator, customer=customer,
                             pack_from=pack_from, pack_to=pack_to,
                             tenant=tenant, allowed_tenants=allowed_tenants)

    # 关键字筛选：品番 / LOT 模糊匹配
    if keyword:
        kw = keyword.lower()
        rows = [r for r in rows
                if kw in r['pno'].lower() or kw in r['lot_no'].lower()]

    summary = _currency_summary(rows)
    # 无「查看单价/金额」权限时，服务端直接脱敏
    can_unmask = _has_perm(user, PERM_UNMASK)
    if not can_unmask:
        rows, summary = _mask_settlement(rows, summary)

    return jsonify({
        'success': True,
        'items': rows,
        'total': len(rows),
        'summary': summary,
        'can_unmask': can_unmask,
    })


@mes_bp.route('/api/settlement/options', methods=['GET'])
def settlement_options():
    """结算清单筛选下拉选项：作业者列表 + 客户列表（去重）。"""
    user, err = _require_perm(PERM_PAGE)
    if err:
        return err

    from app_factory import db
    from models.production_inbound import ProductionInbound
    from models.plan_login import PlanLogin
    from models.quality_check import QualityCheck

    # 作业者：生产入库 + 品质检查(包装) 合并去重（包装作业者可能只出现在品质检查中）
    op_set = set()
    for Model in (ProductionInbound, QualityCheck):
        rows = (db.session.query(Model.operator)
                .filter(Model.operator.isnot(None), Model.operator != '')
                .distinct().all())
        op_set.update(r[0] for r in rows)
    # 客户：计划登录去重
    cust_rows = (db.session.query(PlanLogin.customer)
                 .filter(PlanLogin.customer.isnot(None),
                         PlanLogin.customer != '')
                 .distinct().order_by(PlanLogin.customer.asc()).all())
    # 业体：计划登录去重（与「业体以计划登录为准」一致）
    allowed = _group_tenants(user)
    q = (db.session.query(PlanLogin.customer)
         .filter(PlanLogin.customer.isnot(None), PlanLogin.customer != ''))
    if allowed:
        q = q.filter(PlanLogin.customer.in_(allowed))
    tenant_rows = q.distinct().order_by(PlanLogin.customer.asc()).all()

    return jsonify({
        'success': True,
        'operators': sorted(op_set),
        'customers': [r[0] for r in cust_rows],
        'tenants': [r[0] for r in tenant_rows],
    })


# 结算清单导出的中文表头（与页面 14 列一致：业体 + 原 13 列）
_EXPORT_HEADERS = [
    ('tenant', '业体'), ('pno', '品番'), ('lot_no', 'LOT'),
    ('lot_qty', 'LOT数量'), ('plan_qty', '计划数量'),
    ('operator', '作业者'), ('work_qty', '生产数量'), ('pack_qty', '包装数量'),
    ('pack_time', '包装时间'),
    ('price', '单价'), ('multiplier', '单价倍数'), ('final_price', '最终单价'),
    ('amount', '结算'), ('remark', '备注'),
]


@mes_bp.route('/api/settlement/export', methods=['GET'])
def settlement_export():
    """导出结算清单为 CSV（UTF-8 BOM），并附按币种汇总行。"""
    user, err = _require_perm(PERM_DOWNLOAD)
    if err:
        return err

    date_from = _to_date(request.args.get('date_from'))
    date_to = _to_date(request.args.get('date_to'))
    pack_from = _to_datetime(request.args.get('pack_from'))
    pack_to = _to_datetime(request.args.get('pack_to'))
    keyword = (request.args.get('keyword') or '').strip()
    operator = (request.args.get('operator') or '').strip()
    customer = (request.args.get('customer') or '').strip()
    tenant = (request.args.get('tenant') or '').strip()
    allowed_tenants = _group_tenants(user)

    rows = _build_settlement(date_from, date_to, operator=operator, customer=customer,
                             pack_from=pack_from, pack_to=pack_to,
                             tenant=tenant, allowed_tenants=allowed_tenants)
    if keyword:
        kw = keyword.lower()
        rows = [r for r in rows
                if kw in r['pno'].lower() or kw in r['lot_no'].lower()]

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([label for _k, label in _EXPORT_HEADERS])
    # 先按原始数据汇总，再与明细一起脱敏，避免脱敏后币种丢失导致汇总错乱
    summary = _currency_summary(rows)
    if not _has_perm(user, PERM_UNMASK):
        rows, summary = _mask_settlement(rows, summary)
    for r in rows:
        writer.writerow(['' if r.get(k) is None else r.get(k) for k, _label in _EXPORT_HEADERS])

    # 按业体+币种汇总：追加空行 + 汇总区，便于财务分业体核对
    if summary:
        writer.writerow([])
        writer.writerow(['业体', '币种', '包装数量合计', '结算金额合计'])
        for b in summary:
            writer.writerow([b['tenant'], b['currency'], b['pack_qty'], b['amount']])

    # UTF-8 BOM 保证 Excel 正确识别中文
    content = '\ufeff' + buf.getvalue()
    resp = make_response(content)
    resp.headers['Content-Type'] = 'text/csv; charset=utf-8'
    resp.headers['Content-Disposition'] = 'attachment; filename=mes_settlement.csv'
    return resp
