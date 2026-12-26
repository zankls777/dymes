# -*- coding: utf-8 -*-
"""京信图纸下载：任务运行时上下文。

提供：
    - LogBuffer  内存环形日志缓冲，供前端按 id 增量轮询
    - RateMeter  滑动窗口速率计（下载字节 / 请求次数）
    - Runtime    停机信号、进度统计、状态快照

crawler / fetcher 通过 Runtime 上报进度并检查停机信号，
路由层通过它读取实时状态与日志。
"""
import collections
import logging
import threading
import time


class LogBuffer(logging.Handler):
    """内存环形日志缓冲，供前端轮询拉取增量。"""

    def __init__(self, capacity=2000):
        super().__init__()
        self.records = collections.deque(maxlen=capacity)
        self._lock = threading.Lock()
        self._seq = 0

    def emit(self, record):
        try:
            msg = self.format(record)
        except Exception:
            return
        with self._lock:
            self._seq += 1
            self.records.append({
                "id": self._seq,
                "time": time.strftime("%H:%M:%S", time.localtime(record.created)),
                "level": record.levelname,
                "msg": msg,
            })

    def since(self, last_id):
        """返回 id 大于 last_id 的日志。"""
        with self._lock:
            return [r for r in self.records if r["id"] > last_id]

    def clear(self):
        with self._lock:
            self.records.clear()


class RateMeter:
    """滑动窗口速率计：记录 (时间, 数值) 采样，按窗口计算每秒速率。"""

    def __init__(self, window=10.0):
        self.window = window
        self._points = collections.deque()

    def add(self, value):
        if value:
            self._points.append((time.time(), value))

    def rate(self):
        """返回窗口内平均速率（单位/秒）。

        分母取窗口内实际采样跨度（最早点到最晚点），而非到当前时刻，
        避免请求稀疏或下载期间无请求时空闲期拉低读数甚至恒为 0。
        """
        now = time.time()
        cutoff = now - self.window
        while self._points and self._points[0][0] < cutoff:
            self._points.popleft()
        if not self._points:
            return 0.0
        span = self._points[-1][0] - self._points[0][0]
        if span <= 0:
            span = min(self.window, now - self._points[0][0]) or self.window
        total = sum(v for _, v in self._points)
        return total / span if span > 0 else 0.0

    def reset(self):
        self._points.clear()


class Runtime:
    """抓取任务的可变运行时状态。"""

    def __init__(self):
        self.stop_event = threading.Event()
        self.log_buffer = LogBuffer()

        # 进度统计
        self.pages = 0
        self.files = 0
        self.skipped = 0
        self.running = False
        self.mode = "incr"          # incr=增量(跳过) / full=全量(校验补全)
        self.started_at = None
        self.finished_at = None
        self.last_activity = None
        self.current_item = ""
        self.error = ""
        self.thread_name = ""

        # 速率：下载字节 / 请求次数
        self.bytes_meter = RateMeter()
        self.req_meter = RateMeter()
        self.total_bytes = 0
        self.total_requests = 0
        self.cur_file_bytes = 0

        self._lock = threading.Lock()

    # --- 停机控制 ---
    def should_stop(self):
        return self.stop_event.is_set()

    def request_stop(self):
        self.stop_event.set()

    def reset(self, mode="incr"):
        self.stop_event.clear()
        self.pages = self.files = self.skipped = 0
        self.error = ""
        self.current_item = ""
        self.mode = mode
        self.started_at = time.time()
        self.finished_at = None
        self.last_activity = time.time()
        self.running = True
        self.thread_name = ""
        self.bytes_meter.reset()
        self.req_meter.reset()
        self.total_bytes = 0
        self.total_requests = 0
        self.cur_file_bytes = 0

    def finish(self):
        self.running = False
        self.finished_at = time.time()
        self.current_item = ""
        self.thread_name = ""

    # --- 进度上报 ---
    def bump_page(self, url):
        with self._lock:
            self.pages += 1
            self.current_item = "扫描: " + url
            self.last_activity = time.time()

    def bump_file(self):
        with self._lock:
            self.files += 1
            self.last_activity = time.time()

    def bump_skip(self):
        with self._lock:
            self.skipped += 1

    def set_item(self, text):
        self.current_item = text
        self.last_activity = time.time()

    def add_request(self):
        with self._lock:
            self.total_requests += 1
            self.req_meter.add(1)
            self.last_activity = time.time()

    def start_file(self, name):
        with self._lock:
            self.cur_file_bytes = 0
            self.current_item = "下载: " + name
            self.last_activity = time.time()

    def add_bytes(self, n):
        with self._lock:
            self.total_bytes += n
            self.cur_file_bytes += n
            self.bytes_meter.add(n)
            self.last_activity = time.time()

    def snapshot(self):
        """返回可 JSON 序列化的状态快照。"""
        elapsed = 0
        if self.started_at:
            end = self.finished_at or time.time()
            elapsed = round(end - self.started_at, 1)
        return {
            "running": self.running,
            "mode": self.mode,
            "pages": self.pages,
            "files": self.files,
            "skipped": self.skipped,
            "elapsed": elapsed,
            "idle": round(time.time() - self.last_activity, 1) if self.last_activity else 0,
            "current": self.current_item,
            "error": self.error,
            "thread": self.thread_name,
            "speed": round(self.bytes_meter.rate(), 1),        # 字节/秒
            "req_rate": round(self.req_meter.rate(), 2),       # 请求/秒
            "total_bytes": self.total_bytes,
            "cur_file_bytes": self.cur_file_bytes,
        }


# 全局单例
RUNTIME = Runtime()
