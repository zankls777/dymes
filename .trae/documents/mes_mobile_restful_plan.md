# MES 生产/品质 RESTful API 与移动端填报实施计划

## Context

`/mes/production` 与 `/mes/quality` 已有列表、新增、编辑、删除、LOT 反查等接口，但缺少单条查询、局部更新、提交前状态校验，以及统一的 JSON 参数/异常响应。现有页面虽做过部分移动端适配，但表单字段多、层级深，不适合一线员工在手机上自主填报。本次在不改数据库结构、不新增权限码的前提下，原地扩展现有 API，并新增两个独立移动端轻量化填报页，支持本地离线草稿与清晰反馈。

## 实施范围与约束

- 复用现有 Flask 蓝图 `mes_mod_bp`、PAGES 配置、权限码、业体隔离、数量校验与单价脱敏逻辑。
- 不新增数据库字段；生产/品质模型无 status 列，状态校验返回计算值（计划状态、数量上限、剩余量、是否可提交）。
- 离线暂存仅使用浏览器 `localStorage`，不新增服务端草稿表或接口。
- 新增文件按规则放入 `templates/`、`static/js/pages/`、`tests/`，根目录不新增散落脚本。
- 所有新增/修改代码使用中文注释。

## 1. 后端 RESTful 接口扩展

修改 `F:\TA\bom3\routes_mes_modules.py`：

1. 新增统一 JSON 请求体解析 helper：
   - 建议名 `_parse_json_object()`。
   - 非法 JSON、空 body、非 object 返回 `400 {success:false,message:'请求体必须为 JSON 对象'}`。
   - `_make_create_view` / `_make_update_view` 改为调用该 helper。

2. 强化参数校验：
   - 扩展 `_validate_payload(cfg, data, partial=False)`。
   - 继续复用 `upload_required` 必填配置。
   - `inbound_qty` / `check_qty` 必须为大于 0 的整数；0、负数、非数字返回 400。
   - 日期字段存在时必须可被 `_to_date` / `_to_datetime` 解析。
   - `partial=True` 时只校验传入字段，用于 PATCH；未知字段忽略，避免破坏已有前端。

3. 补全 REST 接口：
   - `GET /mes/api/{key}/<int:record_id>`：单条查询，新增 `_make_get_view(key)`；复用页面权限 `can_mes_{key}`、业体隔离；生产记录按 `PERM_PRODUCTION_UNMASK` 对 `unit_price` 打码。
   - `PATCH /mes/api/{key}/<int:record_id>`：局部更新；复用/参数化 `_make_update_view(key, partial=False)`，先合并当前记录 `to_dict()` 与请求字段，再走既有校验、数量上限、单价重算、计划状态联动。
   - `GET /mes/api/{key}/<int:record_id>/status-check`：按记录校验状态。
   - `GET /mes/api/{key}/status-check?lot_no=...&inbound_qty|check_qty=...&exclude_id=...`：移动端提交前按 LOT 校验。
   - 新增 `_make_status_check_view(key, by_record=False)`，复用 `_tenant_list` / `_resolve_lot_tenant` / `_query_plan_lot_info` / `_prod_inbound_qty_limit` / `_quality_qty_limit` / `_sync_plan_status` 的口径。只读权限使用 `can_mes_{key}`。

4. 状态校验返回结构：
   ```json
   {
     "success": true,
     "item": {
       "lot_no": "...", "pno": "...", "vehicle_type": "...",
       "plan_status": "pending|done", "plan_qty": 100,
       "used_qty": 60, "remaining_qty": 40,
       "can_submit": true, "message": "可提交"
     }
   }
   ```
   无计划、超量、未绑定业体时 `can_submit=false` 或返回 400/403，真正提交仍由现有服务端校验兜底。

5. 路由注册放在 `routes_mes_modules.py` 末尾现有循环附近；静态路径 `status-check` 与 `<int:record_id>` 不冲突。新增轻量 `HTTPException` 错误处理：仅 `/mes/api/` 路径返回 JSON，其他页面保持原行为。

6. 修改 `F:\TA\bom3\app_factory.py` 两处 `_wants_json()`（登录拦截约 L227、全局异常处理约 L825），增加 `request.path.startswith('/mes/api/')`，确保未登录/404/405/500 对 API 返回 JSON，不返回 HTML 重定向。

