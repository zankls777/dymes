# -*- coding: utf-8 -*-
"""京信图纸下载：目录爬取与文件下载。

BFS 遍历目录页，识别并下载目标文件。支持两种下载模式：
    incr（增量）：本地已存在则跳过，只补新文件。
    full（全量）：对已存在文件用远端大小校验，不一致或不完整则重新下载。
通过 runtime 上报进度（含速度、字节）并响应停机信号。
"""
import logging
import os
import threading
import time
from collections import deque
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlparse

# 抓取明细记录器名：只写入网页日志缓冲，不输出到控制台。
WEB_LOG_NAME = "jingxin_download"

logger = logging.getLogger(WEB_LOG_NAME)


class _LinkCollector(HTMLParser):
    """用标准库解析页面中的 <a href>，替代 beautifulsoup4。

    生产环境是离线部署（pip --no-index + 本地 whl 目录），新增第三方依赖
    会导致现场缺包直接启动失败，故目录遍历只依赖 Python 标准库。
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "a":
            return
        for name, value in attrs:
            if name.lower() == "href" and value is not None:
                self.links.append(value)
                break


def extract_links(html):
    """返回页面内所有 <a href> 值列表（顺序与出现顺序一致）。"""
    parser = _LinkCollector()
    try:
        parser.feed(html)
        # HTMLParser 会缓存未闭合的开始标签而不发射；补一个 '>' 把尾部
        # 截断的标签（如 '<a href="/x.dwg"'）冲出来，做到畸形页面容错
        parser.feed('>')
        parser.close()
    except Exception:
        # 畸形 HTML 容错：返回已解析到的部分链接
        pass
    return parser.links


def is_target_file(url, extensions):
    """判断 URL 是否为需要下载的文件。"""
    path = urlparse(url).path.lower()
    return path.endswith(tuple(extensions))


def _sanitize(name):
    """过滤 Windows/Linux 非法字符，阻止路径穿越。"""
    for ch in '<>:"|?*\\/':
        name = name.replace(ch, "_")
    name = name.strip().strip(".")
    return name or "subfolder"


def _safe_local_name(url):
    """从 URL 解析出安全的本地文件名。

    原实现先取 basename 再 unquote，若 URL 含 %2F/%5C 编码的路径分隔符，
    解码后会形成 ../ 造成目录穿越；这里改为「先解码 → 再取 basename → 清洗」。
    """
    name = unquote(os.path.basename(urlparse(url).path))
    name = os.path.basename(name.replace("\\", "/"))
    name = _sanitize(name)
    if not name or name == "subfolder":
        return "unknown_file_%d" % int(time.time())
    return name


def _remote_size(fetcher, url):
    """探测远端文件大小；失败返回 None。"""
    resp = fetcher.request("HEAD", url)
    if resp is None:
        return None
    length = resp.headers.get("Content-Length")
    resp.close()
    try:
        return int(length) if length is not None else None
    except ValueError:
        return None


def _need_download(fetcher, url, local_path, mode, runtime, log):
    """判断是否需要下载该文件。返回 (是否下载, 是否跳过)。"""
    if not os.path.exists(local_path):
        return True, False

    if mode == "incr":
        log.info("已存在，跳过: %s", local_path)
        return False, True

    # 全量模式：校验大小
    local_size = os.path.getsize(local_path)
    remote_size = _remote_size(fetcher, url)
    if remote_size is not None and remote_size == local_size:
        log.info("大小一致，跳过: %s (%d 字节)", local_path, local_size)
        return False, True

    log.info("大小不一致，重新下载: %s (本地 %s / 远端 %s)",
             local_path, local_size, remote_size)
    return True, False


def download_file(fetcher, url, folder, runtime, log):
    """下载单个文件；存在则按模式判定跳过。支持流式统计与中途停机。"""
    os.makedirs(folder, exist_ok=True)

    local_path = os.path.join(folder, _safe_local_name(url))

    need, skipped = _need_download(fetcher, url, local_path, runtime.mode, runtime, log)
    if skipped:
        runtime.bump_skip()
        return local_path
    if not need:
        return local_path

    runtime.start_file(os.path.basename(local_path))
    resp = fetcher.stream_get(url)
    if resp is None:
        log.error("下载失败: %s", url)
        return None

    tmp_path = local_path + ".part"
    try:
        if resp.status_code >= 400:
            log.error("下载失败(%s): %s", resp.status_code, url)
            return None
        with open(tmp_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=65536):
                if runtime.should_stop():
                    log.warning("收到停止指令，中断下载: %s", local_path)
                    raise InterruptedError("stopped")
                if chunk:
                    f.write(chunk)
                    runtime.add_bytes(len(chunk))
        os.replace(tmp_path, local_path)  # 原子替换，避免半截文件
    except InterruptedError:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise
    except Exception as exc:
        # 单个文件写入失败（磁盘满/权限）不应中断整个目录遍历
        log.error("写入失败，跳过: %s (%s)", local_path, exc)
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        return None
    finally:
        resp.close()

    log.info("已下载: %s", local_path)
    return local_path


def crawl(fetcher, cfg, runtime, log=None):
    """BFS 遍历站点目录。返回 (访问页数, 下载文件数)。"""
    log = log or logger
    runtime.thread_name = threading.current_thread().name
    base_url = cfg["BASE_URL"]
    output_dir = cfg["OUTPUT_DIR"]
    netloc = urlparse(base_url).netloc
    deadline = time.time() + cfg["MAX_RUNTIME"]

    visited = set()
    queue = deque([(base_url, output_dir)])

    while queue:
        if runtime.should_stop():
            log.info("收到停止指令，结束抓取")
            break
        if time.time() > deadline:
            log.warning("达到最大运行时长，停止抓取")
            break

        page_url, folder = queue.popleft()
        if page_url in visited:
            continue
        visited.add(page_url)

        log.info("扫描目录: %s", page_url)
        resp = fetcher.get(page_url)
        if resp is None:
            continue
        if "text/html" not in resp.headers.get("Content-Type", "text/html"):
            resp.close()
            continue

        html = resp.text
        resp.close()
        runtime.bump_page(page_url)

        for href in extract_links(html):
            if runtime.should_stop():
                break
            if not href or href.strip() in ("", "/", "#"):
                continue

            full_url = urljoin(page_url, href)
            if cfg["SAME_HOST_ONLY"] and urlparse(full_url).netloc != netloc:
                continue

            if href.endswith("/"):
                # 目录：建本地子目录并继续 BFS
                sub = _sanitize(unquote(href.strip("/").split("/")[-1]) or "subfolder")
                queue.append((full_url, os.path.join(folder, sub)))
            elif is_target_file(href, cfg["FILE_EXTENSIONS"]):
                if download_file(fetcher, full_url, folder, runtime, log) is not None:
                    runtime.bump_file()

    return runtime.pages, runtime.files
