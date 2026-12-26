# -*- coding: utf-8 -*-
"""EO 变更确认：同一车种下，对比相同品番不同 EO 的 SubList / UsageList 差异。

业务背景：
    同一车种（VehicleType）下有多个品番（SubPno），每个品番会随 EO 变更产生多个版本
    （EoKsc）。EO 变更确认要回答「新版 EO 相对旧版 EO，哪些线束明细/部品用量变了」。

对比口径（关键设计，已用全库数据验证唯一性）：
    - SubList   匹配键：Circuit（回路号）。全库范围内 (车种,品番,EO) 内 Circuit 唯一。
    - UsageList 匹配键：KscPno + Length。卷材类部品按长度拆多行，必须让 Length 参与键，
      否则会把多行卷材误判为一行修改。
    - 对比字段：除匹配键外的全部业务字段逐字段比较（None 与空串等价）。
    - 数据范围：deleted=0 且 is_frozen=0，与 SubList / UsageList 列表页口径一致。

差异分类：
    added    对比EO有、基准EO没有；
    removed  基准EO有、对比EO没有；
    modified 同匹配键但字段值不同（保留字段级 before/after）。
"""

import io
import re
import time

from flask import (Blueprint, flash, jsonify, redirect, render_template, request,
                   send_file, session, url_for)
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import func

from app_factory import db
from models.file_info import FileInfo
from models.operation_log import OperationType, TargetType
from models.sub_list import SubList
from models.usage_list import UsageList
from utils.operation_logger import log_action
from utils.permission_utils import check_permission

eo_bp = Blueprint('eo_confirm', __name__, url_prefix='/eo_change_confirm')

PAGE_PERM = 'can_eo_change_confirm'
EXPORT_PERM = 'can_eo_change_confirm_export'

MAX_PARTS = 200          # 单次批量对比的品番上限，避免一次请求过久
VEHICLE_CACHE_TTL = 600  # 车种列表缓存秒数（distinct 全表扫描较慢）
DIFF_KEYS = ('added', 'removed', 'modified')

# SubList 对比字段：(字段名, 中文表头)。Circuit 权重最高，作为匹配键。
SUB_KEY_FIELDS = ('Circuit',)
SUB_FIELDS = [
    ('GroupNo', '组号'), ('GroupOrder', '组内顺序'),
    ('SetCode', '套线编码'), ('CutCode', '切断编码'),
    ('Circuit', '回路号'),
    ('Wire', '线种'), ('WireCode', '线代码'), ('Color', '颜色'), ('SQ', '线径'),
    ('Length_Cut', '切断长度'), ('Length_Cut2', '切断长度2'),
    ('Tml1', '端子1'), ('Tml2', '端子2'),
    ('Strip1', '剥线长度1'), ('Strip2', '剥线长度2'),
    ('Rel1', '继电器1'), ('Rel2', '继电器2'),
    ('Seal1', '密封件1'), ('Seal2', '密封件2'),
    ('SubComp1', '组件1'), ('SubComp2', '组件2'),
    ('M_ST1', '标记1'), ('M_ST2', '标记2'), ('M_ST3', '标记3'), ('M_ST4', '标记4'),
    ('Joint_Points', '连接点'), ('Remark1', '备注1'), ('Remark2', '备注2'),
]

# UsageList 对比字段；匹配键为 KscPno + Length
USE_KEY_FIELDS = ('KscPno', 'Length')
USE_FIELDS = [
    ('Comp_Kind', '部品大分类'), ('Detail_Kind', '明细分类'),
    # KscPno 用「部品品番」而非「品番」，避免与行首的 SubPno 品番列重名
    ('KscPno', '部品品番'), ('Part_Name', '品名'),
    ('Usage', '使用数量'), ('Length', '长度'),
]

# 差异类型：(中文名, Excel 底色)
DIFF_TYPES = {
    'added': ('新增', 'FFE6FFED'),
    'removed': ('删除', 'FFFDECEA'),
    'modified': ('修改', 'FFFFF7E0'),
}

_vehicle_cache = {'at': 0.0, 'items': []}
# 品番清单缓存：车种 -> (时间戳, 结果)。建成覆盖索引后查询已很快，
# 缓存用于避免用户反复切换车种时重复扫描百万行表。
_parts_cache = {}
PARTS_CACHE_TTL = 300


# ---------------------------------------------------------------- 通用工具

def _s(value):
    """字段值归一化：None 与空串等价，其余去首尾空白。"""
    return '' if value is None else str(value).strip()


