"""在线设备登记逻辑测试：去重、超时剔除、字段截断。

运行：python tests/test_online_devices.py
"""
import os
import sys
import time
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import utils.online_devices as od


class OnlineDevicesTestCase(unittest.TestCase):
    def setUp(self):
        with od._lock:
            od._devices.clear()

    def test_heartbeat_dedupes_by_device_id(self):
        od.heartbeat('dev-1', username='张三', ip='1.2.3.4', page='/')
        od.heartbeat('dev-1', username='张三', ip='1.2.3.4', page='/about')
        od.heartbeat('dev-2', username='李四', ip='5.6.7.8', page='/wire/scan')
        snap = od.snapshot()
        self.assertEqual(snap['count'], 2)
        # 同一设备只保留最新一次上报的页面
        dev1 = next(d for d in snap['devices'] if d['device_id'] == 'dev-1')
        self.assertEqual(dev1['page'], '/about')

    def test_empty_device_id_ignored(self):
        od.heartbeat('', username='x', ip='y', page='/')
        self.assertEqual(od.snapshot()['count'], 0)

    def test_expired_devices_removed(self):
        od.heartbeat('old', username='old', ip='1.1.1.1', page='/')
        with od._lock:
            od._devices['old']['last_seen'] = time.time() - 100
        od.heartbeat('fresh', username='fresh', ip='2.2.2.2', page='/')
        snap = od.snapshot()  # 默认 60s 超时
        self.assertEqual(snap['count'], 1)
        self.assertEqual(snap['devices'][0]['device_id'], 'fresh')

    def test_fields_truncated(self):
        od.heartbeat('d', username='u' * 500, ip='i' * 300, page='p' * 500)
        dev = od.snapshot()['devices'][0]
        self.assertLessEqual(len(dev['username']), 100)
        self.assertLessEqual(len(dev['ip']), 50)
        self.assertLessEqual(len(dev['page']), 200)


if __name__ == '__main__':
    unittest.main()
