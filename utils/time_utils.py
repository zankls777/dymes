"""
统一时间处理工具 - UTC+8时区
"""
from datetime import datetime
try:
    from zoneinfo import ZoneInfo  # Python 3.9+
except ImportError:
    try:
        from pytz import timezone as ZoneInfo  # fallback
    except ImportError:
        ZoneInfo = None


def get_utc8_time():
    """获取UTC+8时区的当前时间（无时区信息，wall-clock时间）
    
    Returns:
        datetime: UTC+8时区的当前时间，无时区信息
    """
    try:
        if ZoneInfo is not None:
            # 使用ZoneInfo获取UTC+8时间
            return datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
    except Exception:
        pass
    # 降级方案：使用系统本地时间（假设系统时区已设置为UTC+8）
    return datetime.now()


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
