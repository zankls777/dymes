# BOM3 大焱资料管理系统

基于 Flask 的 BOM / 资料管理 Web 应用，覆盖资料对比、线束业务、投入计算、MES 生产、图纸工具与系统权限管理。支持 SQLite / MySQL 双数据库，可离线部署于内网环境。

> 本文档面向**开发者**，说明项目目录结构、各核心文件/模块的功能用途与二次开发约定。
> 搭建部署见 [docs/SETUP.md](docs/SETUP.md)；终端用户操作见 [docs/USER_GUIDE.md](docs/USER_GUIDE.md)。

---

## 1. 技术栈与版本

| 类别 | 技术 |
|------|------|
| 后端 | Python 3.12、Flask 3（应用工厂模式）、SQLAlchemy 2、Flask-Migrate、Flask-Login、Flask-Caching、Flask-WTF |
| WSGI | Waitress（生产）/ Flask 内置服务器（开发） |
| 数据库 | SQLite（默认，零配置）/ MySQL（环境变量切换） |
| 数据处理 | pandas、numpy、openpyxl、xlrd、ezdxf |
| 离线识别 | zxing-cpp（条码/二维码）、RapidOCR + onnxruntime（OCR）、OpenCV headless |
| 前端 | Jinja2 模板 + 原生 JS + Tailwind CSS（node_modules 仅用于样式构建，非运行必需） |

依赖清单见 [requirements.txt](requirements.txt)，所有版本均在 Python 3.12 生产实测通过。

---

## 2. 目录结构与文件职责

```
bom3/
├── app.py                      # 启动入口：端口/管理员账号/密钥集中配置，按 FLASK_CONFIG 启动
├── app_factory.py              # 应用工厂 create_app()：蓝图注册、CSRF、日志、结构升级、缓存预热、备份调度、静态缓存头
├── config.py                   # 开发/生产/测试配置类、SECRET_KEY 加载、数据库 URI、SQLite 目录初始化
├── db.py                       # Flask-SQLAlchemy 实例（关闭 expire_on_commit）
├── requirements.txt            # Python 依赖清单
├── start.bat / start.sh        # Windows / Linux 一键启动脚本（端口检测、虚拟环境激活）
│
├── routes.py                   # 主业务蓝图 main_bp：资料、线束、投入、资材入库、在库、盘点、标签打印、菜单管理、关于与更新
├── routes_cad.py               # CAD 蓝图 cad_bp：RW 图纸核对与 DXF 回路标记产出
├── routes_rbac.py              # 权限蓝图 rbac_bp（/rbac）：权限项、权限组、用户覆盖
├── routes_nas.py               # NAS 蓝图 nas_bp（/nas）：共享盘文件检索
├── routes_mes.py               # MES 蓝图 mes_bp（/mes）：MES 结算清单
├── routes_mes_modules.py       # MES 子模块蓝图 mes_mod_bp（/mes）：计划/生产入库/品质/单价
├── routes_user_mgmt.py         # 用户管理蓝图 user_mgmt_bp（/api/user-mgmt）：用户增删改、批量导入、权限分配
│
├── data_management_service.py  # 数据上传入库服务（SubList/UsageList 批次保存、解析、导出）
├── auto_backup_service.py      # 自动备份调度（手动/自动备份到网盘）
├── auto_loading_engine.py      # 汽车厂装车实际数据引擎（解析、汇总、导出）
├── invest_summary_engine.py    # 投入计划书汇总引擎
├── corrugated_location_service.py # 波纹管位置录入服务
├── excel_import_config.py      # Excel 导入列配置
├── query_cache.py              # QueryCacheManager 缓存层（列表/权限/计数缓存、LRU、TTL、失效）
├── db_maintenance.py           # 数据库维护（VACUUM、索引、完整性）
├── build_deploy_pkg.py         # 部署包构建（收集运行必需文件打 tar.gz）
│
├── models/                     # SQLAlchemy 数据模型（按业务域单文件组织，无 __init__.py，
│   │                           #   由各使用处 from models.xxx import 触发注册到 db.metadata）
│   ├── file_info.py            #   文件信息（含 EO/冻结/车种/上传时间等索引，关联用户 selectin）
│   ├── sub_list.py / usage_list.py # 资料明细（大量 NOCASE 活跃部分索引）
│   ├── user_info.py            #   用户账号
│   ├── rbac.py                 #   权限项/权限组/用户组/用户覆盖
│   ├── vehicle_type.py         #   车种
│   ├── finished_product.py     #   成品（EO 主数据）
│   ├── operation_log.py        #   操作日志
│   ├── system_setting.py       #   系统键值配置（侧边栏布局、开发者设置等）
│   └── ...                     #   其余业务模型（线束/入库/库存/盘点/MES/标签模版等）
│
├── utils/                      # 工具库
│   ├── sidebar_menu.py         #   侧边栏菜单目录（PAGE_DEFS/ENTRY_DEFS/DEFAULT_GROUPS）与分组布局
│   ├── permission_catalog.py   #   权限项目录（MODULES + PERMISSION_CATALOG，页面/按钮级）
│   ├── permission_utils.py     #   权限校验 check_permission / 有效权限计算
│   ├── rbac_service.py         #   RBAC 服务（权限目录同步、组授权、有效权限计算）
│   ├── pagination.py           #   分页参数统一解析（page>=1、per_page 上限 100）
│   ├── schema_upgrade.py       #   启动时数据库结构升级（建表/补列/补索引，幂等）
│   ├── updater.py              #   在线更新（版本检查、git/dulwich 拉取、覆盖、代理/加速源）
│   ├── operation_logger.py     #   操作日志记录
│   ├── image_code_reader.py    #   标签拍照识别（zxing-cpp + RapidOCR 离线）
│   ├── export_task.py / db_export.py # 数据导出
│   ├── time_utils.py           #   UTC+8 时间工具
│   ├── cad/                    #   DXF 图纸标记（ezdxf）
│   └── nas/                    #   NAS 客户端（dsm_client / nas_client）
│
├── security/                   # 安全组件（防暴力破解 bruteforce_guard 等）
├── templates/                  # Jinja2 模板（_navbar.html 为数据驱动侧边栏，其余为各业务页面）
├── static/                     # 静态资源（css/js/fonts/images；static/uploads 为上传文件目录）
├── scripts/                    # 运维脚本（回填、迁移、打包、restart_helper.py 更新重启助手）
├── migrations/                 # Flask-Migrate / Alembic 迁移
├── tests/                      # 测试（unittest 风格，直接 python 运行）
│   ├── test_permissions.py     #   权限/路由资源/零权限守卫/权限码完整性（20 用例）
│   └── test_freeze_thaw.py     #   文件冻结/解冻业务（31 用例）
├── instance/                   # 运行期生成：app.db、.secret_key、admin_initial_password.txt、update_config.json
├── logs/                       # 运行日志（按天轮转）
└── docs/                       # SETUP.md / USER_GUIDE.md
```

