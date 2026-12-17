# -*- coding: utf-8 -*-
"""HISSMES v5 业务接口客户端（供 bom3 应用调用）。

封装两个查询接口：
    - GetMesSiteAll            工厂清单（用于页面工厂下拉）
    - BizMat.SelectMTInventory 资材在库查询

设计要点：
1. 配置优先从 current_app.config 读取，其次回退环境变量，便于部署；
2. 认证票据优先用显式配置（HISSMES_AUTH_TOKEN），其次自动从 HAR 抓包文件提取最新一条；
3. 票据的价值在于让服务端日志记录真实操作账号（UserId=QDDY02），便于审计追溯；
   因此票据失效时先强制刷新 HAR 票据重试，**绝不降级为无票据请求**（无票据会导致
   服务端 UserId 为空，丢失审计信息）；刷新无效时在结果中标记 ticket_status=expired，
   由前端醒目提示用户重新抓包更新 HAR；
4. 每次查询返回 ticket_status：carried（已携带且识别账号）/ carried_anon（带了票据但
   服务端未识别，疑似过期）/ expired（票据已过期）/ missing（未获取到票据）；
5. Excel 导出使用 openpyxl（已在 requirements 中）。
"""
import datetime
import json
import os
import re
import time
from io import BytesIO
from urllib.parse import urlparse

try:
    import requests
except ImportError:  # pragma: no cover - 运行环境必装 requests
    requests = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_HAR = os.path.join(ROOT, "scripts", "hissmes_debug", "chat.deepseek.com_2026_12_05_11_33_38.har")
TARGET_HOST = "hissmesv5-qd.kyungshin.co.kr"

# 字段 → 中文表头，用于页面显示与 Excel 导出；未知字段回退为字段名本身
COLUMN_LABELS = {
    "MesSiteName": "生产工厂",
    "CompKind": "品目种类",
    "KSCPNo": "资材品番",
    "LotNo": "LOT",
    "WarehouseCode": "仓库",
    "LocationCode": "库位",
    "VendorCode": "供应商编码",
    "VendorName": "供应商名称",
    "VendorPNo": "供应商品番",
    "Qty": "数量",
    "StandardUnit": "单位",
    "BoxBarCode": "箱条码",
    "Worker": "作业者",
    "IsDeleted": "已删除",
    "IDX": "序号",
    "MesSiteCode": "工厂编码",
    "INSERT_DATE": "入库日期",
    "INSERT_ID": "入库者ID",
    "UPDATE_DATE": "更新日期",
    "UPDATE_ID": "更新者ID",
    "LocationName": "库位名称",
    "InspectionType": "检验类型",
    # ---- 完成品在库（BizWms.SelectProductInventory）独有字段 ----
    "ProcessKindCode": "工法",
    "CarMakerFactoryCode": "整车工厂编码",
    "CarName": "车型",
    "ItemName": "品名",
    "SubPno": "子品番",
    "EoKic": "EoKic",
    "Suffix": "后缀",
    "LotCharacteristic": "批次特性",
    "PalletNo": "托盘号",
    "DeliveryPlace": "交货地",
    "MesSiteNameForPrint": "打印工厂名",
    "CustomerCode": "客户编码",
    "SerialNo": "序列号",
    "SerialNoOriginal": "原始序列号",
    "DeliveryFactory": "交货工厂",
    "InspectionLevel": "检验等级",
    # ---- 切压投入指示（BizWms.SelectSupplierProcessManagement）独有字段 ----
    "OrderDate": "订单日期",
    "ProcessCode": "工法代码",
    "OutPort": "出库端口",
    "InPort": "入库端口",
    "OutPortDate": "出库日期",
    "InPortDate": "入库日期",
    "ReworkSubPno": "返工子品番",
    "AddCircuitQty": "追加回路数",
    "DelCircuitQty": "删除回路数",
    "ReworkDate": "返工日期",
    "ReworkLotNo": "返工批次",
    "ReworkQty": "返工数量",
    "OrderType": "订单类型",
    "Remark": "备注",
    "Remark2": "备注2",
    # ---- 计划外产品出入库（BizWms.SelectProductInOutUnplaned）独有字段 ----
    "InOutDate": "出入库日期",
    "InOutTypeCode": "出入库类型代码",
    "InOutTypeName": "出入库类型",
    "InOutTypeClassCode": "出入库类型区分",
    "SupplierCode": "供给业体代码",
    "SupplierName": "供给业体",
    "CarMakerFactoryName": "顾客工厂",
    "IsNew": "是否新增",
}

# 进程内票据缓存（避免每次请求都解析 HAR）
_ticket_cache = {"value": None, "ts": 0.0}
_TICKET_TTL = 30 * 60  # 30 分钟

# 数据库持久化配置键：用户可在「票据管理」入口更换，更换后立即生效、重启不丢失
TOKEN_SETTING_KEY = "hissmes_auth_token"


def _cfg(key, default=None):
    """优先读 Flask 应用配置，其次环境变量。"""
    try:
        from flask import current_app
        if current_app:
            val = current_app.config.get(key)
            if val not in (None, ""):
                return val
    except Exception:
        pass
    env = os.environ.get(key)
    return env if env not in (None, "") else default


def base_url():
    return (_cfg("HISSMES_BASE_URL") or "http://" + TARGET_HOST).rstrip("/")


def _har_path():
    return _cfg("HISSMES_HAR_PATH") or DEFAULT_HAR


def timeout():
    try:
        return float(_cfg("HISSMES_TIMEOUT", 30))
    except Exception:
        return 30


# --------------------------------------------------------------------------
# 票据
# --------------------------------------------------------------------------
def _extract_latest_ticket(har_path):
    """从 HAR 中提取时间最新的 FoxRest-Authenticate 票据。"""
    if not har_path or not os.path.exists(har_path):
        return ""
    try:
        with open(har_path, "r", encoding="utf-8") as f:
            entries = json.load(f).get("log", {}).get("entries", [])
    except Exception:
        return ""
    latest = ""
    latest_time = ""
    for e in entries:
        if TARGET_HOST not in e["request"]["url"]:
            continue
        ticket = ""
        for h in e["request"].get("headers", []):
            if h["name"].lower() == "foxrest-authenticate":
                ticket = h["value"]
                break
        if not ticket:
            continue
        ts = e.get("startedDateTime", "")
        if ts >= latest_time:
            latest_time = ts
            latest = ticket
    return latest


