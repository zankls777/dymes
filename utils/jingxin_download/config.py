# -*- coding: utf-8 -*-
"""京信图纸下载：配置加载与持久化。

配置优先级：DEFAULTS -> instance/jingxin_download_config.json（若存在）。
与原程序 config.py 行为保持一致：仅白名单字段可被网页修改，
保存时按默认值类型做安全转换（bool/int/float/list）。
"""
import copy
import json
import os
import threading

# 配置落盘路径：与 bom3 其它服务保持一致，统一放 instance/ 下（.gitignore 已忽略）
_INSTANCE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'instance')
CONFIG_FILE = os.path.join(_INSTANCE_DIR, 'jingxin_download_config.json')

DEFAULTS = {
    # 目标站点与输出目录（默认值沿用原程序实测结论）
    "BASE_URL": "http://192.168.83.69:8081/",
    "OUTPUT_DIR": r"D:\EEE",

    # 限流参数：并发 >1 会立刻触发 503；串行间隔 0.5s 时稳定通过
    "MIN_INTERVAL": 0.5,
    "RETRIES": 4,
    "BACKOFF_BASE": 1.0,
    "BACKOFF_MAX": 30.0,
    "TIMEOUT": 30,

    # 运行保护：单次任务最长运行时长（秒），到点强制停止
    "MAX_RUNTIME": 4 * 60 * 60,

    # 抓取行为
    "SAME_HOST_ONLY": True,
    "VERIFY_TLS": True,

    # 下载模式：incr=增量(存在即跳过) / full=全量(大小校验补全)
    "DOWNLOAD_MODE": "incr",

    # 定时任务
    "SCHED_ENABLED": False,
    "SCHED_MODE": "daily",          # daily=每日定时 / interval=固定间隔
    "SCHED_START": "02:00",         # 每日启动时间 HH:MM
    "SCHED_STOP": "06:00",          # 每日停止时间 HH:MM
    "SCHED_INTERVAL_MIN": 60,       # 间隔模式：每 N 分钟跑一次
    "SCHED_DURATION_MIN": 30,       # 间隔模式：每次运行 N 分钟后自动停止

    # 原独立程序的 Web 控制台监听配置：整合后由 bom3 统一提供服务，
    # 字段保留仅为配置兼容（页面上不可见、不生效）
    "WEB_HOST": "0.0.0.0",
    "WEB_PORT": 8000,

    "USER_AGENT": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),

    # 需要下载的文件扩展名
    "FILE_EXTENSIONS": [
        ".zip", ".tar.gz", ".rar", ".7z",
        ".dwg", ".dwt", ".bak", ".rvt", ".rfa", ".skp",
        ".xlsx", ".xls", ".doc", ".docx", ".ppt", ".pptx",
        ".pdf", ".txt", ".csv", ".ods", ".odt",
        ".jpg", ".jpeg", ".png", ".gif",
    ],
}

# 允许网页编辑的字段（白名单，避免误改）
EDITABLE_KEYS = (
    "BASE_URL", "OUTPUT_DIR", "MIN_INTERVAL", "RETRIES", "BACKOFF_BASE",
    "BACKOFF_MAX", "TIMEOUT", "MAX_RUNTIME", "SAME_HOST_ONLY", "VERIFY_TLS",
    "DOWNLOAD_MODE", "SCHED_ENABLED", "SCHED_MODE", "SCHED_START", "SCHED_STOP",
    "SCHED_INTERVAL_MIN", "SCHED_DURATION_MIN",
    "USER_AGENT", "FILE_EXTENSIONS",
)

_cache = None
# 使用可重入锁：save_config 持锁期间会调用 load_config/reset_config，非重入锁会自锁死
_lock = threading.RLock()


def _coerce(key, value):
    """按默认值类型做安全转换，非法值回落默认值而不是抛错。"""
    ref = DEFAULTS.get(key)
    try:
        if isinstance(ref, bool):
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return bool(value)
        if isinstance(ref, int) and not isinstance(ref, bool):
            return int(float(value))
        if isinstance(ref, float):
            return float(value)
        if isinstance(ref, list):
            if isinstance(value, str):
                return [x.strip() for x in value.replace("，", ",").split(",") if x.strip()]
            return [str(x).strip() for x in value if str(x).strip()]
        return value
    except (TypeError, ValueError):
        return copy.deepcopy(ref)


def load_config(force=False):
    """读取配置：默认值叠加 instance 下的 JSON 文件，返回字典。

    force=False 时走模块级缓存，避免页面轮询反复读盘。
    """
    global _cache
    with _lock:
        if _cache is not None and not force:
            return _cache

        cfg = copy.deepcopy(DEFAULTS)
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                for k, v in (saved or {}).items():
                    if k in cfg:
                        cfg[k] = _coerce(k, v)
            except (ValueError, OSError):
                pass  # 配置损坏则回退默认
        _cache = cfg
        return cfg


def get_config_value(key, default=None):
    return load_config().get(key, default)


def save_config(new_values):
    """合并并持久化配置（仅白名单字段），返回保存后的完整配置。"""
    global _cache
    with _lock:
        cfg = load_config(force=True)
        for k, v in (new_values or {}).items():
            if k in EDITABLE_KEYS:
                cfg[k] = _coerce(k, v)
        os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_FILE)   # 先写临时文件再原子替换，避免半截配置
        _cache = cfg
        return copy.deepcopy(cfg)


def reset_config():
    """恢复默认：删除持久化文件并返回内置默认配置。

    供页面「恢复默认」使用。删除失败时回退为「不删文件、仅返回默认值」，
    避免接口直接抛错；此时磁盘上的旧配置仍在，下次保存会覆盖它。
    """
    global _cache
    with _lock:
        _cache = None
        try:
            if os.path.exists(CONFIG_FILE):
                os.remove(CONFIG_FILE)
        except OSError:
            pass
    return load_config(force=True)
