---
alwaysApply: true
description: 仓库目录整洁约定：测试脚本入 tests/，运维脚本入 scripts/，根目录只留核心模块
---

# 仓库目录整洁规则

## 根目录只放核心运行模块
允许放在根目录：`app.py`、`app_factory.py`、`config.py`、`db.py`、`routes*.py`、`*_service.py`、`*_engine.py`、`query_cache.py`、`build_deploy_pkg.py` 等启动/业务/构建主链路文件。
不得在根目录堆放测试、诊断、一次性修复、压测类脚本。

## 测试脚本统一放 tests/
- 命名 `test_*.py`，一个测试主题一个文件
- 文件开头自行把项目根目录加入 `sys.path`（`os.path.dirname(os.path.dirname(os.path.abspath(__file__)))`），保证 `python tests/xxx.py` 与 `python -m unittest tests.xxx` 均可运行
- 端到端（依赖运行中服务）的测试同样放 `tests/`，并在文件头注释运行前提

## 运维 / 数据修复 / 打包辅助放 scripts/
- 回填、迁移、清理、打包等一次性或运维脚本放 `scripts/`，不得留在根目录
- 脚本内的路径一律基于项目根目录推导，避免写死绝对路径

## 临时调试脚本
- 一次性排查脚本命名为 `_xxx.py` 放在根目录，执行完立即删除，不进入提交

## 新增文件
按类型/模块归入 `tests/`、`scripts/`、`utils/`、`models/`、`static/js/pages/` 等既有目录，禁止在根目录新增散落文件。
