# -*- coding: utf-8 -*-
"""京信图纸下载：HTTP 抓取器（全局最小间隔限速 + 退避重试 + 停机响应）。

所有网络请求都必须经过 Fetcher，避免绕过限速导致目标站点 502/503。
"""
import logging
import time

import requests

# 触发重试的状态码（服务端限流/网关错误）
RETRY_STATUS = (429, 500, 502, 503, 504)


class RateLimiter:
    """最小间隔限流器：保证任意两次请求之间至少间隔 min_interval 秒。"""

    def __init__(self, min_interval):
        self.min_interval = min_interval
        self._last = 0.0

    def wait(self, stop_event=None):
        """按最小间隔休眠；分段检查停机信号，便于快速停止。"""
        gap = time.time() - self._last
        remain = self.min_interval - gap
        while remain > 0:
            if stop_event is not None and stop_event.is_set():
                return
            step = min(remain, 0.2)
            time.sleep(step)
            remain -= step
        self._last = time.time()


class Fetcher:
    """带限速、重试与停机响应的会话封装。"""

    def __init__(self, cfg, runtime, logger=None):
        self.cfg = cfg
        self.runtime = runtime
        self.logger = logger or logging.getLogger(__name__)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": cfg["USER_AGENT"]})
        self.limiter = RateLimiter(cfg["MIN_INTERVAL"])

    def request(self, method, url, **kwargs):
        """发起请求；遇限流状态码指数退避重试，全部失败或停机返回 None。"""
        kwargs.setdefault("timeout", self.cfg["TIMEOUT"])
        kwargs.setdefault("verify", self.cfg["VERIFY_TLS"])

        for attempt in range(1, self.cfg["RETRIES"] + 1):
            if self.runtime.should_stop():
                return None
            self.limiter.wait(self.runtime.stop_event)
            try:
                self.runtime.add_request()
                resp = self.session.request(method, url, **kwargs)
            except requests.exceptions.RequestException as e:
                self.logger.warning("请求异常(%s/%s): %s -> %s",
                                    attempt, self.cfg["RETRIES"], url, e)
                self._backoff(attempt, None)
                continue

            if resp.status_code in RETRY_STATUS:
                self.logger.warning("状态 %s(%s/%s)，退避重试: %s",
                                    resp.status_code, attempt, self.cfg["RETRIES"], url)
                self._backoff(attempt, resp)
                resp.close()
                continue

            return resp

        self.logger.error("重试耗尽，放弃: %s", url)
        return None

    def _backoff(self, attempt, resp):
        """指数退避；若响应带 Retry-After 则优先采用；期间响应停机。"""
        delay = min(self.cfg["BACKOFF_BASE"] * (2 ** (attempt - 1)),
                    self.cfg["BACKOFF_MAX"])
        if resp is not None:
            retry_after = resp.headers.get("Retry-After")
            if retry_after and str(retry_after).isdigit():
                delay = max(delay, int(retry_after))
        # 分段休眠以便快速停机
        while delay > 0 and not self.runtime.should_stop():
            step = min(delay, 0.2)
            time.sleep(step)
            delay -= step

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)

    def stream_get(self, url):
        """流式 GET，用于下载文件；已按限流重试，返回响应或 None。"""
        return self.request("GET", url, stream=True)

    def close(self):
        self.session.close()
