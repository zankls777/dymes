"""在线设备登记（进程内，无外部依赖）。

生产为 Waitress 单进程多线程，进程内存即可满足；模块级字典按设备 ID 去重，
心跳上报时惰性剔除超时设备，无需后台线程。若未来扩为多进程/多机，需迁移到
Redis 等共享存储。
"""
import threading
import time

# 超过该秒数未上报心跳即视为离线；略大于前端心跳间隔（20s）
ONLINE_TIMEOUT = 60
# 设备字段长度上限，防止异常超长输入
_MAX_LEN = 100

_devices = {}
_lock = threading.RLock()


def _text(value, limit=_MAX_LEN):
    """把上报字段安全截断为字符串。"""
    return str(value or '').strip()[:limit]


def heartbeat(device_id, username='', ip='', page=''):
    """登记或刷新一台设备的心跳。device_id 为空时忽略。"""
    key = _text(device_id, 128)
    if not key:
        return
    with _lock:
        _devices[key] = {
            'device_id': key,
            'username': _text(username),
            'ip': _text(ip, 50),
            'page': _text(page, 200),
            'last_seen': time.time(),
        }


def snapshot(timeout=ONLINE_TIMEOUT):
    """返回当前在线设备列表与数量（按最后活跃时间倒序）。

    超时判断用传入的 timeout，便于测试注入；上报与查询都会惰性剔除过期设备。
    """
    now = time.time()
    with _lock:
        expired = [k for k, v in _devices.items() if now - v['last_seen'] > timeout]
        for k in expired:
            del _devices[k]
        rows = []
        for v in _devices.values():
            rows.append({
                'device_id': v['device_id'],
                'username': v['username'],
                'ip': v['ip'],
                'page': v['page'],
                'last_seen': int(v['last_seen']),
            })
    rows.sort(key=lambda x: x['last_seen'], reverse=True)
    return {'count': len(rows), 'devices': rows}