def _db_token():
    """从数据库读取持久化配置的票据；无应用上下文时返回空串（回退 HAR）。"""
    try:
        from models.system_setting import get_setting
        return get_setting(TOKEN_SETTING_KEY) or ""
    except Exception:
        return ""


def get_ticket(force_refresh=False):
    """获取认证票据，优先级：显式环境变量 > 数据库持久化配置 > HAR 抓包提取。

    环境变量与数据库配置实时读取（更换后立即生效，无需重启服务）；
    HAR 提取结果缓存 30 分钟，避免每次请求都解析大体积抓包文件。
    """
    # 1. 显式环境变量（部署方设定，最高优先级）
    explicit = _cfg("HISSMES_AUTH_TOKEN")
    if explicit:
        return explicit
    # 2. 数据库持久化配置（用户在「票据管理」入口维护，实时生效、重启不丢失）
    db_ticket = _db_token()
    if db_ticket:
        return db_ticket
    # 3. HAR 抓包兜底（缓存 30 分钟）
    now = time.time()
    if not force_refresh and _ticket_cache["value"] and (now - _ticket_cache["ts"]) < _TICKET_TTL:
        return _ticket_cache["value"]
    ticket = _extract_latest_ticket(_har_path())
    if ticket:
        _ticket_cache["value"] = ticket
        _ticket_cache["ts"] = now
    return ticket


def invalidate_ticket():
    """票据失效时清空缓存，下次请求重新从 HAR 提取最新票据。"""
    _ticket_cache["value"] = ""
    _ticket_cache["ts"] = 0.0


def ticket_status_of(result):
    """根据调用结果判定票据状态，供前端展示。

    返回:
        carried      已携带票据且服务端识别到账号（审计可追溯）
        carried_anon 带了票据但服务端未识别账号（疑似过期，但数据仍可查）
        expired      票据已过期（刷新后仍无效）
        missing      未获取到任何票据
    """
    if result.get("_ticket_expired"):
        return "expired"
    had_ticket = bool(get_ticket())
    uid = response_user_id(result)
    if uid:
        return "carried"
    if had_ticket:
        return "carried_anon"
    return "missing"


def get_ticket_status():
    """票据健康检查：返回当前票据来源（env/db/har）与是否可用。

    不发起网络请求，仅检查本地票据可用性，供页面加载时提示。
    """
    explicit = _cfg("HISSMES_AUTH_TOKEN")
    if explicit:
        return {"source": "env", "present": True}
    db_ticket = _db_token()
    if db_ticket:
        return {"source": "db", "present": True}
    ticket = get_ticket()
    if ticket:
        age = time.time() - _ticket_cache["ts"]
        return {"source": "har", "present": True,
                "har_path": _har_path(), "age_sec": round(age),
                "ttl_sec": _TICKET_TTL}
    return {"source": "har", "present": False, "har_path": _har_path()}


def _mask_token(token):
    """票据脱敏展示：保留前 12 位与后 6 位，中间用 *** 替代。"""
    if not token:
        return ""
    if len(token) <= 20:
        return token
    return token[:12] + "***" + token[-6:]


def get_token_config():
    """返回当前票据配置详情，供前端「票据管理」弹窗展示。

    字段：source(env/db/har) / configured / preview(脱敏) / updated_at / har_exists / har_path
    """
    source = "har"
    token = ""
    updated_at = None

    explicit = _cfg("HISSMES_AUTH_TOKEN")
    if explicit:
        source, token = "env", explicit
    else:
        try:
            from models.system_setting import SystemSetting
            item = SystemSetting.query.filter_by(key=TOKEN_SETTING_KEY).first()
            if item and item.value:
                source, token = "db", item.value
                if item.updated_at:
                    updated_at = item.updated_at.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass

    # env/db 都没配置时，兜底取 HAR 票据（仅用于展示是否有可用票据）
    if not token:
        token = get_ticket()

    har = _har_path()
    return {
        "source": source,
        "configured": bool(token),
        "preview": _mask_token(token),
        "updated_at": updated_at,
        "har_exists": bool(har) and os.path.exists(har),
        "har_path": har,
    }


def save_token(token):
    """把票据写入数据库（持久化），并清空 HAR 缓存使新票据立即生效。"""
    token = (token or "").strip()
    from models.system_setting import set_setting
    from db import db
    set_setting(TOKEN_SETTING_KEY, token,
                "HISSMES FoxRest-Authenticate 认证票据（可在资材在库-票据管理更换）")
    db.session.commit()
    invalidate_ticket()
    return token


def clear_token():
    """清除数据库票据配置，回退到 HAR 抓包兜底（环境变量优先级仍最高）。"""
    from models.system_setting import SystemSetting
    from db import db
    item = SystemSetting.query.filter_by(key=TOKEN_SETTING_KEY).first()
    if item:
        db.session.delete(item)
        db.session.commit()
    invalidate_ticket()


# --------------------------------------------------------------------------
# 底层调用
# --------------------------------------------------------------------------
def _decode_json(text):
    if text is None:
        return {}
    try:
        return json.loads(text.lstrip("\ufeff"))
    except Exception:
        return {"success": False, "raw": text[:1000]}