def _guard(perm=PAGE_PERM):
    """登录 + 权限校验，通过时返回 None，否则返回错误响应。"""
    if not session.get('user_id'):
        return jsonify({'success': False, 'error': '未登录'}), 401
    if not check_permission(session['user_id'], perm):
        return jsonify({'success': False, 'error': '您没有该操作的权限'}), 403
    return None


def _index_rows(rows, key_fields, fields):
    """按业务键把 ORM 行建成字典，键重复时追加 `#序号` 后缀，避免覆盖丢行。"""
    out, counter = {}, {}
    for row in rows:
        base = ' | '.join(_s(getattr(row, f)) for f in key_fields)
        seq = counter.get(base, 0)
        counter[base] = seq + 1
        out[base if seq == 0 else f'{base}#{seq}'] = {f: _s(getattr(row, f)) for f, _ in fields}
    return out


def _diff_maps(base_map, cmp_map, fields, key_fields):
    """计算两份索引的差异，返回 added / removed / modified。"""
    labels = dict(fields)
    diff_fields = [f for f, _ in fields if f not in key_fields]

    base_keys, cmp_keys = set(base_map), set(cmp_map)
    added = [{'key': k, 'values': cmp_map[k]} for k in sorted(cmp_keys - base_keys)]
    removed = [{'key': k, 'values': base_map[k]} for k in sorted(base_keys - cmp_keys)]

    modified = []
    for k in sorted(base_keys & cmp_keys):
        changes = [{'field': f, 'label': labels.get(f, f),
                    'base': base_map[k].get(f, ''), 'compare': cmp_map[k].get(f, '')}
                   for f in diff_fields
                   if base_map[k].get(f, '') != cmp_map[k].get(f, '')]
        if changes:
            modified.append({'key': k, 'values': base_map[k], 'changes': changes})
    return {'added': added, 'removed': removed, 'modified': modified}


def _fetch(model, vehicle, part, eo, include_frozen=False):
    """取某车种+品番+EO 的明细行。

    include_frozen=False（默认）：仅未删除且未冻结，与 SubList / UsageList 列表页口径一致；
    include_frozen=True：包含已冻结的历史版本，用于追溯 EO 历史演进。
    注意：已验证「车种+品番+EO」在含冻结口径下仍唯一对应一份来源文件，
    匹配键（Circuit / KscPno+Length）也不会重复，因此两种口径都可以安全对比。
    """
    query = model.query.filter(
        model.VehicleType == vehicle, model.SubPno == part, model.EoKsc == eo,
        model.deleted == False)  # noqa: E712
    if not include_frozen:
        query = query.filter(model.is_frozen == False)  # noqa: E712
    return query.all()


def _compare_scope(model, key_fields, fields, vehicle, part, base_eo, cmp_eo,
                   include_frozen=False):
    """对比一个数据表在两个 EO 下的差异。"""
    base_rows = _fetch(model, vehicle, part, base_eo, include_frozen)
    cmp_rows = _fetch(model, vehicle, part, cmp_eo, include_frozen)
    diff = _diff_maps(_index_rows(base_rows, key_fields, fields),
                      _index_rows(cmp_rows, key_fields, fields), fields, key_fields)
    return {
        'rows': {'base': len(base_rows), 'compare': len(cmp_rows)},
        'summary': {k: len(diff[k]) for k in DIFF_KEYS},
        **diff,
    }


def _compare_one(vehicle, part, base_eo, cmp_eo, include_frozen=False):
    """对比单个品番的两个 EO，返回 SubList / UsageList 两组差异。"""
    return {
        'part': part, 'base_eo': base_eo, 'compare_eo': cmp_eo,
        'sublist': _compare_scope(SubList, SUB_KEY_FIELDS, SUB_FIELDS,
                                  vehicle, part, base_eo, cmp_eo, include_frozen),
        'usagelist': _compare_scope(UsageList, USE_KEY_FIELDS, USE_FIELDS,
                                    vehicle, part, base_eo, cmp_eo, include_frozen),
    }


def _has_diff(res):
    return any(res['sublist']['summary'].values()) or any(res['usagelist']['summary'].values())


_EO_PATTERN = re.compile(r'^([a-zA-Z])(\d+)(.*)$')


