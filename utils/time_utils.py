"""
统一时间处理工具 - UTC+8时区
"""
from datetime import datetime, timedelta, timezone
try:
    from zoneinfo import ZoneInfo  # Python 3.9+
except ImportError:
    try:
        from pytz import timezone as ZoneInfo  # fallback
    except ImportError:
        ZoneInfo = None


def get_utc8_time():
    """获取 UTC+8 时区的当前时间（无时区信息的 wall-clock 时间）。

    写入数据库的时间统一为 UTC+8 本地时刻，供前端直接展示。
    兜底路径不依赖服务器系统时区：若 ZoneInfo 不可用，则用 UTC 基准 +8 小时硬算，
    避免服务器时钟为 UTC 时退化成写入 UTC 却按 UTC+8 展示（慢 8 小时）。
    """
    try:
        if ZoneInfo is not None:
            return datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
    except Exception:
        pass
    # 兜底：直接以 UTC 为基准偏移 +8 小时，任何系统时区下结果都一致
    return (datetime.now(timezone.utc) + timedelta(hours=8)).replace(tzinfo=None)


def format_utc8_time(dt):
    """格式化UTC+8时间显示
    
    Args:
        dt (datetime): 时间对象
        
    Returns:
        str: 格式化后的时间字符串 'YYYY-MM-DD HH:mm:ss'
    """
    if not dt:
        return ''
    return dt.strftime('%Y-%m-%d %H:%M:%S')