---

## 3. 启动流程追踪

```
app.py
  └─ 集中配置（端口 5004、管理员账号、SECRET_KEY 生成并写入环境变量）
  └─ 设置 FLASK_CONFIG（development / production）
  └─ create_app()                       [app_factory.py]
       ├─ 加载配置类                     [config.py]
       ├─ ensure_sqlite_dir()            [config.py] 确保 instance/ 存在
       ├─ 初始化扩展 db/migrate/login_manager/cache
       ├─ ensure_schema_ready()          [utils/schema_upgrade.py] 幂等建表/补列/补索引
       ├─ 注册蓝图 main/cad/rbac/nas/mes/mes_mod/user_mgmt
       ├─ 同步权限目录 + 创建/同步管理员账号（含弱口令强制重置）
       ├─ 注册上下文处理器 inject_sidebar_menu（按权限生成侧边栏）
       ├─ 注册 asset_v() 静态资源版本号（文件 mtime）
       ├─ after_request：静态资源 30 天 Cache-Control
       ├─ 缓存预热 + 自动备份调度
       └─ （开发）Flask 内置服务器 /（生产）Waitress，监听 5004
```

---

## 4. 蓝图与路由地图

| 蓝图 | 变量 | 模块 | 前缀 | 职责 |
|------|------|------|------|------|
| main | `main_bp` | routes.py | — | 核心业务：资料、线束、投入、资材入库、在库/出入库、盘点、标签打印、菜单管理、关于与在线更新 |
| cad | `cad_bp` | routes_cad.py | — | RW 图纸核对与 DXF 标记产出 |
| rbac | `rbac_bp` | routes_rbac.py | `/rbac` | 权限项、权限组、用户覆盖 |
| nas | `nas_bp` | routes_nas.py | `/nas` | 共享盘文件检索 |
| mes | `mes_bp` | routes_mes.py | `/mes` | MES 结算清单 |
| mes_mod | `mes_mod_bp` | routes_mes_modules.py | `/mes` | MES 子模块（计划/生产/品质/单价） |
| user_mgmt | `user_mgmt_bp` | routes_user_mgmt.py | `/api/user-mgmt` | 用户增删改、批量导入、权限分配 |

详细蓝图说明另见 [BLUEPRINT_DOCUMENTATION.md](BLUEPRINT_DOCUMENTATION.md)。

---

## 5. 数据模型概览