def _sort_eos(eo_list):
    """EO 版本排序（从旧到新）。

    不复用 utils.eo_utils.get_sorted_eos：它只认「字母+数字」，遇到 b6c、b8a 这类
    带后缀的 EO 会退化为不可解析并被统一排到末尾，导致基准/对比方向颠倒。
    本系统实际存在三位 EO（如 b6c），因此这里按「字母 → 数字 → 后缀」三段排序，
    保证 b6c < b8 < c1 的先后关系。
    """
    def sort_key(eo):
        text = _s(eo)
        match = _EO_PATTERN.match(text)
        if match:
            return (0, match.group(1).lower(), int(match.group(2)), match.group(3).lower())
        # 不符合规则的值排到末尾，同组内按原文排序，保证结果稳定
        return (1, text.lower(), 0, '')

    return sorted(eo_list, key=sort_key)


def _load_vehicle_names():
    """读取车种清单（带进程内缓存）。

    性能要点：改从 file_info（5.4 万行，有 idx_file_info_vehicle_type 覆盖索引）取车种，
    而不是扫 sub_list(211 万行) + usage_list(135 万行)。两张表车种集合经核对完全一致
    （均为 88 个，无差集），但耗时从 0.96s 降到 0.06s。
    """
    now = time.time()
    if _vehicle_cache['items'] and now - _vehicle_cache['at'] < VEHICLE_CACHE_TTL:
        return _vehicle_cache['items']

    names = set()
    try:
        # 优先用 file_info（快）；异常或为空时回退到明细表，保证功能不受影响
        rows = db.session.query(FileInfo.vehicle_type).filter(
            FileInfo.vehicle_type.isnot(None),
            FileInfo.vehicle_type != '').distinct().all()
        names = {_s(r[0]) for r in rows}
    except Exception:
        names = set()

    if not names:
        for model in (SubList, UsageList):
            names |= {_s(r[0]) for r in db.session.query(model.VehicleType)
                      .filter(model.deleted == False,  # noqa: E712
                              model.VehicleType.isnot(None)).distinct().all()}

    items = sorted(n for n in names if n)
    _vehicle_cache['items'] = items
    _vehicle_cache['at'] = now
    return items


# ---------------------------------------------------------------- 页面与查询接口

@eo_bp.route('', methods=['GET'])
def page():
    """EO 变更确认页面。

    车种清单在服务端直接渲染进页面，省掉首屏的一次 HTTP 往返与表扫描，
    页面打开即可选择车种。
    """
    if not session.get('user_id'):
        return redirect(url_for('main.login', next=request.url))
    if not check_permission(session['user_id'], PAGE_PERM):
        flash('您没有 EO 变更确认页面的访问权限', 'error')
        return render_template('error.html', error_code=403,
                               error_message='您没有 EO 变更确认页面的访问权限',
                               permissions={}), 403
    try:
        vehicles = _load_vehicle_names()
    except Exception:
        vehicles = []      # 读取失败时前端会回退到 /api/vehicles 拉取
    return render_template('eo_change_confirm.html',
                           page_title='EO变更确认',
                           can_export=check_permission(session['user_id'], EXPORT_PERM),
                           max_parts=MAX_PARTS,
                           vehicles=vehicles,
                           sub_fields=SUB_FIELDS, sub_key_fields=list(SUB_KEY_FIELDS),
                           use_fields=USE_FIELDS, use_key_fields=list(USE_KEY_FIELDS))


@eo_bp.route('/api/vehicles', methods=['GET'])
def api_vehicles():
    """车种列表（页面未内联时由前端回退拉取）。"""
    err = _guard()
    if err:
        return err
    try:
        return jsonify({'success': True, 'items': _load_vehicle_names()})
    except Exception as exc:
        return jsonify({'success': False, 'error': f'读取车种列表失败: {exc}'}), 500


