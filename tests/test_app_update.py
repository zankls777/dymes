# -*- coding: utf-8 -*-
"""App 在线更新接口测试（不依赖运行中的服务）。

覆盖：
1. utils/apk_version.py 能从真实 APK 的 AndroidManifest 二进制中解析版本号；
2. /api/app/version 返回正确 JSON（版本、大小、md5、下载地址）；
3. /api/app/download/<apk> 能完整下载安装包，非法文件名被拒绝；
4. /api/app/upload 的鉴权、后缀校验、规范命名与 version.json 落盘。

运行前提：存在任一已构建 APK（android_shell/dist/*.apk 或 updates/*.apk）。
用法：python tests/test_app_update.py
"""

import hashlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from flask import Blueprint, Flask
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


class AppApiTestBase(unittest.TestCase):
    """公共夹具：临时更新目录、独立 Flask 应用与登录态注入。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='bom3_update_')
        if SAMPLE_APK:
            self.apk_name = 'BOM3-PDA-test.apk'
            shutil.copy2(SAMPLE_APK, os.path.join(self.tmp, self.apk_name))
        app = Flask(__name__)
        app.config['APP_UPDATE_DIR'] = self.tmp
        app.config['SECRET_KEY'] = 'test-secret'
        # 用例不携带 CSRF token，关闭校验以聚焦业务逻辑
        app.config['WTF_CSRF_ENABLED'] = False
        # 管理页未登录时 url_for('main.login') 跳转，这里注册最小登录桩
        login_bp = Blueprint('main', __name__)

        @login_bp.route('/login')
        def login():
            return 'login'

        # App 发布管理已并入关于页，旧入口重定向需要 main.about 端点存在
        @login_bp.route('/about')
        def about():
            return 'about'

        app.register_blueprint(login_bp)
        app.register_blueprint(app_update_bp)
        self.app = app
        self.client = app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _login(self, admin=True):
        """注入登录态：admin=True 模拟管理员，False 模拟无系统权限的普通用户。"""
        with self.client.session_transaction() as sess:
            sess['user_id'] = 1
            sess['is_admin'] = admin

    def _apk_payload(self):
        """读取样本 APK 为字节流，供上传用例复用。"""
        with open(SAMPLE_APK, 'rb') as fh:
            return fh.read()


class AppUpdateApiTest(AppApiTestBase):
    """版本检测与下载接口。"""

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


class AppUploadTest(AppApiTestBase):
    """管理端 APK 上传接口与管理页鉴权。"""

    def test_upload_requires_login(self):
        resp = self.client.post('/api/app/upload')
        self.assertEqual(resp.status_code, 401)

    @unittest.skipIf(not SAMPLE_APK, '缺少已构建的 APK 样本')
    def test_upload_rejects_non_manager(self):
        self._login(admin=False)
        resp = self.client.post('/api/app/upload')
        self.assertEqual(resp.status_code, 403)

    @unittest.skipIf(not SAMPLE_APK, '缺少已构建的 APK 样本')
    def test_upload_rejects_non_apk(self):
        self._login()
        resp = self.client.post('/api/app/upload', data={
            'file': (io.BytesIO(b'not an apk'), 'readme.txt'),
        }, content_type='multipart/form-data')
        self.assertEqual(resp.status_code, 400)

    @unittest.skipIf(not SAMPLE_APK, '缺少已构建的 APK 样本')
    def test_upload_publishes_and_writes_meta(self):
        self._login()
        # 清掉 setUp 预置的样本，确保本次上传成为目录内最新版本
        os.remove(os.path.join(self.tmp, self.apk_name))
        version = read_apk_version(SAMPLE_APK)
        resp = self.client.post('/api/app/upload', data={
            'file': (io.BytesIO(self._apk_payload()), 'uploaded.apk'),
            'notes': '测试说明',
            'force': '1',
        }, content_type='multipart/form-data')
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data['success'])
        self.assertTrue(data['active'])
        # 落盘名按 APK 内版本号规范化
        expect_name = 'BOM3-PDA-%s.apk' % version['version_name']
        self.assertEqual(data['version']['file'], expect_name)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, expect_name)))

        # 上传后版本接口应立即返回新包与发布说明
        info = self.client.get('/api/app/version').get_json()
        self.assertTrue(info['success'])
        self.assertEqual(info['versionCode'], version['version_code'])
        self.assertEqual(info['notes'], '测试说明')
        self.assertTrue(info['force'])

    def test_manage_page_redirects_anonymous(self):
        resp = self.client.get('/app/update_manage')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login', resp.headers['Location'])

    def test_manage_page_redirects_admin_to_about(self):
        """旧入口对管理员直接跳转到关于页，App 发布区块已内嵌其中。"""
        self._login(admin=True)
        resp = self.client.get('/app/update_manage')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/about', resp.headers['Location'])


class AppSystemUpdateTest(AppApiTestBase):
    """系统在线更新接口：鉴权、检查结果与触发更新。

    更新能力全部来自 utils/updater.py，测试用 mock 替换，
    避免真实访问 GitHub/Gitee，也不触发后台线程与进程重启。
    """

    def test_status_requires_login(self):
        resp = self.client.get('/api/app/system/status')
        self.assertEqual(resp.status_code, 401)

    def test_status_rejects_non_manager(self):
        self._login(admin=False)
        resp = self.client.get('/api/app/system/status')
        self.assertEqual(resp.status_code, 403)

    def test_status_returns_system_and_task(self):
        self._login()
        system = {'mode': 'git', 'commit_short': 'abc1234'}
        task = {'running': False, 'stage': 'idle', 'percent': 0}
        with mock.patch('utils.updater.get_system_info', return_value=system), \
                mock.patch('utils.updater.get_update_status', return_value=task):
            resp = self.client.get('/api/app/system/status')
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(data['system']['commit_short'], 'abc1234')
        self.assertEqual(data['task']['stage'], 'idle')

    def test_check_reports_new_version(self):
        self._login()
        result = {'mode': 'git', 'update_available': True, 'behind': 2}
        with mock.patch('utils.updater.check_update', return_value=result):
            resp = self.client.post('/api/app/system/check')
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data['success'])
        self.assertTrue(data['result']['update_available'])
        self.assertEqual(data['result']['behind'], 2)

    def test_check_network_error_is_reported(self):
        self._login()
        with mock.patch('utils.updater.check_update',
                        side_effect=RuntimeError('GitHub 与 Gitee 均无法连接')):
            resp = self.client.post('/api/app/system/check')
        # 网络失败属于业务提示，接口仍返回 200 让前端直接展示错误
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertFalse(data['success'])
        self.assertIn('无法连接', data['error'])

    def test_update_starts_task_and_writes_log(self):
        self._login()
        task = {'running': True, 'stage': 'check', 'percent': 2}
        with mock.patch('utils.updater.start_update_async') as starter, \
                mock.patch('utils.updater.get_update_status', return_value=task), \
                mock.patch('routes_app_update._log_action') as logger:
            resp = self.client.post('/api/app/system/update')
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data['success'])
        self.assertTrue(data['task']['running'])
        starter.assert_called_once()
        # 更新必须留审计记录：类型 system_update，目标为 system
        logger.assert_called_once()
        args, kwargs = logger.call_args
        self.assertEqual(args[0], 'system_update')
        self.assertEqual(kwargs.get('target_type'), 'system')

    def test_update_conflict_returns_409(self):
        self._login()
        with mock.patch('utils.updater.start_update_async',
                        side_effect=RuntimeError('已有更新任务正在进行，请稍候')):
            resp = self.client.post('/api/app/system/update')
        self.assertEqual(resp.status_code, 409)
        data = resp.get_json()
        self.assertFalse(data['success'])
        self.assertIn('正在进行', data['error'])


class LatestAppInfoTest(AppApiTestBase):
    """首页 App 推荐卡数据源：get_latest_app_info 的返回值与降级行为。"""

    @unittest.skipIf(not SAMPLE_APK, '缺少已构建的 APK 样本')
    def test_returns_latest_apk_info(self):
        from routes_app_update import get_latest_app_info
        # 页面渲染阶段才有请求上下文，这里模拟首页请求
        with self.app.test_request_context('/'):
            info = get_latest_app_info()
        self.assertIsNotNone(info)
        # 下载地址必须是绝对 URL，手机扫码后才能直接下载
        self.assertTrue(info['download_url'].startswith('http'))
        self.assertIn('/api/app/download/', info['download_url'])
        self.assertTrue(info['version_name'])
        self.assertTrue(info['size_text'])
        self.assertTrue(info['mtime_text'])

    def test_returns_none_without_apk(self):
        from routes_app_update import get_latest_app_info
        # 清空更新目录，模拟尚未发布安装包的环境
        for name in os.listdir(self.tmp):
            if name.lower().endswith('.apk'):
                os.remove(os.path.join(self.tmp, name))
        with self.app.test_request_context('/'):
            self.assertIsNone(get_latest_app_info())


if __name__ == '__main__':
    unittest.main(verbosity=2)
