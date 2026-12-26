# -*- coding: utf-8 -*-
"""京信图纸下载：抓取任务管理（后台线程启停 + 状态查询）。

同一时刻仅允许一个抓取任务；日志缓冲挂在专用 logger 上，
抓取明细只进入页面日志，不污染 bom3 主日志。
"""
import logging
import threading

from utils.jingxin_download import config as cfg_mod
from utils.jingxin_download.crawler import WEB_LOG_NAME, crawl
from utils.jingxin_download.fetcher import Fetcher
from utils.jingxin_download.runtime_ctx import RUNTIME

# 任务启停等概要日志走 bom3 主日志
logger = logging.getLogger(__name__)


def task_logger():
    """返回抓取明细 logger，并确保内存日志缓冲已挂载（幂等）。"""
    log = logging.getLogger(WEB_LOG_NAME)
    if log.level == logging.NOTSET or log.level > logging.INFO:
        log.setLevel(logging.INFO)
    if RUNTIME.log_buffer not in log.handlers:
        RUNTIME.log_buffer.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(RUNTIME.log_buffer)
    log.propagate = False      # 明细不向 root 传播，避免主日志刷屏
    return log


class TaskRunner:
    """抓取任务的后台线程管理。"""

    def __init__(self, runtime=RUNTIME):
        self.runtime = runtime
        self._thread = None
        self._lock = threading.Lock()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, mode=None):
        """启动抓取。mode: incr/full，缺省用配置。已在运行时返回 (False, 提示)。"""
        with self._lock:
            if self.running:
                return False, "任务已在运行中"
            cfg = cfg_mod.load_config(force=True)
            mode = mode if mode in ("incr", "full") else cfg.get("DOWNLOAD_MODE", "incr")
            self.runtime.reset(mode=mode)
            task_logger()  # 确保缓冲已挂载
            mode_cn = "全量(校验补全)" if mode == "full" else "增量(跳过已存在)"
            logger.info("京信图纸下载：启动抓取任务 [%s]", mode_cn)
            task_logger().info("=== 启动抓取任务 [%s] ===", mode_cn)
            task_logger().info("目标: %s -> %s (间隔 %.2fs)",
                               cfg["BASE_URL"], cfg["OUTPUT_DIR"], cfg["MIN_INTERVAL"])
            self._thread = threading.Thread(
                target=self._run, args=(cfg,), name="jx-crawl-worker", daemon=True)
            self._thread.start()
            return True, "任务已启动（%s）" % mode_cn

    def stop(self):
        """请求停止。未运行时返回 (False, 提示)。"""
        if not self.running:
            return False, "当前没有运行中的任务"
        task_logger().info("=== 请求停止任务 ===")
        logger.info("京信图纸下载：请求停止抓取任务")
        self.runtime.request_stop()
        return True, "已发送停止指令"

    def _run(self, cfg):
        log = task_logger()
        fetcher = Fetcher(cfg, self.runtime, log)
        try:
            pages, files = crawl(fetcher, cfg, self.runtime, log)
            msg = "任务结束：扫描目录 %d 个，下载文件 %d 个（跳过 %d 个）" % (
                pages, files, self.runtime.skipped)
            log.info(msg)
            logger.info("京信图纸下载：%s", msg)
        except InterruptedError:
            # 用户主动停止属正常流程，不计为错误
            log.info("任务已按用户指令停止（未完成）")
        except Exception as e:  # 兜底，避免线程静默退出
            self.runtime.error = str(e)
            log.exception("任务异常退出: %s", e)
            logger.exception("京信图纸下载任务异常退出: %s", e)
        finally:
            fetcher.close()
            self.runtime.finish()


# 全局单例
RUNNER = TaskRunner()