def execute(service, class_id, method_id, values, types=None, client_info=None):
    """调用 /Services/{service}/bizservice/execute，返回解析后的结果 dict。

    返回字段含 success / result / serviceLog 等；失败时包含 error / raw。
    """
    if requests is None:
        return {"success": False, "error": "缺少 requests 依赖"}

    params = {}
    for i, v in enumerate(values):
        t = types[i] if types and i < len(types) else _infer_type(v)
        params[str(i)] = {"type": t, "value": v}

    body = {
        "classId": class_id,
        "methodId": method_id,
        "diagnostics": "ServiceLog, LogId",
        "clientInfo": client_info or {"machineName": "BOM3", "ip": "", "mac": ""},
        "parameters": params,
    }
    url = "{}/Services/{}/bizservice/execute".format(base_url(), service)
    headers = {"Content-Type": "application/json; charset=utf-8", "Accept-Encoding": "identity"}

    def _do_call(ticket):
        h = dict(headers)
        if ticket:
            h["FoxRest-Authenticate"] = ticket
        try:
            r = requests.post(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                              headers=h, timeout=timeout())
            return r.status_code, _decode_json(r.text)
        except Exception as e:
            return -1, {"success": False, "error": "{}: {}".format(type(e).__name__, e)}

    # 始终携带票据调用：票据来源为显式配置或 HAR 抓包（缓存 30 分钟）
    ticket = get_ticket()
    status, result = _do_call(ticket)
    uid = response_user_id(result)

    # 判定票据是否失效：
    #   A. HTTP 401/403 或返回体含鉴权错误关键词
    #   B. 带了票据但服务端未识别账号（UserId 为空）—— 票据大概率已过期
    auth_failed = (status in (401, 403)) or (
        not result.get("success") and _looks_like_auth_error(result))
    carried_but_anon = bool(ticket) and result.get("success") and not uid

    if auth_failed or carried_but_anon:
        # 强制刷新：重新解析 HAR 取最新票据（用户可能已更新抓包文件），再带票据重试一次
        invalidate_ticket()
        new_ticket = get_ticket(force_refresh=True)
        if new_ticket and new_ticket != ticket:
            status2, result2 = _do_call(new_ticket)
            uid2 = response_user_id(result2)
            # 刷新后成功且识别到账号 → 采用新结果
            if result2.get("success") and uid2:
                return result2
            # 刷新后能查到数据但仍未识别账号 → 视为票据过期，不降级无票据
            if result2.get("success"):
                result2["_ticket_expired"] = True
                return result2
        # 无新票据可用或刷新后仍鉴权失败 → 标记过期，绝不降级为无票据请求
        result["_ticket_expired"] = True
    return result


