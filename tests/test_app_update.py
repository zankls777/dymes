# -*- coding: utf-8 -*-
"""App 在线更新接口测试（不依赖运行中的服务）。

覆盖：
1. utils/apk_version.py 能从真实 APK 的 AndroidManifest 二进制中解析版本号；
2. /api/app/version 返回正确 JSON（版本、大小、md5、下载地址）；
3. /api/app/download/<apk> 能完整下载安装包，非法文件名被拒绝。

运行前提：存在任一已构建 APK（android_shell/dist/*.apk 或 updates/*.apk）。
用法：python tests/test_app_update.py
"""

import hashlib
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from flask import Flask
from routes_app_update import app_update_bp
from utils.apk_version import read_apk_version


def _find_sample_apk():
    """在构建产物目录中找一个可用的 APK 作为测试样本。"""
    for folder in (os.path.join(ROOT, 'android_shell', 'dist'), os.path.join(ROOT, 'updates')):
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            if name.lower().endswith('.apk'):
                return os.path.join(folder, name)
    return None


SAMPLE_APK = _find_sample_apk()


class ApkVersionTest(unittest.TestCase):
    """二进制 AndroidManifest 解析。"""

    @unittest.skipIf(not SAMPLE_APK, '缺少已构建的 APK 样本')
    def test_read_version(self):
        info = read_apk_version(SAMPLE_APK)
        self.assertEqual(info['package'], 'com.bom3.shell')
        self.assertIsInstance(info['version_code'], int)
        self.assertGreater(info['version_code'], 0)
        self.assertTrue(info['version_name'])


class AppUpdateApiTest(unittest.TestCase):
    """版本检测与下载接口。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='bom3_update_')
        if SAMPLE_APK:
            self.apk_name = 'BOM3-PDA-test.apk'
            shutil.copy2(SAMPLE_APK, os.path.join(self.tmp, self.apk_name))
        app = Flask(__name__)
        app.config['APP_UPDATE_DIR'] = self.tmp
        app.register_blueprint(app_update_bp)
        self.client = app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    @unittest.skipIf(not SAMPLE_APK, '缺少已构建的 APK 样本')
    def test_version_endpoint(self):
        resp = self.client.get('/api/app/version')
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data['success'])
        self.assertGreater(data['versionCode'], 0)
        self.assertTrue(data['url'].startswith('/api/app/download/'))
        # md5 必须与磁盘文件一致，客户端依赖它校验下载完整性
        with open(SAMPLE_APK, 'rb') as f:
            expect = hashlib.md5(f.read()).hexdigest()
        self.assertEqual(data['md5'], expect)

    def test_version_endpoint_empty(self):
        # 目录内无 APK 时应返回 success=False 而非 500
        os.remove(os.path.join(self.tmp, self.apk_name))
        resp = self.client.get('/api/app/version')
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.get_json()['success'])

    @unittest.skipIf(not SAMPLE_APK, '缺少已构建的 APK 样本')
    def test_download(self):
        resp = self.client.get('/api/app/download/%s' % self.apk_name)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), os.path.getsize(SAMPLE_APK))

    def test_download_rejects_traversal(self):
        resp = self.client.get('/api/app/download/..%2Fapp.py')
        self.assertIn(resp.status_code, (400, 404))


if __name__ == '__main__':
    unittest.main(verbosity=2)
