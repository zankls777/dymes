# -*- coding: utf-8 -*-
"""京信图纸下载：站点目录 BFS 抓取与图纸文件批量下载（整合进 bom3）。

原独立程序（scripts/hissmes_debug/京信图纸下载）的模块化迁移：
    - config.py        配置默认值 + instance/ 下 JSON 持久化
    - runtime_ctx.py   运行时状态：进度 / 速率 / 内存日志环形缓冲
    - fetcher.py       HTTP 会话封装：最小间隔限流 + 退避重试 + 停机响应
    - crawler.py       BFS 目录遍历、扩展名筛选、incr/full 两种下载模式
    - taskrunner.py    后台抓取线程（同一时刻仅一个任务）
    - scheduler.py     定时调度（每日定时 / 固定间隔）

对外统一暴露单例：CONFIG / RUNTIME / RUNNER / SCHEDULER
"""

from utils.jingxin_download.config import (  # noqa: F401
    DEFAULTS, EDITABLE_KEYS, load_config, save_config, get_config_value,
)
from utils.jingxin_download.runtime_ctx import RUNTIME  # noqa: F401
from utils.jingxin_download.taskrunner import RUNNER  # noqa: F401
from utils.jingxin_download.scheduler import SCHEDULER  # noqa: F401
