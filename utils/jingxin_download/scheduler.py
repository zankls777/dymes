# -*- coding: utf-8 -*-
"""京信图纸下载：定时调度（每日定时 + 固定间隔）。

后台守护线程每 20 秒检查一次，按配置触发：
  daily    : 到 SCHED_START 启动，到 SCHED_STOP 停止（每天各一次）。
  interval : 每 SCHED_INTERVAL_MIN 分钟启动，运行 SCHED_DURATION_MIN 分钟后停止。
页面保存配置后调用 reload() 使新参数即时生效。

与原程序 scheduler.py 完全一致；唯一差异是作为 bom3 内置服务随应用启动，
调度日志写入抓取明细缓冲，便于在页面上看到触发记录。
"""
import logging
import threading
import time

from utils.jingxin_download import config as cfg_mod
from utils.jingxin_download.taskrunner import RUNNER, task_logger

logger = logging.getLogger(__name__)

CHECK_INTERVAL = 20  # 检查周期（秒）


def _parse_hhmm(text):
    """解析 HH:MM 为当日分钟数；失败返回 None。"""
    try:
        h, m = str(text).strip().split(":")
        value = int(h) * 60 + int(m)
        if not (0 <= int(h) <= 23 and 0 <= int(m) <= 59):
            return None
        return value
    except (ValueError, AttributeError):
        return None


class Scheduler:
    """定时任务调度器。"""

    def __init__(self, runner=RUNNER):
        self.runner = runner
        self._thread = None
        self._lock = threading.Lock()
        self._next_interval_run = None   # 间隔模式：下次启动时间戳
        self._stop_at = None             # 间隔模式：本次自动停止时间戳
        self._last_daily = ""            # 记录已触发的日触发点，避免重复

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="jx-scheduler", daemon=True)
        self._thread.start()
        logger.info("京信图纸下载定时调度器已启动")

    def reload(self):
        """配置变更后重置内部计时状态。"""
        with self._lock:
            self._next_interval_run = None
            self._stop_at = None
            self._last_daily = ""
        try:
            task_logger().info("定时调度配置已重新载入")
        except Exception:
            pass

    def _loop(self):
        while True:
            try:
                self._tick()
            except Exception:
                logger.exception("京信图纸下载定时调度异常")
            time.sleep(CHECK_INTERVAL)

    def _tick(self):
        cfg = cfg_mod.load_config(force=True)
        if not cfg.get("SCHED_ENABLED"):
            # 关闭定时后清理计时状态，重新开启时可立即触发
            with self._lock:
                self._next_interval_run = None
                self._stop_at = None
                self._last_daily = ""
            return

        mode = cfg.get("SCHED_MODE", "daily")
        if mode == "daily":
            self._tick_daily(cfg)
        else:
            self._tick_interval(cfg)

    def _tick_daily(self, cfg):
        start_min = _parse_hhmm(cfg.get("SCHED_START", ""))
        stop_min = _parse_hhmm(cfg.get("SCHED_STOP", ""))
        now = time.localtime()
        cur = now.tm_hour * 60 + now.tm_min
        today = time.strftime("%Y-%m-%d")

        if start_min is not None and abs(cur - start_min) < 1:
            key = "start-" + today
            if self._last_daily != key and not self.runner.running:
                task_logger().info("定时触发：启动抓取（每日 %s）", cfg["SCHED_START"])
                self._last_daily = key
                self.runner.start()

        if stop_min is not None and abs(cur - stop_min) < 1:
            key = "stop-" + today
            if self._last_daily != key and self.runner.running:
                task_logger().info("定时触发：停止抓取（每日 %s）", cfg["SCHED_STOP"])
                self._last_daily = key
                self.runner.stop()

    def _tick_interval(self, cfg):
        now = time.time()
        interval = max(1, int(cfg.get("SCHED_INTERVAL_MIN", 60))) * 60
        duration = max(1, int(cfg.get("SCHED_DURATION_MIN", 30))) * 60

        with self._lock:
            if self._next_interval_run is None:
                self._next_interval_run = now
                task_logger().info("间隔调度：每 %d 分钟运行 %d 分钟",
                                   interval // 60, duration // 60)

            if not self.runner.running and now >= self._next_interval_run:
                task_logger().info("间隔触发：启动抓取")
                self.runner.start()
                self._stop_at = now + duration
                self._next_interval_run = now + interval

            if self.runner.running and self._stop_at and now >= self._stop_at:
                task_logger().info("间隔触发：运行时长到，停止抓取")
                self.runner.stop()
                self._stop_at = None
            elif not self.runner.running and self._stop_at:
                # 任务已自然结束（非本次到点停止）：清掉陈旧计时，
                # 否则下轮会在新任务刚启动时立即被判为超时
                self._stop_at = None

    def describe_plan(self, cfg=None):
        """生成定时计划的可读描述，供页面与状态快照展示。"""
        cfg = cfg or cfg_mod.load_config()
        if not cfg.get("SCHED_ENABLED"):
            return "未启用"
        if cfg.get("SCHED_MODE") == "daily":
            return "每日 %s 启动 / %s 停止" % (cfg.get("SCHED_START"), cfg.get("SCHED_STOP"))
        return "每 %s 分钟运行 %s 分钟" % (
            cfg.get("SCHED_INTERVAL_MIN"), cfg.get("SCHED_DURATION_MIN"))


# 全局单例
SCHEDULER = Scheduler()


def start_scheduler():
    """随 bom3 应用启动调度线程（幂等，重复调用只启动一次）。"""
    try:
        SCHEDULER.start()
    except Exception as exc:
        logger.warning("京信图纸下载调度线程启动失败: %s", exc)
