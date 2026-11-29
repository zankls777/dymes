# BOM3 大焱资料管理系统 — 搭建说明

> 面向**运维 / 管理员**：环境部署、系统配置、启动运维全流程。
> 终端用户操作见 [USER_GUIDE.md](USER_GUIDE.md)；目录结构与文件职责见 [../README.md](../README.md)。
> 适用版本：2026-11 现行版本（Python 3.12 生产实测通过）。

---

## 1. 系统概述

大焱资料管理系统是基于 Flask 的 BOM/资料管理 Web 应用，涵盖：资料管理（SubList/UsageList 上传/对比/EO 冻结）、线束业务（LOT 登录/扫码/标签拍照识别）、投入计算、资材入库与在库、MES 生产、图纸工具（RW 核对/DXF 标记）、系统管理（用户/权限/菜单/备份/日志）、关于与在线更新。

- 默认端口 **5004**；默认数据库 **SQLite**（零配置），可选 MySQL。
- 可**完全离线**运行；标签拍照识别为本地 OCR 推理，无需联网。

---

## 2. 环境要求

| 项目 | 要求 |
|------|------|
| Python | **3.10+**（生产实测 3.12，推荐 `py -3.12`） |
| 操作系统 | Windows 10/11 或 Linux（Win7 无法运行 Python 3.10+，仅可作浏览器访问端） |
| 数据库 | SQLite（默认，免安装）／MySQL 5.7+（可选） |
| 浏览器 | Chrome / Edge / Firefox |
| 磁盘 | 建议 ≥ 2GB（含数据库与上传文件） |
| 网络 | 可离线运行；仅「在线更新」与「依赖安装」需要网络 |

---

## 3. 安装步骤

### 3.1 安装 Python