- **资料域**：`FileInfo`（文件元信息，EO/冻结/车种）→ `SubList` / `UsageList`（明细，按 source_file 关联）。
- **用户与权限域**：`UserInfo`（账号，is_admin 直接放行）；`rbac.py` 提供权限项/权限组/用户组/用户覆盖，权限码以 `can_*` 命名。
- **业务域**：成品（`FinishedProduct`，含实际 EO `eo` 与参考 EO `usage_eo`）、车种（`VehicleType`）、线束（LOT/扫描/压高/返回）、资材入库与库存、盘点、MES、标签模版。
- **系统域**：`SystemSetting`（键值配置，存侧边栏布局、开发者设置等）、`OperationLog`（操作日志）。

模型索引策略：`sub_list`/`usage_list` 使用大量 **NOCASE 活跃部分索引**（`WHERE deleted=0 AND is_frozen=0`）支撑等值/模糊搜索；`file_info` 按 `upload_time`（排序）、`vehicle_type`（过滤）、`eo`、`file_type`、`is_frozen` 等建索引。索引由 `models/*.__table_args__` 声明 + `utils/schema_upgrade.py` 幂等补齐。

---

## 6. 核心机制

### 6.1 权限模型
- 权限目录唯一数据源：`utils/permission_catalog.py`（`MODULES` + `PERMISSION_CATALOG`）。
- 启动时 `utils/rbac_service.py:sync_permission_catalog()` 仅 upsert（不删旧行）。
- 运行时 `check_permission(user_id, code)` 实时校验；`session['user_permissions']` 与 `session['is_admin']` 每请求刷新，权限变更无需重新登录即可生效。
- 零权限全局守卫（`app_factory.py`）：仅放行首页/登录/登出/维护页与静态资源。

### 6.2 侧边栏菜单
- 唯一数据源：`utils/sidebar_menu.py` 的 `PAGE_DEFS`（页面/权限）、`ENTRY_DEFS`（图标/条目）、`DEFAULT_GROUPS`（默认分组）。
- 分组布局可由管理员在「菜单管理」调整，存于 `SystemSetting`；`normalize_layout()` 会把目录中缺失的条目自动补回默认分组，避免新增页面菜单“凭空消失”。
- 模板 `_navbar.html` 遍历 `sidebar_menu` 渲染，无硬编码菜单项。

### 6.3 缓存与静态资源
- `query_cache.py:QueryCacheManager` 提供列表/权限/计数缓存（LRU + TTL + 失效）。
- 静态资源版本号 `asset_v()`（按文件 mtime）配合 30 天强缓存，避免浏览器缓存旧 JS/CSS。

### 6.4 分页与事务约定
- 分页统一用 `utils/pagination.py:parse_page_per_page()`（page≥1、per_page≤100），不要在路由里直接 `request.args.get('page')`。
- 数据库写操作必须 `try: db.session.commit() except: db.session.rollback(); raise`；批量入库用 `db.session.begin_nested()`（SAVEPOINT）隔离单行失败。

---

## 7. 测试

采用 unittest 风格，**直接以 Python 运行**（无 pytest 依赖）：

```bash
python tests/test_permissions.py    # 权限/路由资源/零权限守卫/权限码完整性（20 用例）
python tests/test_freeze_thaw.py    # 文件冻结/解冻业务（31 用例）
```

其中 `PermissionCodeIntegrityTestCase` 会扫描 `routes*.py` 与 `utils/sidebar_menu.py` 中引用的权限码，断言均存在于 `PERMISSION_CODES`，防止权限码被误删导致页面 403。

---

## 8. 二次开发约定

- **新增页面**：在对应 `routes_*.py` 加路由 → 在 `permission_catalog.py` 注册 `can_*` 权限码 → 在 `sidebar_menu.py` 的 `PAGE_DEFS/ENTRY_DEFS/DEFAULT_GROUPS` 注册菜单 → 跑 `tests/test_permissions.py` 校验权限码完整性。
- **新增模型字段**：改 `models/*.py` 并在 `utils/schema_upgrade.py` 补幂等升级（补列/补索引）；需要时补 `migrations/` 迁移。
- **数据库写**：遵循 §6.4 的 commit/rollback 与 SAVEPOINT 约定。
- **提交信息**：遵循 Conventional Commits 中文规范 `<type>(<scope>): <subject>`（type：feat/fix/docs/style/refactor/test/chore）。

---

## 9. 相关文档

- [docs/SETUP.md](docs/SETUP.md) — 管理员搭建部署说明
- [docs/USER_GUIDE.md](docs/USER_GUIDE.md) — 终端用户使用说明
- [BLUEPRINT_DOCUMENTATION.md](BLUEPRINT_DOCUMENTATION.md) — 蓝图结构详述
- [env_example.txt](env_example.txt) — 环境变量示例