@eo_bp.route('/api/parts', methods=['GET'])
def api_parts():
    """指定车种下「存在多个 EO」的品番清单，附带各 EO 的有效行数与冻结状态。

    include_frozen=1 时包含已冻结的历史版本，用于追溯 EO 演进；
    默认仅统计未冻结数据（与列表页口径一致）。

    性能要点：
        - 依赖覆盖索引 idx_sub_list_veh_flags_pno_eo / idx_usage_list_veh_flags_pno_eo，
          分组统计为纯索引扫描（15 万行车种约 0.04s）；
        - 结果按 (车种, 是否含冻结) 缓存，避免反复切换重复扫描。
    """
    err = _guard()
    if err:
        return err

    vehicle = _s(request.args.get('vehicle'))
    if not vehicle:
        return jsonify({'success': False, 'error': '请先选择车种'}), 400
    include_frozen = _s(request.args.get('include_frozen')) in ('1', 'true', 'True')

    cache_key = f'{vehicle}|{int(include_frozen)}'
    cached = _parts_cache.get(cache_key)
    if cached and time.time() - cached[0] < PARTS_CACHE_TTL:
        return jsonify({'success': True, 'vehicle': vehicle,
                        'include_frozen': include_frozen, 'items': cached[1]})

    merged = {}
    try:
        for model, bucket in ((SubList, 'sub'), (UsageList, 'use')):
            query = db.session.query(
                model.SubPno, model.EoKsc, model.is_frozen, func.count()).filter(
                model.VehicleType == vehicle, model.deleted == False)  # noqa: E712
            if not include_frozen:
                query = query.filter(model.is_frozen == False)  # noqa: E712
            # 按 (品番, EO, 冻结状态) 分组，便于前端标注哪些 EO 是冻结的历史版本
            for part, eo, frozen, cnt in query.group_by(
                    model.SubPno, model.EoKsc, model.is_frozen).all():
                node = merged.setdefault(_s(part), {}).setdefault(
                    _s(eo), {'sub': 0, 'use': 0, 'frozen': bool(frozen)})
                node[bucket] = int(cnt)
                node['frozen'] = bool(frozen)
    except Exception as exc:
        return jsonify({'success': False, 'error': f'读取品番失败: {exc}'}), 500

    items = []
    for part, eo_map in merged.items():
        if len(eo_map) < 2:      # 只有单个 EO 的品番没有变更可对比
            continue
        eos = _sort_eos(list(eo_map))
        items.append({
            'part': part,
            'eos': [{'eo': eo, 'sub_rows': eo_map[eo]['sub'],
                     'use_rows': eo_map[eo]['use'],
                     'frozen': eo_map[eo]['frozen']} for eo in eos],
            # 默认对比最新两版：前一版为基准、最新版为对比
            'default_base_eo': eos[-2],
            'default_compare_eo': eos[-1],
        })
    items.sort(key=lambda x: x['part'])
    _parts_cache[cache_key] = (time.time(), items)
    return jsonify({'success': True, 'vehicle': vehicle,
                    'include_frozen': include_frozen, 'items': items})


# ---------------------------------------------------------------- 对比与导出

def _parse_items(payload):
    """校验前端提交的对比项，返回 (payload, 错误信息)。"""
    vehicle = _s(payload.get('vehicle'))
    if not vehicle:
        return None, '请先选择车种'
    raw_items = payload.get('items') or []
    if not isinstance(raw_items, list) or not raw_items:
        return None, '请至少选择一个品番'
    if len(raw_items) > MAX_PARTS:
        return None, f'单次最多对比 {MAX_PARTS} 个品番'

    raw_flag = payload.get('include_frozen')
    include_frozen = raw_flag in (True, 1, '1', 'true', 'True')

    items, seen = [], set()
    for raw in raw_items:
        part, base_eo, cmp_eo = _s(raw.get('part')), _s(raw.get('base_eo')), _s(raw.get('compare_eo'))
        if not part or not base_eo or not cmp_eo:
            return None, '对比项缺少品番或 EO'
        if base_eo == cmp_eo:
            return None, f'品番 {part} 的基准 EO 与对比 EO 不能相同'
        if (part, base_eo, cmp_eo) not in seen:
            seen.add((part, base_eo, cmp_eo))
            items.append({'part': part, 'base_eo': base_eo, 'compare_eo': cmp_eo})
    return {'vehicle': vehicle, 'items': items,
            'include_frozen': include_frozen}, None


def _run_compare(vehicle, items, include_frozen=False):
    """执行批量对比，返回结果列表与总体差异计数。"""
    results = [_compare_one(vehicle, i['part'], i['base_eo'], i['compare_eo'], include_frozen)
               for i in items]
    total = {k: sum(r[s]['summary'][k] for r in results for s in ('sublist', 'usagelist'))
             for k in DIFF_KEYS}
    return results, total


@eo_bp.route('/api/compare', methods=['POST'])
def api_compare():
    """执行对比，返回差异明细（供页面渲染）。"""
    err = _guard()
    if err:
        return err

    payload, msg = _parse_items(request.get_json(silent=True) or {})
    if msg:
        return jsonify({'success': False, 'error': msg}), 400

    try:
        results, total = _run_compare(payload['vehicle'], payload['items'],
                                      payload['include_frozen'])
    except Exception as exc:
        return jsonify({'success': False, 'error': f'对比失败: {exc}'}), 500

    return jsonify({'success': True, 'vehicle': payload['vehicle'], 'total': total,
                    'include_frozen': payload['include_frozen'],
                    'part_count': len(results),
                    'changed_part_count': sum(1 for r in results if _has_diff(r)),
                    'results': results})