## 2. 移动端独立填报页

后端页面路由：在 `routes_mes_modules.py` 新增 `_make_mobile_page_view(key)`，注册：

- `GET /mes/production/mobile`
- `GET /mes/quality/mobile`

复用 `_make_page_view` 的登录、权限与 `Cache-Control: no-store` 策略；注入 `window.MES_MOBILE_CFG`，包含 apiBase、lotLookupUrl、statusCheckUrl、canAdd/canEdit、defaultOperator、currentTenant、draftKey、字段配置等。

新增模板：

- `F:\TA\bom3\templates\mes_production_mobile.html`
- `F:\TA\bom3\templates\mes_quality_mobile.html`

新增 JS：

- `F:\TA\bom3\static\js\pages\mes_production_mobile.js`
- `F:\TA\bom3\static\js\pages\mes_quality_mobile.js`

模板复用 `_navbar.html`、`_styles.html`、`common.css`、`pda_bridge.js`，脚本用 `asset_v()` 加版本号。UI 要求：

- 单列表单、无嵌套弹窗；输入字号 ≥16px，按钮高度 ≥46px，LOT 输入使用 `.scan-input`（48px）接入扫码桥。
- 适配小屏、刘海屏安全区和 iOS 聚焦不放大；顶部固定成功/错误提示条，避免 `alert()`。
- 生产字段：LOT 扫码、入库日期、入库数量、作业者、备注；品番/车种/单价只读展示，单价按权限打码。
- 品质字段：LOT 扫码、包装时间、检查数量、检查员、作业者、备注；品番/车种只读展示。
- LOT 输入完成后调用现有 `lot_lookup` 自动带出资料，并调用 `status-check` 显示剩余量；提交前禁用无权限或不可提交状态。

## 3. 离线草稿

在两个移动端 JS 中使用 `localStorage`：

- `mes_mobile_draft_production_v1`
- `mes_mobile_draft_quality_v1`

草稿数组元素包含 `clientRequestId`、`form`、`status`、`createdAt`、`updatedAt`、`lastError`。输入防抖 300ms 自动保存；提交成功移除对应草稿；400/403 保留草稿并展示明确错误；网络失败标记 `queued`。页面加载和 `online` 事件触发串行 `flushDrafts()`，使用全局锁防止重复提交。提交时带 `clientRequestId` 作为幂等标识（服务端忽略该字段，仅用于前端去重）。

## 4. 测试矩阵

新增 `F:\TA\bom3\tests\test_mes_mobile_api.py`，沿用 `unittest` + Flask `test_client` 模式：

- GET 单条；生产单价打码/解封；跨业体 404。
- status-check：无计划、正常、超量、编辑 `exclude_id` 排除自身。
- POST/PATCH：合法创建、部分编辑、数量 0/负数/非数字、坏 JSON、非法日期、超计划数量。
- 权限与登录：无 add/edit 403；仅页面权限可 status-check；未登录 API 返回 JSON 401。
- 业体隔离：A/B 隔离、未绑定业体 403。
- 品质提交后计划状态联动为 `done`。
- 移动页 200、包含 `MES_MOBILE_CFG` 与版本化脚本引用。

回归执行：

```powershell
python -m unittest tests.test_mes_mobile_api -v
python -m unittest tests.test_mes_tenant_isolation tests.test_mes_group_tenant -v
```

手动验证：启动 `python app.py`，用手机尺寸浏览器访问 `/mes/production/mobile` 与 `/mes/quality/mobile`，验证扫码带出、断网暂存、恢复网络提交、成功/错误提示与数据落库。

## 关键文件

- `F:\TA\bom3\routes_mes_modules.py`
- `F:\TA\bom3\app_factory.py`
- `F:\TA\bom3\templates\mes_production_mobile.html`
- `F:\TA\bom3\templates\mes_quality_mobile.html`
- `F:\TA\bom3\static\js\pages\mes_production_mobile.js`
- `F:\TA\bom3\static\js\pages\mes_quality_mobile.js`
- `F:\TA\bom3\tests\test_mes_mobile_api.py`
