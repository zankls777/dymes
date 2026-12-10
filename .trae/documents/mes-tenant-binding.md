# MES 业务实体（业体）绑定规则说明

> 适用模块：`/mes/plan`、`/mes/production`、`/mes/quality`、`/mes/group`
> 关联文档：`price-customer-binding.md`（单价按业体绑定）

## 一、业体字段映射

| 模块 | 页面路由 | 数据表 | 业体列 | 说明 |
| --- | --- | --- | --- | --- |
| 计划登录 | `/mes/plan` | `plan_login` | `customer` | 历史列名沿用 `customer` 承载业体 |
| 生产入库 | `/mes/production` | `production_inbound` | `tenant` | |
| 品质检查(包装) | `/mes/quality` | `quality_check` | `tenant` | |
| 结算清单 | `/mes/group` | 聚合查询 | 见下「结算业体定位」 | 无独立表，按来源记录取值 |

配置集中在 `routes_mes_modules.PAGES[key]['tenant_field']`。

## 二、业体归属（写入）规则

写入时由 `_target_tenant()` 决定记录业体：

1. **管理员**
   - 计划登录：取表单 `customer`
   - 生产/品质：优先按**作业人所属业体**，其次取该 LOT 计划记录的唯一业体
2. **非管理员（单/多业体账号）**
   - 计划登录：表单业体在授权集合内则采用 → 沿用原记录业体 → 回退首个授权业体
   - 生产/品质：**作业人归属业体**（与当前记录不同则以作业人为准）→ 沿用原记录业体 → 按 LOT 计划推导 → 回退首个授权业体

> 作业人 → 业体映射由 `_operator_tenant()` 基于用户账号的 `tenant` / `tenant_scope` 解析，
> 作业人可匹配 `username` 或 `full_name`。**同一 LOT 被多业体同时作业时，这是区分业体的关键。**

## 三、LOT 反查（读取）规则

`_make_lot_lookup_view` 生产/品质反查支持 `operator` 参数：

- 传入 `operator` 时，按作业人所属业体定位，仅返回该业体的计划数量、作业者清单、单价与可入库/可包装上限
- 管理员可再通过 `tenant` / `customer` 参数显式指定业体
- 未传 `operator` 时回退为：授权集合内该 LOT 的（最早）计划业体

前端（`mes_production_inbound.html` / `mes_quality_check.html`）在 LOT 反查与作业者切换时均携带 `operator`。

## 四、结算业体定位规则（`/mes/group`）

`routes_mes.py` 构建结算行时：

- 业体按 **(品番, LOT, 作业者)** 精确定位，来源为生产入库/品质检查记录的 `tenant` 列
- 未命中时回退到 **(品番, LOT)** 的计划登录业体
- 单价按定位到的业体取价（`(品番, 业体)` 精确价 → 空业体通用价兜底）

这样同一 LOT 下不同作业人会各自展示业体与单价，不再全部串到首个计划业体。

## 五、数据隔离（列表/查询）

非管理员按 `_tenant_filter` 以授权业体集合过滤，未绑定业体的账号列表为空并阻断业务操作（`_tenant_blocked`）。管理员不限制，可跨业体查看。

## 六、历史数据回填

修复前写入的错串记录可用 `scripts/backfill_mes_tenant.py` 按作业人重新归属：

```bash
python scripts/backfill_mes_tenant.py            # dry-run，只打印将变更的行
python scripts/backfill_mes_tenant.py --apply    # 实际写库
python scripts/backfill_mes_tenant.py --apply --table production   # 仅生产入库
```

回填口径与运行时一致：作业人业体须在该 LOT 的计划业体集合内才采用；无法判定（作业人查不到/不在计划业体集合、空作业人）一律保持原值，不擅自改写。

## 七、回归测试

- `tests/test_mes_tenant_isolation.py`：列表隔离、同 LOT 双业体登录、强制本人业体
- `tests/test_mes_group_tenant.py`：结算业体筛选/隔离/汇总分组
- `tests/test_mes_lot_multi_tenant.py`：**同一 LOT 多业体作业的业体分离**（生产/品质写入、结算取价、反查作用域）
- `tests/test_backfill_mes_tenant.py`：**历史数据回填脚本**（按作业人修正、无法判定保持原值、dry-run 不写库）