IDENTITY_HEADERS = ['品番', '基准EO', '对比EO']
CHANGE_HEADERS = ['变更字段', '基准值', '对比值']


def _headers(fields, with_change=False):
    """明细表表头。修改类表把「变更字段/基准值/对比值」紧跟在标识列之后置前，
    避免必须横向滚动到最后三列才能看到改了什么。"""
    lead = IDENTITY_HEADERS + (CHANGE_HEADERS if with_change else [])
    return lead + [label for _, label in fields]


def _iter_diff_rows(results, scope, fields, diff_type):
    """产出差异行；修改类按「字段变化」展开成多行，字段/基准值/对比值置前置。"""
    for res in results:
        block = res[scope]
        if diff_type in ('added', 'removed'):
            for row in block[diff_type]:
                yield [res['part'], res['base_eo'], res['compare_eo']] + \
                      [row['values'].get(f, '') for f, _ in fields]
            continue
        for row in block['modified']:
            values = [row['values'].get(f, '') for f, _ in fields]
            for change in row['changes']:
                yield [res['part'], res['base_eo'], res['compare_eo'],
                       change['label'], change['base'], change['compare']] + values


def _fill_sheet(ws, headers, rows, diff_type=None):
    """写入表头与数据：表头蓝底白字，数据按差异类型着色。"""
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFFFF')
        cell.fill = PatternFill('solid', fgColor='FF409EFF')
        cell.alignment = Alignment(horizontal='center', vertical='center')

    fill = PatternFill('solid', fgColor=DIFF_TYPES[diff_type][1]) if diff_type else None
    for values in rows:
        ws.append(values)
        if fill:
            for cell in ws[ws.max_row]:
                cell.fill = fill


def _summary_rows(results):
    """汇总表数据：每个品番的差异数量与结论。"""
    for res in results:
        sub, use = res['sublist'], res['usagelist']
        yield [res['part'], res['base_eo'], res['compare_eo'],
               sub['rows']['base'], sub['rows']['compare'],
               sub['summary']['added'], sub['summary']['removed'], sub['summary']['modified'],
               use['rows']['base'], use['rows']['compare'],
               use['summary']['added'], use['summary']['removed'], use['summary']['modified'],
               '有差异' if _has_diff(res) else '无差异']


@eo_bp.route('/api/export', methods=['POST'])
def api_export():
    """导出对比结果：1 张汇总表 + 6 张差异明细表。"""
    err = _guard() or _guard(EXPORT_PERM)
    if err:
        return err

    payload, msg = _parse_items(request.get_json(silent=True) or {})
    if msg:
        return jsonify({'success': False, 'error': msg}), 400

    try:
        results, total = _run_compare(payload['vehicle'], payload['items'],
                                      payload['include_frozen'])
    except Exception as exc:
        return jsonify({'success': False, 'error': f'对比失败: {exc}'}), 500

    wb = Workbook()
    summary_ws = wb.active
    summary_ws.title = '汇总'
    _fill_sheet(summary_ws,
                ['品番', '基准EO', '对比EO',
                 'SubList基准行数', 'SubList对比行数',
                 'SubList新增', 'SubList删除', 'SubList修改',
                 'UsageList基准行数', 'UsageList对比行数',
                 'UsageList新增', 'UsageList删除', 'UsageList修改', '结论'],
                _summary_rows(results))

    for diff_type, (label, _color) in DIFF_TYPES.items():
        with_change = diff_type == 'modified'
        _fill_sheet(wb.create_sheet(f'SubList-{label}'),
                    _headers(SUB_FIELDS, with_change),
                    _iter_diff_rows(results, 'sublist', SUB_FIELDS, diff_type), diff_type)
        _fill_sheet(wb.create_sheet(f'UsageList-{label}'),
                    _headers(USE_FIELDS, with_change),
                    _iter_diff_rows(results, 'usagelist', USE_FIELDS, diff_type), diff_type)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    scope_desc = '含冻结历史版本' if payload['include_frozen'] else '仅活跃数据'
    log_action(OperationType.EXPORT_VEHICLE_TYPE,
               f"导出EO变更确认: {payload['vehicle']}（品番 {len(results)} 个，{scope_desc}）",
               TargetType.VEHICLE_TYPE, target_name=payload['vehicle'],
               detail=f"新增{total['added']} 删除{total['removed']} 修改{total['modified']}")

    tag = '_含冻结' if payload['include_frozen'] else ''
    filename = f"EO变更确认_{payload['vehicle']}{tag}_{time.strftime('%Y%m%d_%H%M%S')}.xlsx"
    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True, download_name=filename, max_age=0)