def _infer_type(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    return "string"


def _looks_like_auth_error(result):
    text = json.dumps(result, ensure_ascii=False).lower()
    return any(k in text for k in ("auth", "unauthor", "forbidden", "권한", "인증", "login"))


def response_user_id(result):
    for line in (result.get("serviceLog") or []):
        m = re.search(r"UserId=(\S*)", line)
        if m:
            return m.group(1)
    return ""


def extract_table(result):
    value = (result.get("result") or {}).get("value")
    if isinstance(value, dict) and "Table" in value:
        table = value["Table"] or {}
        cols = [c.get("name", "") for c in (table.get("columns") or [])]
        rows = [[row.get(c) for c in cols] for row in (table.get("rows") or [])]
        return cols, rows
    return [], []


# --------------------------------------------------------------------------
# 业务封装
# --------------------------------------------------------------------------
def get_factories():
    """返回工厂列表 [{code, name}]，来自 GetMesSiteAll。"""
    result = execute("HIMAT", "BizMatControl", "GetMesSiteAll", [""], types=["string"])
    cols, rows = extract_table(result)
    if not cols:
        return [], result
    code_i = cols.index("MesSiteCode") if "MesSiteCode" in cols else -1
    name_i = cols.index("MesSiteName") if "MesSiteName" in cols else -1
    factories = []
    for r in rows:
        factories.append({
            "code": str(r[code_i]) if code_i >= 0 else "",
            "name": str(r[name_i]) if name_i >= 0 else "",
        })
    return factories, result


def query_inventory(site="", compkind="", pno="", lot="", warehouse="", location=""):
    """资材在库查询，参数对应 SelectMTInventory 的 parameters[0..6]，[7] 固定 true。

    返回 dict: ok / columns / rows / row_count / user_id / log_id / server_info / elapsed / error
    """
    types = ["int", "string", "string", "string", "string", "string", "string", "bool"]
    values = [site, "", compkind, pno, lot, warehouse, location, True]
    started = time.time()
    result = execute("HIMAT", "BizMat", "SelectMTInventory", values, types=types)
    elapsed = round((time.time() - started) * 1000)

    cols, rows = extract_table(result)
    ts = ticket_status_of(result)
    # 票据过期时给出明确的错误提示（数据仍可能返回，但审计账号缺失）
    error = None
    if not result.get("success"):
        error = result.get("Message") or result.get("error") or result.get("raw") or "查询失败"
    elif ts in ("expired", "missing", "carried_anon"):
        error = "票据已过期或缺失，服务端未识别操作账号（数据仅供参考，请重新抓包更新 HAR 或配置 HISSMES_AUTH_TOKEN）"
    return {
        "ok": bool(result.get("success")),
        "columns": cols,
        "rows": rows,
        "row_count": len(rows),
        "user_id": response_user_id(result),
        "log_id": result.get("logId", ""),
        "server_info": result.get("serverInfo", {}),
        "elapsed": elapsed,
        "ticket_status": ts,
        "error": error,
    }


def get_search_suggestions():
    """从本地 HAR 离线解析去重的「品目种类 / 仓库」候选，供前端 datalist 联想。

    不发起网络请求；HAR 缺失时返回空列表（前端仍可手工输入）。
    """
    har = _har_path()
    if not har or not os.path.exists(har):
        return {"compkinds": [], "warehouses": []}
    compkinds, warehouses = set(), set()
    try:
        with open(har, "r", encoding="utf-8") as f:
            entries = json.load(f).get("log", {}).get("entries", [])
    except Exception:
        return {"compkinds": [], "warehouses": []}
    for e in entries:
        if TARGET_HOST not in e["request"]["url"]:
            continue
        text = (e.get("response") or {}).get("content", {}).get("text") or ""
        data = _decode_json(text)
        cols, rows = extract_table(data)
        if not cols:
            continue
        for field, bag in (("CompKind", compkinds), ("WarehouseCode", warehouses)):
            if field in cols:
                idx = cols.index(field)
                for r in rows:
                    v = r[idx]
                    if v not in (None, ""):
                        bag.add(str(v))
    return {
        "compkinds": sorted(compkinds),
        "warehouses": sorted(warehouses),
    }


def label_of(field):
    return COLUMN_LABELS.get(field, field)


def build_inventory_excel(columns, rows, sheet_name="资材在库", labels=None):
    """把查询结果写成 xlsx，返回 BytesIO（调用方负责 seek(0)）。

    labels: 可选的按页标签覆盖字典，优先于共享 COLUMN_LABELS，
            用于同名字段在不同业务页语义不同的场景（如 INSERT_DATE）。
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    def _label(field):
        return (labels or {}).get(field, label_of(field))

    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name[:31] or "Sheet1"

    headers = [_label(c) for c in columns]
    ws.append(headers)
    fill = PatternFill("solid", fgColor="4A6FA5")
    font_white = Font(color="FFFFFF", bold=True)
    center = Alignment(horizontal="center", vertical="center")
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = fill
        cell.font = font_white
        cell.alignment = center

    for row in rows:
        ws.append(["" if v is None else v for v in row])

    # 冻结表头 + 自适应列宽（上限 40 字符）
    ws.freeze_panes = "A2"
    for col_idx, col_name in enumerate(columns, start=1):
        max_len = len(_label(col_name))
        for row in rows[:200]:
            v = row[col_idx - 1] if col_idx - 1 < len(row) else None
            max_len = max(max_len, len("" if v is None else str(v)))
        ws.column_dimensions[ws.cell(row=1, column=col_idx).column_letter].width = min(max(max_len + 2, 10), 40)

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


# --------------------------------------------------------------------------
# 完成品在库（HIWMS / BizWms.SelectProductInventory）
# --------------------------------------------------------------------------
# 主查询 12 个参数的固定类型（与 HISSMES 接口契约一致）
_PRODUCT_INVENTORY_TYPES = [
    "int", "string", "string", "string", "int", "int",
    "string", "string", "string", "string", "string", "string",
]


def query_product_inventory(site="", process_kind="", warehouse="[ALL]",
                            location="[ALL]", sub_pno="", box_barcode=""):
    """完成品在库查询，对应 SelectProductInventory 的 parameters[0..11]。

    已确认参数含义：
        [0] site 工厂；[1] process_kind 工法（空=全部）；
        [2] warehouse 仓库（[ALL]=全部）；[3] location 库位（[ALL]=全部）；
        [6] sub_pno 子品番（精确）；[9] box_barcode 箱条码（前缀模糊）；
        [4][5][7][8][10][11] 为预留/次要筛选，默认空或 0。
    返回 dict 结构同 query_inventory。
    """
    warehouse = warehouse or "[ALL]"
    location = location or "[ALL]"
    values = [site, process_kind, warehouse, location, 0, 0,
              sub_pno, "", "", box_barcode, "", ""]
    # 工厂为空时接口期望 int 类型，传空串可能报错；统一用 0 表示未指定
    if site == "":
        values[0] = 0
    else:
        try:
            values[0] = int(site)
        except (TypeError, ValueError):
            values[0] = site

    started = time.time()
    result = execute("HIWMS", "BizWms", "SelectProductInventory", values,
                     types=_PRODUCT_INVENTORY_TYPES)
    elapsed = round((time.time() - started) * 1000)

    cols, rows = extract_table(result)
    ts = ticket_status_of(result)
    error = None
    if not result.get("success"):
        error = result.get("Message") or result.get("error") or result.get("raw") or "查询失败"
    elif ts in ("expired", "missing", "carried_anon"):
        error = "票据已过期或缺失，服务端未识别操作账号（数据仅供参考，请更新票据）"
    return {
        "ok": bool(result.get("success")),
        "columns": cols,
        "rows": rows,
        "row_count": len(rows),
        "user_id": response_user_id(result),
        "log_id": result.get("logId", ""),
        "server_info": result.get("serverInfo", {}),
        "elapsed": elapsed,
        "ticket_status": ts,
        "error": error,
    }


def _simple_pairs(result, name_field, code_field):
    """从辅助接口结果中提取 [{name, code}] 列表。"""
    cols, rows = extract_table(result)
    if not cols:
        return []
    name_i = cols.index(name_field) if name_field in cols else -1
    code_i = cols.index(code_field) if code_field in cols else -1
    out = []
    for r in rows:
        out.append({
            "name": str(r[name_i]) if name_i >= 0 else "",
            "code": str(r[code_i]) if code_i >= 0 else "",
        })
    return out


def get_product_filter_options(site="82"):
    """拉取完成品在库页面的筛选下拉候选（仓库/库位/车型/批次特性）。

    调用 4 个 HIWMS 辅助接口；任一失败不影响其它，返回各自的列表。
    """
    site = site or "82"
    try:
        site_i = int(site)
    except (TypeError, ValueError):
        site_i = 82

    warehouses = _simple_pairs(
        execute("HIWMS", "BizWmsControl", "GetWarehouse", [site_i, "Product"],
                types=["int", "string"]),
        "WarehouseName", "WarehouseCode")
    locations = _simple_pairs(
        execute("HIWMS", "BizWmsControl", "GetWarehouseLocation", [site_i, "Product", "[ALL]"],
                types=["int", "string", "string"]),
        "LocationName", "LocationCode")
    cars = _simple_pairs(
        execute("HIWMS", "BizWmsControl", "GetCarCodeInProductInventory", [site_i],
                types=["int"]),
        "CarName", "CarCode")
    lot_chars = _simple_pairs(
        execute("HIWMS", "BizWmsControl", "GetLotCharacteristicForProduct", [site_i],
                types=["int"]),
        "LotCharacteristicName", "LotCharacteristic")
    return {
        "warehouses": warehouses,
        "locations": locations,
        "cars": cars,
        "lot_characteristics": lot_chars,
    }


# --------------------------------------------------------------------------
# 切压投入指示（HIWMS / BizWms.SelectSupplierProcessManagement）
# --------------------------------------------------------------------------
# 主查询 8 个参数的固定类型（与 HISSMES 接口契约一致）
_SUPPLIER_PROCESS_TYPES = [
    "int", "string", "string", "string", "string", "string", "int", "string",
]

# 按页标签覆盖：与 templates/hissmes_supplier.html 的 LABELS 保持一致（跨层统一）
SUPPLIER_PROCESS_LABELS = {
    "MesSiteName": "生产工厂",
    "OrderDate": "订单日期",
    "ProcessCode": "工法代码",
    "CarName": "车型",
    "ItemName": "品名",
    "SubPno": "子品番",
    "LotNo": "LOT",
    "Qty": "数量",
    "OutPort": "出库端口",
    "InPort": "入库端口",
    "OutPortDate": "出库日期",
    "InPortDate": "入库日期",
    "ReworkSubPno": "返工子品番",
    "AddCircuitQty": "追加回路数",
    "DelCircuitQty": "删除回路数",
    "ReworkDate": "返工日期",
    "ReworkLotNo": "返工批次",
    "ReworkQty": "返工数量",
    "OrderType": "订单类型",
    "Remark": "备注",
    "Remark2": "备注2",
    "IDX": "序号",
    "MesSiteCode": "工厂编码",
    "INSERT_DATE": "创建时间",
    "INSERT_ID": "创建者",
    "UPDATE_DATE": "更新时间",
    "UPDATE_ID": "更新者",
}


def query_supplier_process(site="", date_from="", date_to="",
                           process_kind="", sub_pno=""):
    """切压投入指示查询，对应 SelectSupplierProcessManagement 的 parameters[0..7]。

    已确认参数含义：
        [0] site 工厂（0=全部）；[1] date_from 订单开始日期；[2] date_to 订单结束日期；
        [3] process_kind 工法代码（空=全部）；[4] sub_pno 子品番（精确）；
        [5][6][7] 为预留/次要筛选，默认空或 0。
    日期为空时默认当天，开箱即见数据。
    """
    # 日期默认当天（与抓包行为一致：当天有 342 行）
    today = datetime.date.today().isoformat()
    date_from = date_from or today
    date_to = date_to or today

    values = [site, date_from, date_to, process_kind, sub_pno, "", 0, ""]
    # 工厂为空时接口期望 int，传 0 表示全部
    if site == "":
        values[0] = 0
    else:
        try:
            values[0] = int(site)
        except (TypeError, ValueError):
            values[0] = site

    started = time.time()
    result = execute("HIWMS", "BizWms", "SelectSupplierProcessManagement", values,
                     types=_SUPPLIER_PROCESS_TYPES)
    elapsed = round((time.time() - started) * 1000)

    cols, rows = extract_table(result)
    ts = ticket_status_of(result)
    error = None
    if not result.get("success"):
        error = result.get("Message") or result.get("error") or result.get("raw") or "查询失败"
    elif ts in ("expired", "missing", "carried_anon"):
        error = "票据已过期或缺失，服务端未识别操作账号（数据仅供参考，请更新票据）"
    return {
        "ok": bool(result.get("success")),
        "columns": cols,
        "rows": rows,
        "row_count": len(rows),
        "user_id": response_user_id(result),
        "log_id": result.get("logId", ""),
        "server_info": result.get("serverInfo", {}),
        "elapsed": elapsed,
        "ticket_status": ts,
        "error": error,
    }


def get_supplier_process_options():
    """拉取切压投入指示页面的工法下拉候选（ProcessCode → ProcessName）。"""
    process_kinds = _simple_pairs(
        execute("HIWMS", "BizWmsControl", "GetProcessKindSupplierProcessManagement", [],
                types=[]),
        "ProcessName", "ProcessCode")
    return {"process_kinds": process_kinds}


# --------------------------------------------------------------------------
# 计划外产品出入库（HIWMS / BizWms.SelectProductInOutUnplaned）
# --------------------------------------------------------------------------
# 主查询 13 个参数的固定类型（[8][9] 为空时按抓包约定传 null）
_UNPLANNED_TYPES = [
    "int", "string", "string", "int", "string", "string", "string", "string",
    None, None, "string", "string", "string",
]

# 按页标签覆盖：与 templates/hissmes_unplanned.html 的 LABELS 保持一致（跨层统一）
UNPLANNED_LABELS = {
    "IDX": "序号",
    "MesSiteCode": "工厂编码",
    "MesSiteName": "生产工厂名",
    "InOutDate": "退出日期",
    "InOutTypeCode": "入出库类型 CODE",
    "InOutTypeName": "入出库类型",
    "InOutTypeClassCode": "入出库类型区分",
    "SupplierCode": "供给业体代码",
    "SupplierName": "入库业体",
    "CarMakerFactoryCode": "顾客工厂代码",
    "CarMakerFactoryName": "顾客工厂",
    "CarName": "车身",
    "ItemName": "ITEM名",
    "SubPno": "品番",
    "EoKic": "京信EO",
    "LotNo": "LOT NO",
    "Qty": "数量",
    "Suffix": "后缀",
    "Remark": "备注",
    "BoxBarCode": "盒子条形码",
    "WarehouseCode": "仓库",
    "LocationCode": "装载位置",
    "Worker": "作业者",
    "ProcessKindCode": "工法",
    "INSERT_DATE": "创建时间",
    "INSERT_ID": "创建者",
    "UPDATE_DATE": "更新时间",
    "UPDATE_ID": "更新者",
    "IsNew": "是否新增",
}


def query_product_inout_unplanned(site="", date_from="", date_to="",
                                  supplier_code="", car_maker_factory="",
                                  sub_pno="", lot_no="", box_barcode="",
                                  inout_class="", inout_type="",
                                  warehouse="[ALL]", location="[ALL]", suffix=""):
    """计划外产品出入库查询，对应 SelectProductInOutUnplaned 的 parameters[0..12]。

    已确认参数含义：
        [0] site 工厂（0=全部）；[1] date_from 开始日期；[2] date_to 结束日期；
        [3] supplier_code 供给业体代码（int，0=全部）；[4] car_maker_factory 顾客工厂代码；
        [5] sub_pno 品番；[6] lot_no LOT NO；[7] box_barcode 盒子条形码；
        [8] inout_class 入出库类型区分（In/Out）；[9] inout_type 入出库类型 CODE；
        [10] warehouse 仓库（[ALL]=全部）；[11] location 装载位置（[ALL]=全部）；
        [12] suffix 后缀。
    日期为空时默认当天，开箱即见数据。
    """
    today = datetime.date.today().isoformat()
    date_from = date_from or today
    date_to = date_to or today
    warehouse = warehouse or "[ALL]"
    location = location or "[ALL]"

    # 工厂/供给业体代码期望 int，空传 0 表示全部
    def _to_int(v):
        if v in ("", None, "[ALL]"):
            return 0
        try:
            return int(v)
        except (TypeError, ValueError):
            return 0

    # [8][9] 抓包约定为空时 type/value 均为 null
    values = [
        _to_int(site), date_from, date_to, _to_int(supplier_code),
        car_maker_factory, sub_pno, lot_no, box_barcode,
        inout_class or None, inout_type or None,
        warehouse, location, suffix,
    ]
    types = list(_UNPLANNED_TYPES)

    started = time.time()
    result = execute("HIWMS", "BizWms", "SelectProductInOutUnplaned", values,
                     types=types)
    elapsed = round((time.time() - started) * 1000)

    cols, rows = extract_table(result)
    ts = ticket_status_of(result)
    error = None
    if not result.get("success"):
        error = result.get("Message") or result.get("error") or result.get("raw") or "查询失败"
    elif ts in ("expired", "missing", "carried_anon"):
        error = "票据已过期或缺失，服务端未识别操作账号（数据仅供参考，请更新票据）"
    return {
        "ok": bool(result.get("success")),
        "columns": cols,
        "rows": rows,
        "row_count": len(rows),
        "user_id": response_user_id(result),
        "log_id": result.get("logId", ""),
        "server_info": result.get("serverInfo", {}),
        "elapsed": elapsed,
        "ticket_status": ts,
        "error": error,
    }


def get_unplanned_filter_options(site="109"):
    """拉取计划外产品出入库页面的筛选下拉候选。"""
    site = site or "109"
    try:
        site_i = int(site)
    except (TypeError, ValueError):
        site_i = 109

    factories, _ = get_factories()
    warehouses = _simple_pairs(
        execute("HIWMS", "BizWmsControl", "GetWarehouse", [site_i, "Product"],
                types=["int", "string"]),
        "WarehouseName", "WarehouseCode")
    locations = _simple_pairs(
        execute("HIWMS", "BizWmsControl", "GetWarehouseLocation", [site_i, "Product", "[ALL]"],
                types=["int", "string", "string"]),
        "LocationName", "LocationCode")
    car_makers = _simple_pairs(
        execute("HIWMS", "BizWmsControl", "GetCarMakerFactoryPerOneSite",
                [site_i, 0, ""], types=["int", "int", "string"]),
        "CarMakerFactoryName", "CarMakerFactoryCode")
    inout_types = _simple_pairs(
        execute("HIWMS", "BizWmsControl", "GetInOutTypePerSite",
                [site_i, "Product", ""], types=["int", "string", "string"]),
        "InOutTypeName", "InOutTypeCode")
    # 入出库类型区分（In / Out）
    cls_result = execute("HIWMS", "BizWmsControl", "GetInOutTypeClass", [""], types=["string"])
    cls_cols, cls_rows = extract_table(cls_result)
    inout_classes = []
    if cls_cols and "InOutTypeClassCode" in cls_cols:
        ci = cls_cols.index("InOutTypeClassCode")
        inout_classes = [{"name": str(r[ci]), "code": str(r[ci])}
                         for r in cls_rows if r[ci] not in (None, "")]
    return {
        "factories": factories,
        "suppliers": factories,  # 供给业体来自同一站点主数据，Code 为整型站点码
        "warehouses": warehouses,
        "locations": locations,
        "car_makers": car_makers,
        "inout_classes": inout_classes,
        "inout_types": inout_types,
    }


# --------------------------------------------------------------------------
# 标签打印机驱动配置（HIMAT / BizMatControl.GetBarCodePrinter）
# --------------------------------------------------------------------------
# 7 个参数：[0] 工厂；[3] 区分（Material / Production）；
# [4] 标签类型（PackLabel / ProductInventory / ProductPalletizing）；
# [1][2][5][6] 按抓包约定传 null（type/value 均为 null）。
_BARCODE_PRINTER_TYPES = ["int", None, None, "string", "string", None, None]


def get_barcode_printers(site="109", category="Material", label_type="PackLabel"):
    """获取 HISSMES 标签打印机驱动配置（打印机型号 / 标签尺寸 / 指令模板）。

    返回 printers: [{vendor, model, label_detail_type, label_size,
                     command_string, placeholders, image_path, image_name}]
    """
    try:
        site_i = int(site)
    except (TypeError, ValueError):
        site_i = 109

    result = execute(
        "HIMAT", "BizMatControl", "GetBarCodePrinter",
        [site_i, None, None, category, label_type, None, None],
        types=list(_BARCODE_PRINTER_TYPES),
    )
    cols, rows = extract_table(result)
    printers = []
    if cols:
        for r in rows:
            d = dict(zip(cols, r))
            cmd = d.get("CommandString") or ""
            placeholders = sorted(set(re.findall(r"\{([A-Za-z0-9_]+)\}", cmd)))
            printers.append({
                "vendor": d.get("PrinterVendor") or "",
                "model": d.get("PrinterModel") or "",
                "label_detail_type": d.get("LabelDetailType") or "",
                "label_size": d.get("LabelSize") or "",
                "command_string": cmd,
                "placeholders": placeholders,
                "image_path": d.get("ImagePath") or "",
                "image_name": d.get("ImageName") or "",
            })
    error = None
    if not result.get("success"):
        error = result.get("Message") or result.get("error") or "获取打印机配置失败"
    return {"ok": bool(result.get("success")), "printers": printers, "error": error}


# --------------------------------------------------------------------------
# 资材出入库（HIMAT / BizMat.SelectMTOuthouse）
# --------------------------------------------------------------------------
# 11 个参数：[0] 工厂；[1] 开始日期；[2] 结束日期；[3] 对象号机；
# [4] 入出库类型 CODE；[5] 品番(KSCPNo)；[6] LOT NO；[7] 供给业体(业体代码)；
# [8] 目标事业场代码(int)；[9] Like(模糊匹配 bool)；[10] 仓库。
_MT_OUTHOUSE_TYPES = [
    "int", "string", "string", "string", "string", "string", "string", "string",
    "int", "bool", "string",
]

# 按页标签覆盖（与 templates/hissmes_mt_outhouse.html 的 LABELS 保持一致）
MT_OUTHOUSE_LABELS = {
    "IDX": "序号",
    "MesSiteCode": "工厂编码",
    "MesSiteName": "生产工厂名",
    "OutHouseDate": "出库日期",
    "InOutTypeCode": "入出库类型 CODE",
    "CompKind": "部品种类",
    "KSCPNo": "品番",
    "WarehouseCode": "仓库",
    "LocationCode": "装载位置",
    "LotNo": "LOT NO",
    "MachineCode": "对象号机",
    "Qty": "数量",
    "TargetSiteCode": "目标事业场",
    "VendorCode": "业体代码",
    "VendorPNo": "业体PNo",
    "StandardUnit": "基准单位",
    "UintPrice": "单价",
    "Amt": "金额",
    "CurrencyUnit": "货币单位",
    "Remark": "备注",
    "BoxBarCode": "盒子条形码",
    "OuthouseOrderNo": "出库单号",
    "Worker": "工作者",
    "PONo": "PO NO",
    "InvoiceNo": "发票号",
    "IsDeparted": "是否已出厂",
    "QtyOriginal": "原始数量",
    "QtyLimit": "数量上限",
    "INSERT_DATE": "创建时间",
    "INSERT_ID": "创建者",
    "UPDATE_DATE": "更新时间",
    "UPDATE_ID": "更新者",
}


def _as_bool(v):
    """把前端传来的 true/false/'0'/'1'/'true'/'false' 统一成 bool。"""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    return str(v).strip().lower() not in ("", "0", "false", "no", "off", "none")


def _as_int(v, default=0):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


def query_mt_outhouse(site="109", date_from="", date_to="", machine="",
                      inout_type="", ksc_pno="", lot_no="", vendor_code="",
                      target_site="0", like=True, warehouse=""):
    """资材出入库查询（SelectMTOuthouse），返回结构与其它 HISSMES 查询一致。"""
    today = datetime.date.today().isoformat()
    date_from = date_from or today
    date_to = date_to or today
    values = [
        _as_int(site, 109), date_from, date_to,
        machine or "", inout_type or "", ksc_pno or "", lot_no or "",
        vendor_code or "", _as_int(target_site, 0), _as_bool(like),
        warehouse or "",
    ]
    started = time.time()
    result = execute("HIMAT", "BizMat", "SelectMTOuthouse", values,
                     types=list(_MT_OUTHOUSE_TYPES))
    elapsed = round((time.time() - started) * 1000)

    cols, rows = extract_table(result)
    ts = ticket_status_of(result)
    error = None
    if not result.get("success"):
        error = result.get("Message") or result.get("error") or result.get("raw") or "查询失败"
    elif ts in ("expired", "missing", "carried_anon"):
        error = "票据已过期或缺失，服务端未识别操作账号（数据仅供参考，请更新票据）"
    return {
        "ok": bool(result.get("success")),
        "columns": cols,
        "rows": rows,
        "row_count": len(rows),
        "user_id": response_user_id(result),
        "log_id": result.get("logId", ""),
        "server_info": result.get("serverInfo", {}),
        "elapsed": elapsed,
        "ticket_status": ts,
        "error": error,
    }


def get_mt_outhouse_filter_options(site="109"):
    """拉取资材出入库页面的筛选下拉候选。"""
    site_i = _as_int(site, 109)
    factories, _ = get_factories()
    warehouses = _simple_pairs(
        execute("HIMAT", "BizMatControl", "GetWarehouse", [site_i, "Material"],
                types=["int", "string"]),
        "WarehouseName", "WarehouseCode")
    machines = _simple_pairs(
        execute("HIMAT", "BizMatControl", "GetMachineForOneSite", [site_i],
                types=["int"]),
        "MachineName", "MachineCode")
    cm_result = execute("HIMAT", "BizMatControl", "GetCarMakerFactoryPerOneSite",
                        [site_i, 0, ""], types=["int", "int", "string"])
    suppliers = _simple_pairs(cm_result, "CarMakerFactoryName", "CarMakerFactoryCode")
    inout_types = _simple_pairs(
        execute("HIMAT", "BizMatControl", "GetInOutTypePerSite",
                [site_i, "Material", ""], types=["int", "string", "string"]),
        "InOutTypeName", "InOutTypeCode")

    # 目标事业场候选：来自客户工厂主数据 + 当天数据中实际出现的 TargetSiteCode
    target_sites = []
    seen_ts = set()
    tcols, trows = extract_table(cm_result)
    if tcols and "TargetSiteCode" in tcols:
        ti = tcols.index("TargetSiteCode")
        for r in trows:
            v = r[ti]
            if v in (None, 0, "0", "") or v in seen_ts:
                continue
            seen_ts.add(v)
            target_sites.append({"code": str(v), "name": "目标事业场 " + str(v)})

    # 用当天全量结果补全：入出库类型实际出现值（如 Out01）与目标事业场
    base = query_mt_outhouse(site=str(site_i))
    if base.get("ok"):
        bcols, brows = base.get("columns") or [], base.get("rows") or []
        if "InOutTypeCode" in bcols:
            ci = bcols.index("InOutTypeCode")
            have = {t["code"] for t in inout_types}
            for r in brows:
                c = r[ci]
                if c not in (None, "") and str(c) not in have:
                    have.add(str(c))
                    inout_types.append({"code": str(c), "name": str(c)})
        if "TargetSiteCode" in bcols:
            ti = bcols.index("TargetSiteCode")
            for r in brows:
                v = r[ti]
                if v in (None, 0, "0", "") or v in seen_ts:
                    continue
                seen_ts.add(v)
                target_sites.append({"code": str(v), "name": "目标事业场 " + str(v)})

    return {
        "factories": factories,
        "warehouses": warehouses,
        "machines": machines,
        "suppliers": suppliers,
        "inout_types": inout_types,
        "target_sites": target_sites,
    }


# --------------------------------------------------------------------------
# 包装实际查询（HIMES / BizMesRoutPush.SelectProcessResult_PackageByTreeView）
# --------------------------------------------------------------------------
# 10 个参数：[0] 工厂；[1] 开始日期；[2] 结束日期；[3] 对象号机（[ALL]=全部）；
# [4] 车种代码(int，CarCode)；[5] ITEM代码(int，ItemCode)；[6] 品番；
# [7] 京信EO；[8] LOT NO；[9] 生产次数(ShiftCode，空=全部)。
_PACKAGE_RESULT_TYPES = [
    "int", "string", "string", "string", "int", "int", "string", "string", "string", "string",
]

# 按页标签覆盖（与 templates/hissmes_package_result.html 的 LABELS 保持一致）
PACKAGE_RESULT_LABELS = {
    "IDX": "序号",
    "MesSiteCode": "工厂编码",
    "MesSiteName": "生产工厂名",
    "ProcessCode": "标准工程",
    "ResultDate": "实施日期",
    "ResultShift": "生产次数",
    "CarName": "车种",
    "ItemName": "ITEM名",
    "SubPno": "品番",
    "LotNo": "LOT NO",
    "LotNoSAP": "LOT NO(SAP)",
    "PackSizeType": "分割类型",
    "EoKic": "京信EO",
    "CountOfCircuit": "回路数",
    "EoCustomer": "顾客EO",
    "Suffix": "后缀",
    "Remark": "备注",
    "MachineCode": "对象号机",
    "Worker": "工作者",
    "Qty": "数量",
    "QtyResultCircuit": "回路实际量",
    "StartDate": "开始日子",
    "EndDate": "结束日子",
    "CustomerCode": "顾客代码",
    "BarCode": "条码",
    "Pallet": "托盘",
    "CountOfWorker": "作业人数",
    "Serial": "流水号",
    "IsInhoused": "是否入库",
    "IsOuthoused": "是否出库",
    "IsTransfered": "是否移库",
    "INSERT_DATE": "创建时间",
    "INSERT_ID": "创建者",
    "UPDATE_DATE": "更新时间",
    "UPDATE_ID": "更新者",
}


def query_process_result_package(site="109", date_from="", date_to="",
                                 machine="", car_code="", item_code="",
                                 sub_pno="", eo_kic="", lot_no="", shift=""):
    """包装实际查询（SelectProcessResult_PackageByTreeView）。"""
    today = datetime.date.today().isoformat()
    date_from = date_from or today
    date_to = date_to or today
    values = [
        _as_int(site, 109), date_from, date_to, machine or "[ALL]",
        _as_int(car_code, 0), _as_int(item_code, 0),
        sub_pno or "", eo_kic or "", lot_no or "", shift or "",
    ]
    started = time.time()
    result = execute("HIMES", "BizMesRoutPush", "SelectProcessResult_PackageByTreeView",
                     values, types=list(_PACKAGE_RESULT_TYPES))
    elapsed = round((time.time() - started) * 1000)

    cols, rows = extract_table(result)
    ts = ticket_status_of(result)
    error = None
    if not result.get("success"):
        error = result.get("Message") or result.get("error") or result.get("raw") or "查询失败"
    elif ts in ("expired", "missing", "carried_anon"):
        error = "票据已过期或缺失，服务端未识别操作账号（数据仅供参考，请更新票据）"
    return {
        "ok": bool(result.get("success")),
        "columns": cols,
        "rows": rows,
        "row_count": len(rows),
        "user_id": response_user_id(result),
        "log_id": result.get("logId", ""),
        "server_info": result.get("serverInfo", {}),
        "elapsed": elapsed,
        "ticket_status": ts,
        "error": error,
    }


def get_package_result_filter_options(site="109", car_code="", only_items=False):
    """拉取包装实际查询页面的筛选下拉候选（号机/生产次数/车种/ITEM）。

    only_items=True 时只返回所选车种对应的 ITEM 下拉（车种联动时用，避免重复拉大列表）。
    """
    if only_items:
        items_only = []
        if str(car_code).strip() not in ("", "0"):
            items_only = _simple_pairs(
                execute("HIMES", "BizMesControl", "GetItemMasterFromEDM",
                        [_as_int(car_code, 0)], types=["int"]),
                "ItemName", "ItemCode")
        return {"items": items_only}

    site_i = _as_int(site, 109)
    factories, _ = get_factories()
    # 包装号机：站点号机主数据中 PKG-* 前缀（PKG-01 ... PKG-12）
    all_machines = _simple_pairs(
        execute("HIMAT", "BizMatControl", "GetMachineForOneSite", [site_i],
                types=["int"]),
        "MachineName", "MachineCode")
    machines = [m for m in all_machines if m["code"].upper().startswith("PKG")]
    if not machines:
        machines = all_machines

    shifts = _simple_pairs(
        execute("HIMES", "BizMesControl", "GetShiftMaster", [], types=[]),
        "ShiftName", "ShiftCode")
    cars = _simple_pairs(
        execute("HIWMS", "BizWmsControl", "GetCarMasterFromEDM", [], types=[]),
        "CarName", "CarCode")
    items = []
    if str(car_code).strip() not in ("", "0"):
        items = _simple_pairs(
            execute("HIMES", "BizMesControl", "GetItemMasterFromEDM", [_as_int(car_code, 0)],
                    types=["int"]),
            "ItemName", "ItemCode")
    return {
        "factories": factories,
        "machines": machines,
        "shifts": shifts,
        "cars": cars,
        "items": items,
    }
