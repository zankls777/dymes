# /mes/price 单价按业体绑定实施计划

## Context

`/mes/price` 当前虽已有 `customer`（业体）字段，但仅作为普通文本保存，取价逻辑 `_lot_unit_price()` 只按「品番 + 生效日期」匹配。因此同一个品番在同一天只能有一个全局价，无法表达「业体不同、单价不同」。用户确认：新录入单价必须选择业体；同时生产入库、LOT 反查、结算自动取价也要按业体匹配。

目标：把单价维护与自动取价粒度升级为「品番 + 业体 + 生效日期」，同时兼容历史空业体通用价，不破坏旧数据和旧 Excel。

## 核心约定

- `UnitPrice.customer` 存业体名称，与计划登录、生产入库、结算保持一致，不存业体代码。
- 新录入单价必须选择业体；历史空业体记录保留为「通用价」兜底。
- 同品番、同日期允许不同业体不同单价。
- 自动取价优先级：精确业体价 → 历史空业体通用价 → 无价（0/空），绝不串用其他业体价格。
- 不新增数据库唯一索引，先做应用层重复校验，避免旧库重复数据导致升级失败。

## 实施步骤

### 1. 页面配置与业体隔离

修改 [routes_mes_modules.py](file:///f:/TA/bom3/routes_mes_modules.py)：

- `PAGES['price']`（约 154-173 行）
  - `tenant_field` 从 `None` 改为 `customer`，让列表、导出、单条查询、编辑、删除自动复用 `_tenant_filter` / `_tenant_blocked` / `_target_tenant` / `_assign_tenant` 的业体隔离逻辑。
  - `upload_map` 补充旧别名 `客户 -> customer`，兼容历史 Excel。
  - 新增单价服务端校验：新增/编辑/导入时 `customer` 必填；同 `customer + pno + effective_date` 不允许重复（编辑排除自身），复用现有 `_make_create_view` / `_make_update_view` 的校验位置，补一个 price 专用重复校验函数。

### 2. 业体列表接口

修改 `customer_list`：

- 当前仅校验 `can_mes_plan`，导致仅拥有单价权限的用户无法加载业体下拉。
- 改为 `can_mes_plan` 或 `can_mes_price` 任一即可访问（管理员自动通过），仍沿用 `_tenant_list(user)` 过滤，非管理员只能看到授权业体。

### 3. 前端业体下拉

修改 [mes_unit_price.html](file:///f:/TA/bom3/templates/mes_unit_price.html)：

- `f-customer` 由输入框改为 `<select id="f-customer">`。
- 页面加载 `/mes/api/customers`，按 `cust_name` 填充下拉，参照 [mes_plan_login.html](file:///f:/TA/bom3/templates/mes_plan_login.html#L325-L360) 的 `fillCustomerSelect` 模式。
- 新增时业体必选；编辑历史空业体记录时临时加入「历史通用价（空业体）」选项供回显，但保存时要求补选有效业体。
- 编辑停用或不在下拉中的业体时，临时把原值加入选项，避免编辑丢值。
- 非管理员单业体账号锁定下拉；多业体账号可在授权范围内切换。

### 4. 自动取价按业体匹配

修改 `routes_mes_modules.py` 的 `_lot_unit_price`：

- 签名为 `_lot_unit_price(pno, on_date, customer=None)`。
- 查询排序优先级：
  1. `pno + customer` 且 `effective_date <= on_date` 的最新记录；
  2. 无精确业体价时，回退 `pno + 空customer` 历史通用价；
  3. 仍无则返回空。
- 绝不返回其他具名业体的价格。

同步修改调用点：

- `_apply_prod_unit_price(record, cfg, data, tenant=None)`：把 `_target_tenant` 或 LOT 解析出的业体传给 `_lot_unit_price`。
- `_make_create_view` / `_make_update_view`：生产入库调用 `_apply_prod_unit_price` 时传入已计算的 `tenant`。
- `_make_lot_lookup_view` 的 `with_price`（生产入库反查）和 `with_price_check`（计划登录价格状态）：传入 `tenant`。
- `_import_rows` 生产入库导入：传入 `tenant`。
- 移动端生产入库：仍走同一 REST API，无需单独改；后端统一计算。

修改 `routes_mes.py`：

- `_pno_price_info_map(pnos)` 升级为按 `(pno, customer)` 返回价格信息；复用同样的“精确业体 → 空业体通用价 → 无价格”回退逻辑。
- 在 `_build_settlement` 中已有 `plan_tenant_map[(pno, lot)]`，用它查对应业体基价。
- `_base_row` 使用 `price_info.get((pno, tenant), (0.0, 'CNY'))`。

### 5. 数据兼容

- `models/unit_price.py`：保留 `customer` 字段，新增 `(pno, customer, effective_date)`、`(customer, pno, effective_date)` 普通索引；不改历史数据。
- `utils/schema_upgrade.py`
  - `COLUMN_UPGRADES['unit_price']` 补 `customer VARCHAR(100)`（兼容极旧库）。
  - `INDEX_STATEMENTS` 增加上述普通索引的幂等创建语句。
  - 不加唯一索引：历史空业体/旧 Excel 可能存在重复，直接加唯一索引会让升级失败；先用应用层重复校验。
- `PAGES['price']`
  - `tenant_field` 从 `None` 改为 `customer`，复用现有 `_tenant_filter` / `_target_tenant` / `_tenant_blocked` 实现业体隔离。
  - `upload_map` 增加旧别名 `客户 -> customer`。
  - 新增/编辑单价时服务端校验 `customer` 必填；同一 `customer + pno + effective_date` 不允许重复（排除自身）。
  - 历史空业体记录允许查看/回显，编辑时要求补选业体；旧 Excel 无业体列时不整体失败：非管理员自动回填授权业体，管理员允许空业体作为通用价并提示。
  - 导出补上 `customer` / `currency` 列头。

### 6. 验证

1. 启动或重启服务触发 `schema_upgrade.py`，确认新索引创建成功。
2. 在业体主数据准备 A、B 两个启用业体。
3. `/mes/price` 新增：
   - 同品番、同生效日期，A 业体单价 10、B 业体单价 20；管理员列表应同时看到两条。
   - 重复新增 A 同品番同日期应被阻止。
   - 非管理员 A/B 分别只看到本业体单价。
4. 编辑弹窗业体应为下拉且能正确回显；新增业体必选。
5. 生产入库 LOT 反查：A 业体带 10，B 业体带 20。
6. 历史空业体单价作为通用价兜底；无对应业体价时不串用其他业体价。
7. Excel 导入：有“业体/客户”列按值入库；无业体列按兼容策略处理。
8. 结算清单：同品番不同业体按各自单价计算金额。
9. 新增 `tests/test_mes_price_customer.py`（放 tests/ 目录，符合仓库规范）覆盖：按业体取价、空业体回退、生产入库自动取价、价格 CRUD 业体隔离/必填/重复校验、结算按业体取价。

关键文件：`routes_mes_modules.py`、`models/unit_price.py`、`templates/mes_unit_price.html`、`utils/schema_upgrade.py`、`routes_mes.py`、`tests/test_mes_price_customer.py`。