下载并安装 [Python 3.12](https://www.python.org/downloads/)（勾选 **Add Python to PATH**）。验证：`py -3.12 --version`。

### 3.2 获取代码并创建虚拟环境（推荐）

```bat
:: Windows
cd /d f:\TA\bom3
py -3.12 -m venv .venv
.venv\Scripts\activate
```

```bash
# Linux
cd /path/to/bom3
python3.12 -m venv .venv
source .venv/bin/activate
```

### 3.3 安装依赖

```bash
pip install -r requirements.txt
# 网络较慢时使用清华镜像：
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

### 3.4 安装 OCR 识别四件套（标签拍照识别功能必需）

> **关键**：四件套必须装到「运行服务的同一个解释器」中。缺任何一个，标签拍照识别会全字段「未识别」（服务不报错，易误判为照片问题）。

在线机器：

```bash
py -3.12 -m pip install zxing-cpp rapidocr-onnxruntime opencv-python-headless Pillow
```

内网离线机器（先在有网机器下载）：

```bash
# 有网机：下载到 pkgs 目录（注意与目标机同平台同 Python 版本）
py -m pip download zxing-cpp rapidocr-onnxruntime opencv-python-headless Pillow -d ./pkgs
# 内网机：从本地目录安装
py -m pip install --no-index --find-links=./pkgs zxing-cpp rapidocr-onnxruntime opencv-python-headless Pillow
```

> **Linux/NAS**：必须用 `opencv-python-headless`。普通 `opencv-python` 依赖桌面库，无桌面环境会报 `libxcb.so.1` / `libGL.so.1` 缺失，表现为「识别引擎异常」而非缺包。若已装普通版，先 `pip uninstall -y opencv-python` 再装 headless。

验证（在运行服务的解释器下执行，四项均能导入即 OK）：

```bash
python -c "import zxingcpp, rapidocr_onnxruntime, cv2, PIL; print('OK')"
```

---

## 4. 配置说明

所有配置均有默认值，**零配置即可启动**。需要调整时通过环境变量覆盖（可参考 [../env_example.txt](../env_example.txt)）：

| 环境变量 | 默认值 | 说明 |
|----------|--------|------|
| `APP_PORT` | `5004` | 服务端口 |
| `ADMIN_USERNAME` | `admin` | 初始管理员账号 |
| `ADMIN_PASSWORD` | 自动生成 | 未设置时生成 16 位强随机口令，写入 `instance/admin_initial_password.txt`（重启复用） |
| `FLASK_CONFIG` | `development` | `production`（Waitress 多线程）/ `development`（Flask 热重载调试） |
| `DATABASE_TYPE` | `sqlite` | `sqlite` / `mysql` |
| `SQLITE_PATH` | `instance/app.db` | SQLite 库文件路径（建议绝对路径） |
| `MYSQL_HOST/PORT/USER/PASSWORD/DATABASE` | — | `DATABASE_TYPE=mysql` 时生效（密码请用环境变量注入，勿硬编码） |
| `SECRET_KEY` | 自动生成 | 未设置时生成并持久化到根目录 `.secret_key`（勿提交仓库） |
| `SESSION_LIFETIME` | `43200` | 会话有效期（秒，默认 12 小时） |
| `HTTP_PROXY` / `HTTPS_PROXY` | — | 在线更新的默认代理（页面配置优先） |

端口与管理员账号也可直接在 `app.py` 顶部修改。

---

## 5. 数据库初始化

- 首次启动自动建库建表（`instance/app.db`），由 `utils/schema_upgrade.py` **幂等**完成建表/补列/补索引，并预热数据缓存。
- 无需手动执行迁移命令；`migrations/` 中的 Alembic 迁移供开发期结构演进参考。
- 切换 MySQL：设置 `DATABASE_TYPE=mysql` 及对应 `MYSQL_*` 变量后重启即可。

---

## 6. 启动与停止

### 6.1 Windows（推荐双击 `start.bat`）

`start.bat` 自动完成：Python 版本检查 → 依赖检查 → 端口占用清理 → 生产模式启动 → 自动打开浏览器。

### 6.2 Linux

```bash
bash start.sh                     # 一键启动（自动预热、等待就绪、打开浏览器）
bash start.sh --port 8080         # 指定端口
bash start.sh --no-browser        # 不打开浏览器
```

停止：`ps -ef | grep app.py` 找到 PID 后 `kill <PID>`；重启脚本会自动清理端口。

### 6.3 手动启动

```bash
python app.py                    # 默认 development 模式（调试热重载）
# 生产模式：
#   Windows:  set FLASK_CONFIG=production && python app.py
#   Linux:    FLASK_CONFIG=production python app.py
```

---

## 7. 首次登录

浏览器访问 `http://localhost:5004`，使用管理员账号登录即搭建完成。

- 默认账号：`admin`；密码为 `ADMIN_PASSWORD` 的值，未设置时见 `instance/admin_initial_password.txt`（**上线前请立即修改密码**）。
- 启动时会自动创建/同步管理员账号，并对历史弱口令（如 `admin123!`）强制重置为强随机口令并落盘提示。
- 后续在「用户与权限管理」中创建普通用户并分配页面/按钮权限；新用户默认无任何权限，需显式授权。

---

## 8. 在线更新与网络配置（可选）

系统内置「关于」页（`/about`）与在线更新能力，适合内网 / NAS 环境一键升级。

### 8.1 更新机制

| 场景 | 行为 |
|------|------|
| 目录含 `.git` 且系统有 git | `git fetch` + `--ff-only` 快进合并 |
| 无 `.git`（部署包），有 git | 浅克隆源码后覆盖（GitHub → Gitee 回退） |
| 无 git，已安装 dulwich | 纯 Python 浅克隆后覆盖 |
| 以上均不可用 | 下载 GitHub/Gitee 压缩包覆盖（校验文件头，防止保存到登录页） |

- 覆盖更新始终保留 `instance/`、`logs/`、`backups/`、`.venv/`、`.git/` 等运行数据，覆盖前自动备份到 `backups/auto_update_<时间戳>/`。
- 更新完成后由 `scripts/restart_helper.py` 等待旧进程退出再拉起服务，日志见 `logs/update_restart.log`。

### 8.2 网络加速（GitHub 无法直连时）

在「关于 → 网络与加速设置」中配置，保存在 `instance/update_config.json`：

| 配置 | 示例 | 说明 |
|------|------|------|
| 代理地址 | `http://172.16.17.190:7890` | 检查更新、git/dulwich 拉取、压缩包下载全部走代理 |
| GitHub 加速源 | `https://gh-proxy.com/` | 拼接为 `https://gh-proxy.com/https://github.com/...`，失败自动回退直连与 Gitee |

- 页面提供「测试连接 / 测试加速」按钮，可先验证再保存。
- 代理软件需开启「允许局域网连接」，且服务器能访问代理机端口。

### 8.3 NAS 首次启用在线更新

1. 将 `utils/updater.py`、`scripts/restart_helper.py`、`templates/about.html` 等文件同步到 NAS（部署包升级时可用整包覆盖）。
2. 确认 `git --version` 可用；否则在虚拟环境执行 `./.venv/bin/python -m pip install dulwich`。
3. `bash start.sh` 启动后，用管理员登录「关于」页，配置代理 / 加速源并测试。
4. 点击「检查更新 → 更新并重启」，观察进度与 `logs/update_restart.log`。

---

## 9. 数据备份与恢复

- **手动备份**：「数据备份管理」页可手动触发数据库备份。
- **自动备份**：`auto_backup_service.py` 支持按计划自动备份到网盘，备份策略在系统配置中调整。
- **更新前备份**：在线更新覆盖前会自动备份到 `backups/auto_update_<时间戳>/`。
- **恢复**：停止服务后，用备份的 `app.db` 替换 `instance/app.db`，再启动即可（替换前建议先备份当前库）。
- 建议：重要结构升级或批量操作前，先手动触发一次备份。

---

## 10. 生产部署（部署包）

```bash
python build_deploy_pkg.py            # 生成 dist/bom3_deploy.tar.gz
```

- 部署包仅收集运行必需文件（源码/模板/静态资源/迁移/配置），排除开发脚本、测试、缓存、日志、上传文件。
- 上传 `dist/bom3_deploy.tar.gz` 至目标机（如 NAS）解压，按 §3 安装依赖后用 `start.sh` / `start.bat` 启动。
- `dist/bom3_deploy/` 为解压目录形式，便于直接同步。

---

## 11. 常见故障排查

| 现象 | 原因与处理 |
|------|-----------|
| 启动报 `ModuleNotFoundError` | 依赖装错解释器。确认用同一解释器执行 `pip install -r requirements.txt` 并用同一解释器启动 |
| 拍照识别全字段「未识别」 | OCR 四件套未装到运行解释器。按 §3.4 在该解释器下重装并验证导入 |
| Linux 报 `libGL.so.1` / `libxcb.so.1` | 误装普通版 opencv。卸载后改装 `opencv-python-headless` |
| 端口被占用 | `start.bat` / `start.sh` 会自动清理；手动启动前先释放 5004 端口 |
| 忘记管理员密码 | 查看 `instance/admin_initial_password.txt`；或删除 `instance/app.db` 后重启重建（**会清空数据，慎用**） |
| 启动建号失败导致无法启动 | 检查 `instance/` 目录可写；建号提交失败已加回滚与日志，详见 `logs/` |
| 列表页打开慢 | 确认启动时 `schema_upgrade` 已建索引（日志含 `indexes: ok`）；大库首次预热较慢属正常 |
| 查看运行日志 | `logs/` 按天轮转；排障可设 `LOG_LEVEL=DEBUG` 环境变量 |

---

## 12. 相关文档

- [USER_GUIDE.md](USER_GUIDE.md) — 终端用户使用说明
- [../README.md](../README.md) — 目录结构与文件职责（开发者）
- [../env_example.txt](../env_example.txt) — 环境变量示例
