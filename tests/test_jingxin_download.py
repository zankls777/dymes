# -*- coding: utf-8 -*-
"""资料自动下载(京信) 整合测试。

覆盖：
1) 核心逻辑：扩展名筛选 / BFS 目录遍历 / incr 增量跳过 / full 全量大小校验 /
   非法字符清洗与路径穿越防护 / 限流重试 / 停机中断 / 原子替换（无 .part 残留）；
2) 端到端：本地起一个真实 HTTP 站点，经 TaskRunner 走完整下载链路（含限速）；
3) 配置：默认值叠加、白名单外字段被忽略、类型安全转换；
4) 定时调度：daily 到点启动/停止、interval 启停，disabled 时不动作；
5) 权限：页面与全部接口仅系统管理员可用（普通用户、含 can_system_management
   的普通用户、未登录三种身份分别校验），侧边栏入口对普通用户不可见；
6) 接口行为：启动/停止/配置保存/日志增量/清空/导出。

运行：python tests/test_jingxin_download.py
"""

import functools
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'jingxin-test-only'
os.environ['BOM3_DISABLE_JX_SCHED'] = '1'

from werkzeug.security import generate_password_hash  # noqa: E402

from app_factory import create_app  # noqa: E402
from db import db  # noqa: E402
from models.user_info import UserInfo  # noqa: E402
from utils import rbac_service  # noqa: E402
from utils import sidebar_menu  # noqa: E402
from utils.jingxin_download import config as jx_config  # noqa: E402
from utils.jingxin_download import crawler  # noqa: E402
from utils.jingxin_download import scheduler as jx_scheduler  # noqa: E402
from utils.jingxin_download.fetcher import Fetcher, RateLimiter  # noqa: E402
from utils.jingxin_download.runtime_ctx import Runtime  # noqa: E402
from utils.jingxin_download.taskrunner import RUNNER, task_logger  # noqa: E402


# ---------------------------------------------------------------------------
# 测试用本地站点：模拟京信图纸服务器的目录索引页
# ---------------------------------------------------------------------------
SITE_FILES = {
    '/index.html': (
        b'<html><body>'
        b'<a href="/sub_a/">sub_a</a>'
        b'<a href="/drawing1.dwg">drawing1.dwg</a>'
        b'<a href="/readme.txt">readme.txt</a>'
        b'<a href="/skip.bin">skip.bin</a>'
        b'<a href="http://other-host.example/x.dwg">ext</a>'
        b'<a href="#">#</a>'
        b'</body></html>'
    ),
    '/sub_a/index.html': (
        b'<html><body>'
        b'<a href="/sub_a/spec.pdf">spec.pdf</a>'
        b'<a href="/sub_a/nested/">nested</a>'
        b'<a href="/">up</a>'
        b'</body></html>'
    ),
    '/sub_a/nested/index.html': b'<html><body><a href="/sub_a/nested/deep.xlsx">deep.xlsx</a></body></html>',
    '/drawing1.dwg': b'DWG-CONTENT-0001' * 16,
    '/readme.txt': b'hello jingxin\n',
    '/skip.bin': b'binary-not-target',
    '/sub_a/spec.pdf': b'%PDF-1.4 spec content',
    '/sub_a/nested/deep.xlsx': b'PK\x03\x04xlsx content',
}


class _SiteHandler(BaseHTTPRequestHandler):
    """极简静态站点：目录路径补 index.html，支持 HEAD（全量模式大小校验）。"""

    def log_message(self, fmt, *args):  # 静默访问日志
        pass

    def _resolve(self):
        path = self.path.split('?', 1)[0]
        if path.endswith('/'):
            path += 'index.html'
        return path

    def _send(self, body_only=False):
        path = self._resolve()
        body = SITE_FILES.get(path)
        if body is None:
            self.send_response(404)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        ctype = 'text/html; charset=utf-8' if path.endswith('.html') else 'application/octet-stream'
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        if not body_only:
            self.wfile.write(body)

    def do_GET(self):
        self._send(False)

    def do_HEAD(self):
        self._send(True)


def start_local_site():
    """启动本地站点，返回 (server, base_url)。"""
    server = ThreadingHTTPServer(('127.0.0.1', 0), _SiteHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, 'http://127.0.0.1:%d/' % server.server_address[1]


def wait_until(predicate, timeout=20.0, interval=0.05):
    """轮询等待条件成立，超时返回 False。"""
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(interval)
    return False


# ---------------------------------------------------------------------------
# 1) 核心逻辑：纯函数与小工具
# ---------------------------------------------------------------------------
class CrawlerUnitTestCase(unittest.TestCase):

    def test_is_target_file_matches_configured_extensions(self):
        exts = ['.dwg', '.pdf', '.xlsx']
        self.assertTrue(crawler.is_target_file('http://h/a.DWG', exts))
        self.assertTrue(crawler.is_target_file('http://h/a.pdf', exts))
        self.assertFalse(crawler.is_target_file('http://h/a.bin', exts))
        # 查询串不影响判定（只看 path）
        self.assertTrue(crawler.is_target_file('http://h/a.pdf?v=1', exts))

    def test_safe_local_name_blocks_path_traversal(self):
        """URL 编码的 ../ 与非法字符必须被清洗，不能逃出目标目录。"""
        name = crawler._safe_local_name('http://h/dir/%2e%2e%2fevil.dwg')
        self.assertNotIn('/', name)
        self.assertNotIn('\\', name)
        self.assertNotIn('..', name)

        self.assertEqual(crawler._safe_local_name('http://h/a/b%20c.dwg'), 'b c.dwg')
        self.assertNotIn(':', crawler._safe_local_name('http://h/bad:name?.dwg'))
        # 空名兜底为 unknown_file_*
        self.assertTrue(crawler._safe_local_name('http://h/').startswith('unknown_file_'))

    def test_extract_links_standard_library_parser(self):
        """目录遍历只依赖标准库：解析 <a href> 且不引入第三方包。"""
        html = (
            '<html><body>'
            '<a href="/sub/">sub</a>'
            '<a class="x" HREF="/a.DWG">a</a>'
            '<a href="/b.pdf?v=1&amp;x=2">b</a>'
            '<a name="no-href">no</a>'
            '</body></html>'
        )
        self.assertEqual(crawler.extract_links(html),
                         ['/sub/', '/a.DWG', '/b.pdf?v=1&x=2'])
        # 空页面与畸形 HTML 不抛异常
        self.assertEqual(crawler.extract_links(''), [])
        self.assertEqual(crawler.extract_links('<a href="/ok.dwg"'), ['/ok.dwg'])

    def test_no_third_party_html_dependency(self):
        """爬虫模块不得依赖 beautifulsoup4（生产离线环境无该 wheel）。"""
        import ast
        with open(crawler.__file__, 'r', encoding='utf-8') as f:
            tree = ast.parse(f.read())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name.split('.')[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertNotIn('bs4', imported, '生产离线环境无 beautifulsoup4 wheel')
        self.assertIn('html', imported, '应使用标准库 html.parser 解析目录页')

    def test_sanitize_dirname(self):
        self.assertEqual(crawler._sanitize('a<b>c:d"e|f?g*h'), 'a_b_c_d_e_f_g_h')
        self.assertEqual(crawler._sanitize('...'), 'subfolder')
        self.assertEqual(crawler._sanitize('a/b'), 'a_b')

    def test_rate_limiter_enforces_min_interval(self):
        limiter = RateLimiter(0.2)
        limiter.wait()
        start = time.time()
        limiter.wait()
        self.assertGreaterEqual(time.time() - start, 0.15)

    def test_rate_limiter_aborts_on_stop_event(self):
        """停机信号可使限流等待立即返回，避免停止被拖慢。"""
        limiter = RateLimiter(5.0)
        limiter.wait()
        ev = threading.Event()
        ev.set()
        start = time.time()
        limiter.wait(ev)
        self.assertLess(time.time() - start, 1.0)


# ---------------------------------------------------------------------------
# 2) 端到端：真实 HTTP 站点 -> Fetcher -> crawl -> TaskRunner
# ---------------------------------------------------------------------------
class EndToEndCrawlTestCase(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.server, cls.base_url = start_local_site()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='jx_test_')
        self.runtime = Runtime()
        self.cfg = dict(jx_config.DEFAULTS)
        self.cfg.update({
            'BASE_URL': self.base_url,
            'OUTPUT_DIR': self.tmp,
            'MIN_INTERVAL': 0.0,      # 本地测试关闭限速间隔
            'RETRIES': 2,
            'BACKOFF_BASE': 0.01,
            'BACKOFF_MAX': 0.05,
            'TIMEOUT': 5,
            'MAX_RUNTIME': 60,
            'SAME_HOST_ONLY': True,
            'VERIFY_TLS': False,
            'FILE_EXTENSIONS': ['.dwg', '.txt', '.pdf', '.xlsx'],
        })
        self.runtime.reset(mode='incr')

    def _crawl(self, cfg=None):
        cfg = cfg or self.cfg
        log = task_logger()
        fetcher = Fetcher(cfg, self.runtime, log)
        try:
            return crawler.crawl(fetcher, cfg, self.runtime, log)
        finally:
            fetcher.close()

    def test_bfs_downloads_all_targets_and_skips_others(self):
        pages, files = self._crawl()
        # 3 个目录页：/ , /sub_a/ , /sub_a/nested/
        self.assertEqual(pages, 3)
        # 4 个目标文件：drawing1.dwg, readme.txt, spec.pdf, deep.xlsx
        self.assertEqual(files, 4)
        produced = set()
        for root, _dirs, names in os.walk(self.tmp):
            for n in names:
                produced.add(os.path.relpath(os.path.join(root, n), self.tmp).replace('\\', '/'))
        self.assertEqual(produced, {
            'drawing1.dwg', 'readme.txt',
            'sub_a/spec.pdf', 'sub_a/nested/deep.xlsx',
        })
        # 内容完整写入且无 .part 残留（原子替换生效）
        with open(os.path.join(self.tmp, 'drawing1.dwg'), 'rb') as f:
            self.assertEqual(f.read(), SITE_FILES['/drawing1.dwg'])
        self.assertFalse([p for p in produced if p.endswith('.part')])
        # 快照字段齐备
        snap = self.runtime.snapshot()
        self.assertEqual(snap['mode'], 'incr')
        self.assertGreater(snap['total_bytes'], 0)
        self.assertGreater(self.runtime.total_requests, 0)

    def test_incremental_mode_skips_existing(self):
        self._crawl()
        self.runtime.reset(mode='incr')
        pages, files = self._crawl()
        self.assertEqual(pages, 3)
        self.assertEqual(self.runtime.files, 4)
        self.assertEqual(self.runtime.skipped, 4, '已存在文件应全部跳过')
        self.assertEqual(self.runtime.total_bytes, 0, '增量模式不应重复下载字节')

    def test_full_mode_redownloads_when_size_differs(self):
        self._crawl()
        # 破坏一个本地文件，使其大小与远端不一致
        broken = os.path.join(self.tmp, 'readme.txt')
        with open(broken, 'wb') as f:
            f.write(b'truncated')
        self.runtime.reset(mode='full')
        self._crawl()
        self.assertEqual(self.runtime.skipped, 3, '三个大小一致的文件应跳过')
        with open(broken, 'rb') as f:
            self.assertEqual(f.read(), SITE_FILES['/readme.txt'], '大小不一致的文件应被重新下载')

    def test_stop_signal_interrupts_crawl(self):
        """下载中途收到停止指令：保留 .part 清理、任务尽快结束。"""
        self.runtime.reset(mode='incr')
        stop_flag = {'hit': False}

        original = crawler.download_file

        def stop_after_first(fetcher, url, folder, runtime, log):
            result = original(fetcher, url, folder, runtime, log)
            if not stop_flag['hit']:
                stop_flag['hit'] = True
                runtime.request_stop()
            return result

        with mock.patch.object(crawler, 'download_file', side_effect=stop_after_first):
            self._crawl()
        self.assertTrue(self.runtime.should_stop())
        # 提前停止后不应下载完全部 4 个文件
        downloaded = sum(len(n) for _r, _d, n in os.walk(self.tmp))
        self.assertLess(downloaded, 4)

    def test_same_host_only_excludes_external_links(self):
        """SAME_HOST_ONLY=True 时不跟随外域链接（外域文件不应落入本地）。"""
        cfg = dict(self.cfg)
        cfg['SAME_HOST_ONLY'] = True
        self._crawl(cfg)
        self.assertFalse(downloaded_external(self.tmp))

    def test_retry_backoff_on_503_then_success(self):
        """服务端 503 触发退避重试，重试成功则照常返回响应。"""
        cfg = dict(self.cfg, RETRIES=3, BACKOFF_BASE=0.01)
        fetcher = Fetcher(cfg, self.runtime, task_logger())
        calls = {'n': 0}

        class _Resp:
            status_code = 200
            headers = {'Content-Type': 'text/html'}

            def close(self):
                pass

        def fake_request(method, url, **kwargs):
            calls['n'] += 1
            resp = _Resp()
            if calls['n'] < 3:
                resp.status_code = 503
            return resp

        with mock.patch.object(fetcher.session, 'request', side_effect=fake_request):
            resp = fetcher.get('http://127.0.0.1/x')
        fetcher.close()
        self.assertIsNotNone(resp)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(calls['n'], 3, '应重试到第 3 次成功')

    def test_retry_exhausted_returns_none(self):
        """重试耗尽返回 None，不抛异常。"""
        cfg = dict(self.cfg, RETRIES=2, BACKOFF_BASE=0.01)
        fetcher = Fetcher(cfg, self.runtime, task_logger())

        class _Resp:
            status_code = 503
            headers = {}

            def close(self):
                pass

        with mock.patch.object(fetcher.session, 'request', return_value=_Resp()):
            self.assertIsNone(fetcher.request('GET', 'http://127.0.0.1/x'))
        fetcher.close()

    def test_taskrunner_full_lifecycle(self):
        """TaskRunner：启动 -> 真实抓取 -> 自动结束；重复启动被拒。"""
        with mock.patch.object(jx_config, 'load_config', return_value=dict(self.cfg)):
            ok, msg = RUNNER.start(mode='incr')
            self.assertTrue(ok, msg)
            ok2, msg2 = RUNNER.start(mode='incr')
            self.assertFalse(ok2)
            self.assertIn('已在运行', msg2)
            self.assertTrue(wait_until(lambda: not RUNNER.running, timeout=20),
                            '抓取任务应在超时前结束')
        snap = RUNNER.runtime.snapshot()
        self.assertFalse(snap['running'])
        self.assertEqual(RUNNER.runtime.files, 4)
        self.assertFalse(RUNNER.runtime.error)
        # 结束状态下 stop 返回提示而非异常
        ok3, msg3 = RUNNER.stop()
        self.assertFalse(ok3)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)


def downloaded_external(root):
    """辅助：检查目录内是否出现外域下载痕迹（测试占位）。"""
    for _r, _d, names in os.walk(root):
        for n in names:
            if 'x.dwg' == n:
                return True
    return False


# ---------------------------------------------------------------------------
# 3) 配置
# ---------------------------------------------------------------------------
class ConfigTestCase(unittest.TestCase):

    def setUp(self):
        self._backup = jx_config.CONFIG_FILE
        self._tmpdir = tempfile.mkdtemp(prefix='jx_cfg_')
        jx_config.CONFIG_FILE = os.path.join(self._tmpdir, 'jx.json')
        jx_config._cache = None

    def tearDown(self):
        jx_config.CONFIG_FILE = self._backup
        jx_config._cache = None
        import shutil
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def test_defaults_and_persistence(self):
        cfg = jx_config.load_config(force=True)
        self.assertEqual(cfg['DOWNLOAD_MODE'], 'incr')
        self.assertEqual(cfg['MIN_INTERVAL'], 0.5)
        self.assertTrue(cfg['SAME_HOST_ONLY'])

        saved = jx_config.save_config({
            'BASE_URL': 'http://example.com/',
            'MIN_INTERVAL': '1.5',
            'RETRIES': '6',
            'SAME_HOST_ONLY': 'false',
            'FILE_EXTENSIONS': '.dwg, .pdf ,.xlsx',
            'UNKNOWN_KEY': 'ignored',
            'WEB_PORT': 9999,          # 非白名单：应被忽略
        })
        self.assertEqual(saved['BASE_URL'], 'http://example.com/')
        self.assertEqual(saved['MIN_INTERVAL'], 1.5)
        self.assertEqual(saved['RETRIES'], 6)
        self.assertFalse(saved['SAME_HOST_ONLY'])
        self.assertEqual(saved['FILE_EXTENSIONS'], ['.dwg', '.pdf', '.xlsx'])
        self.assertNotIn('UNKNOWN_KEY', saved)
        self.assertEqual(saved['WEB_PORT'], 8000, '非白名单字段不应被修改')

        # 落盘后可重新读回（清缓存）
        jx_config._cache = None
        again = jx_config.load_config(force=True)
        self.assertEqual(again['BASE_URL'], 'http://example.com/')
        self.assertEqual(again['FILE_EXTENSIONS'], ['.dwg', '.pdf', '.xlsx'])

    def test_invalid_typed_values_fall_back_to_default(self):
        cfg = jx_config.save_config({'RETRIES': 'not-a-number', 'MIN_INTERVAL': None})
        self.assertEqual(cfg['RETRIES'], jx_config.DEFAULTS['RETRIES'])
        self.assertEqual(cfg['MIN_INTERVAL'], jx_config.DEFAULTS['MIN_INTERVAL'])

    def test_corrupted_file_falls_back_to_defaults(self):
        with open(jx_config.CONFIG_FILE, 'w', encoding='utf-8') as f:
            f.write('{not json')
        cfg = jx_config.load_config(force=True)
        self.assertEqual(cfg['BASE_URL'], jx_config.DEFAULTS['BASE_URL'])


# ---------------------------------------------------------------------------
# 4) 定时调度
# ---------------------------------------------------------------------------
class SchedulerTestCase(unittest.TestCase):

    def setUp(self):
        self._backup = jx_config.CONFIG_FILE
        self._tmpdir = tempfile.mkdtemp(prefix='jx_sched_')
        jx_config.CONFIG_FILE = os.path.join(self._tmpdir, 'jx.json')
        jx_config._cache = None

        self.runner = mock.MagicMock()
        self.runner.running = False
        self.sched = jx_scheduler.Scheduler(runner=self.runner)

    def tearDown(self):
        jx_config.CONFIG_FILE = self._backup
        jx_config._cache = None
        import shutil
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def _write_cfg(self, **kw):
        jx_config.save_config(kw)

    def test_disabled_does_nothing(self):
        self._write_cfg(SCHED_ENABLED=False)
        self.sched._tick()
        self.runner.start.assert_not_called()

    def test_daily_triggers_start_and_stop_once(self):
        now = time.localtime()
        hhmm = time.strftime('%H:%M', now)
        self._write_cfg(SCHED_ENABLED=True, SCHED_MODE='daily',
                        SCHED_START=hhmm, SCHED_STOP=hhmm)
        # 启动触发
        self.sched._tick()
        self.runner.start.assert_called_once()
        # 同一分钟重复 tick 不重复触发
        self.sched._tick()
        self.runner.start.assert_called_once()

    def test_daily_stop_triggers_when_running(self):
        now = time.localtime()
        hhmm = time.strftime('%H:%M', now)
        self._write_cfg(SCHED_ENABLED=True, SCHED_MODE='daily',
                        SCHED_START='00:00', SCHED_STOP=hhmm)
        self.runner.running = True
        self.sched._tick()
        self.runner.stop.assert_called_once()

    def test_interval_starts_immediately_then_stops_after_duration(self):
        self._write_cfg(SCHED_ENABLED=True, SCHED_MODE='interval',
                        SCHED_INTERVAL_MIN=10, SCHED_DURATION_MIN=1)
        self.sched._tick()
        self.runner.start.assert_called_once()
        self.sched._stop_at = time.time() - 1   # 模拟运行时长已到
        self.runner.running = True
        self.sched._tick()
        self.runner.stop.assert_called_once()

    def test_reload_resets_timer_state(self):
        self.sched._last_daily = 'start-x'
        self.sched._next_interval_run = 123
        self.sched.reload()
        self.assertEqual(self.sched._last_daily, '')
        self.assertIsNone(self.sched._next_interval_run)

    def test_describe_plan(self):
        self.assertEqual(self.sched.describe_plan({'SCHED_ENABLED': False}), '未启用')
        self.assertEqual(
            self.sched.describe_plan({'SCHED_ENABLED': True, 'SCHED_MODE': 'daily',
                                      'SCHED_START': '02:00', 'SCHED_STOP': '06:00'}),
            '每日 02:00 启动 / 06:00 停止')
        self.assertEqual(
            self.sched.describe_plan({'SCHED_ENABLED': True, 'SCHED_MODE': 'interval',
                                      'SCHED_INTERVAL_MIN': 60, 'SCHED_DURATION_MIN': 30}),
            '每 60 分钟运行 30 分钟')

    def test_parse_hhmm_rejects_bad_values(self):
        self.assertEqual(jx_scheduler._parse_hhmm('02:30'), 150)
        self.assertIsNone(jx_scheduler._parse_hhmm('25:00'))
        self.assertIsNone(jx_scheduler._parse_hhmm('abc'))
        self.assertIsNone(jx_scheduler._parse_hhmm(None))


# ---------------------------------------------------------------------------
# 5) 权限与接口（Flask 测试客户端）
# ---------------------------------------------------------------------------
class JingxinRoutesTestCase(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        rbac_service.invalidate_user_permission_cache(None)

        self.admin = self._add_user('jx_admin', is_admin=True)
        self.normal = self._add_user('jx_normal', is_admin=False)
        # 普通用户但拥有系统管理权限：仍不得访问京信下载（严格仅管理员）
        self.sys_mgr = self._add_user('jx_sysmgr', is_admin=False)
        ok, msg = rbac_service.sync_overrides_from_selected(
            self.sys_mgr.id, {'can_system_management', 'can_ops_task', 'can_menu_management'})
        self.assertTrue(ok, msg)

        self.admin_client = self._client_for(self.admin)
        self.normal_client = self._client_for(self.normal)
        self.sysmgr_client = self._client_for(self.sys_mgr)
        self.anon_client = self.app.test_client()

        # 测试隔离：配置落到临时文件、日志缓冲独立
        self._cfg_backup = jx_config.CONFIG_FILE
        self._tmpdir = tempfile.mkdtemp(prefix='jx_route_')
        jx_config.CONFIG_FILE = os.path.join(self._tmpdir, 'jx.json')
        jx_config._cache = None
        RUNNER.runtime.log_buffer.clear()
        RUNNER.runtime.reset(mode='incr')
        RUNNER.runtime.finish()

    def tearDown(self):
        jx_config.CONFIG_FILE = self._cfg_backup
        jx_config._cache = None
        import shutil
        shutil.rmtree(self._tmpdir, ignore_errors=True)
        db.session.remove()
        self.ctx.pop()

    def _add_user(self, username, is_admin):
        user = UserInfo(username=username, password=generate_password_hash('x'),
                        is_admin=is_admin, is_active=True)
        db.session.add(user)
        db.session.commit()
        return user

    def _client_for(self, user):
        client = self.app.test_client()
        with client.session_transaction() as s:
            s['user_id'] = user.id
            s['_user_id'] = str(user.id)
            s['username'] = user.username
            s['is_admin'] = bool(user.is_admin)
        return client

    # ---------- 页面访问控制 ----------
    def test_page_only_admin(self):
        self.assertEqual(self.admin_client.get('/jingxin_download').status_code, 200)
        self.assertEqual(self.normal_client.get('/jingxin_download').status_code, 403)
        self.assertEqual(self.sysmgr_client.get('/jingxin_download').status_code, 403,
                         '拥有系统管理权限的普通用户也不得访问')
        resp = self.anon_client.get('/jingxin_download')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login', resp.headers.get('Location', ''))
        # 带尾斜杠别名同样受限
        self.assertEqual(self.normal_client.get('/jingxin_download/').status_code, 403)

    # ---------- 接口访问控制 ----------
    def test_all_apis_require_admin(self):
        get_apis = ['/jingxin_download/api/status', '/jingxin_download/api/logs',
                    '/jingxin_download/api/logs/export', '/jingxin_download/api/config']
        for path in get_apis:
            self.assertEqual(self.admin_client.get(path).status_code, 200, path)
            self.assertEqual(self.normal_client.get(path).status_code, 403, path)
            self.assertEqual(self.sysmgr_client.get(path).status_code, 403, path)
            self.assertEqual(self.anon_client.get(path).status_code, 401, path)

        post_apis = ['/jingxin_download/api/config', '/jingxin_download/api/start',
                     '/jingxin_download/api/stop', '/jingxin_download/api/logs/clear']
        for path in post_apis:
            self.assertEqual(self.normal_client.post(path, json={}).status_code, 403, path)
            self.assertEqual(self.sysmgr_client.post(path, json={}).status_code, 403, path)
            self.assertEqual(self.anon_client.post(path, json={}).status_code, 401, path)

    def test_admin_can_start_and_stop_task(self):
        """管理员可启动与停止抓取（外部网络动作被 mock）。"""
        tmp_out = os.path.join(self._tmpdir, 'out')
        self.admin_client.post('/jingxin_download/api/config', json={
            'BASE_URL': 'http://127.0.0.1:1/', 'OUTPUT_DIR': tmp_out,
            'MIN_INTERVAL': 0.0, 'MAX_RUNTIME': 5, 'RETRIES': 1, 'TIMEOUT': 1,
        })
        with mock.patch.object(RUNNER, 'start', return_value=(True, '任务已启动（增量)')) as m_start:
            resp = self.admin_client.post('/jingxin_download/api/start', json={'mode': 'incr'})
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.get_json()['success'])
            self.assertEqual(m_start.call_args[1].get('mode'), 'incr')

        with mock.patch.object(RUNNER, 'stop', return_value=(True, '已发送停止指令')):
            resp = self.admin_client.post('/jingxin_download/api/stop')
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.get_json()['success'])

    def test_start_rejected_when_already_running(self):
        """并发触发被拒（409），不产生第二个任务。"""
        with mock.patch.object(RUNNER, 'start', return_value=(False, '任务已在运行中')):
            resp = self.admin_client.post('/jingxin_download/api/start', json={})
        self.assertEqual(resp.status_code, 409)
        self.assertFalse(resp.get_json()['success'])

    def test_config_roundtrip_and_whitelist(self):
        resp = self.admin_client.post('/jingxin_download/api/config', json={
            'BASE_URL': 'http://10.0.0.1:8081/',
            'OUTPUT_DIR': '/tmp/jx_out',
            'MIN_INTERVAL': '1.2',
            'FILE_EXTENSIONS': '.dwg,.pdf',
            'SCHED_ENABLED': True,
            'SCHED_MODE': 'interval',
            'SCHED_INTERVAL_MIN': 15,
            'SCHED_DURATION_MIN': 5,
            'HACK_KEY': 'x',
        })
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertTrue(body['success'])
        cfg = body['config']
        self.assertEqual(cfg['BASE_URL'], 'http://10.0.0.1:8081/')
        self.assertEqual(cfg['MIN_INTERVAL'], 1.2)
        self.assertEqual(cfg['FILE_EXTENSIONS'], ['.dwg', '.pdf'])
        self.assertTrue(cfg['SCHED_ENABLED'])
        self.assertEqual(cfg['SCHED_INTERVAL_MIN'], 15)
        self.assertNotIn('HACK_KEY', cfg)

        got = self.admin_client.get('/jingxin_download/api/config').get_json()
        self.assertEqual(got['BASE_URL'], 'http://10.0.0.1:8081/')
        self.assertEqual(got['SCHED_MODE'], 'interval')

        status = self.admin_client.get('/jingxin_download/api/status').get_json()
        self.assertEqual(status['sched_plan'], '每 15 分钟运行 5 分钟')
        self.assertEqual(status['base_url'], 'http://10.0.0.1:8081/')

    def test_logs_increment_clear_export(self):
        task_logger().info('测试日志 A')
        task_logger().info('测试日志 B')
        res = self.admin_client.get('/jingxin_download/api/logs?since=0').get_json()
        self.assertTrue(res['success'])
        self.assertGreaterEqual(len(res['items']), 2)
        last = res['last']
        self.assertGreater(last, 0)

        # 增量：since=last 应无新条目
        res2 = self.admin_client.get('/jingxin_download/api/logs?since=%d' % last).get_json()
        self.assertEqual(res2['items'], [])
        self.assertEqual(res2['last'], last)

        # 非法 since 不报错
        self.assertEqual(self.admin_client.get('/jingxin_download/api/logs?since=abc').status_code, 200)

        # 导出
        exp = self.admin_client.get('/jingxin_download/api/logs/export')
        self.assertEqual(exp.status_code, 200)
        self.assertIn('测试日志 A', exp.get_data(as_text=True))
        self.assertIn('attachment', exp.headers.get('Content-Disposition', ''))

        # 清空
        self.admin_client.post('/jingxin_download/api/logs/clear')
        res3 = self.admin_client.get('/jingxin_download/api/logs?since=0').get_json()
        self.assertEqual(res3['items'], [])

    def test_full_chain_via_api_with_real_site(self):
        """接口级全流程：保存配置 -> 启动任务 -> 真实抓取 -> 状态/日志可读 -> 自动结束。

        用本地 HTTP 站点代替京信服务器，验证前端实际调用的接口链路完全打通。
        """
        server, base_url = start_local_site()
        out_dir = os.path.join(self._tmpdir, 'chain_out')
        try:
            saved = self.admin_client.post('/jingxin_download/api/config', json={
                'BASE_URL': base_url, 'OUTPUT_DIR': out_dir,
                'MIN_INTERVAL': 0.0, 'RETRIES': 2, 'BACKOFF_BASE': 0.01,
                'BACKOFF_MAX': 0.05, 'TIMEOUT': 5, 'MAX_RUNTIME': 30,
                'FILE_EXTENSIONS': '.dwg,.txt,.pdf,.xlsx',
            }).get_json()
            self.assertTrue(saved['success'])

            started = self.admin_client.post('/jingxin_download/api/start', json={'mode': 'full'})
            self.assertEqual(started.status_code, 200)
            self.assertTrue(started.get_json()['success'])
            self.assertTrue(wait_until(lambda: not RUNNER.running, timeout=30),
                            '抓取任务应在超时前自动结束')

            status = self.admin_client.get('/jingxin_download/api/status').get_json()
            self.assertFalse(status['running'])
            self.assertEqual(status['pages'], 3)
            self.assertEqual(status['files'], 4)
            self.assertEqual(status['mode'], 'full')
            self.assertGreater(status['total_bytes'], 0)
            self.assertFalse(status['error'])

            logs = self.admin_client.get('/jingxin_download/api/logs?since=0').get_json()
            text = '\n'.join(i['msg'] for i in logs['items'])
            self.assertIn('已下载', text)
            self.assertIn('任务结束', text)

            produced = sorted(
                os.path.relpath(os.path.join(r, n), out_dir).replace('\\', '/')
                for r, _d, names in os.walk(out_dir) for n in names)
            self.assertEqual(produced, ['drawing1.dwg', 'readme.txt',
                                        'sub_a/nested/deep.xlsx', 'sub_a/spec.pdf'])
        finally:
            server.shutdown()
            server.server_close()

    def test_config_reset_restores_builtin_defaults(self):
        """「恢复默认」丢弃已保存配置，回到内置 DEFAULTS（含完整扩展名列表）。"""
        # 先保存一份被改坏的配置（模拟扩展名被误改、首个丢了点）
        broken = self.admin_client.post('/jingxin_download/api/config', json={
            'BASE_URL': 'http://broken.local:9999/',
            'OUTPUT_DIR': 'D:\\BROKEN',
            'FILE_EXTENSIONS': 'rvt, .pdf',
        }).get_json()
        self.assertEqual(broken['config']['FILE_EXTENSIONS'], ['rvt', '.pdf'])
        self.assertTrue(os.path.exists(jx_config.CONFIG_FILE))

        # 恢复默认：文件被删除，返回内置默认值
        reset = self.admin_client.post('/jingxin_download/api/config/reset')
        self.assertEqual(reset.status_code, 200)
        body = reset.get_json()
        self.assertTrue(body['ok'])
        self.assertTrue(body['success'])
        cfg = body['config']
        self.assertEqual(cfg['BASE_URL'], jx_config.DEFAULTS['BASE_URL'])
        self.assertEqual(cfg['OUTPUT_DIR'], jx_config.DEFAULTS['OUTPUT_DIR'])
        self.assertEqual(cfg['FILE_EXTENSIONS'], jx_config.DEFAULTS['FILE_EXTENSIONS'])
        self.assertIn('.dwg', cfg['FILE_EXTENSIONS'])
        self.assertIn('.zip', cfg['FILE_EXTENSIONS'])
        self.assertFalse(os.path.exists(jx_config.CONFIG_FILE),
                         '恢复默认应删除持久化配置文件')

        # 再查一次仍为默认值（内存缓存已同步）
        got = self.admin_client.get('/jingxin_download/api/config').get_json()
        self.assertEqual(got['BASE_URL'], jx_config.DEFAULTS['BASE_URL'])

    def test_reload_keeps_saved_config_not_defaults(self):
        """「重新载入」只重读已保存配置，不会恢复默认（与源程序语义一致）。"""
        self.admin_client.post('/jingxin_download/api/config', json={
            'BASE_URL': 'http://saved.local:8081/',
            'FILE_EXTENSIONS': '.dwg',
        })
        got = self.admin_client.get('/jingxin_download/api/config').get_json()
        self.assertEqual(got['BASE_URL'], 'http://saved.local:8081/')
        self.assertEqual(got['FILE_EXTENSIONS'], ['.dwg'],
                         '重新载入不应把已保存值还原成默认值')

    def test_config_reset_requires_admin(self):
        """恢复默认同样仅系统管理员可用。"""
        self.assertEqual(
            self.normal_client.post('/jingxin_download/api/config/reset', json={}).status_code, 403)
        self.assertEqual(
            self.sysmgr_client.post('/jingxin_download/api/config/reset', json={}).status_code, 403)
        self.assertEqual(
            self.anon_client.post('/jingxin_download/api/config/reset', json={}).status_code, 401)

    def test_status_snapshot_fields(self):
        snap = self.admin_client.get('/jingxin_download/api/status').get_json()
        for key in ('running', 'mode', 'pages', 'files', 'skipped', 'elapsed',
                    'idle', 'current', 'error', 'thread', 'speed', 'req_rate',
                    'total_bytes', 'cur_file_bytes', 'sched_plan'):
            self.assertIn(key, snap, key)
        self.assertFalse(snap['running'])

    def test_actions_are_audited(self):
        """关键操作写入 bom3 操作日志，便于审计。"""
        from models.operation_log import OperationLog, OperationType
        self.admin_client.post('/jingxin_download/api/config', json={'BASE_URL': 'http://a/'})
        rows = OperationLog.query.filter_by(
            operation_type=OperationType.JINGXIN_DOWNLOAD).all()
        self.assertTrue(rows, '保存配置应写入操作日志')
        self.assertEqual(rows[0].username, 'jx_admin')
        self.assertIn('保存配置', rows[0].operation_desc)


# ---------------------------------------------------------------------------
# 6) 侧边栏 / 菜单可见性
# ---------------------------------------------------------------------------
class SidebarVisibilityTestCase(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def setUp(self):
        # build_sidebar_menu 依赖 url_for 与数据库读取布局，需在「请求上下文」内执行
        self.ctx = self.app.test_request_context('/')
        self.ctx.push()
        db.drop_all()
        db.create_all()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def _flatten(self, menu):
        keys = []
        for group in menu:
            for item in group['entries']:
                keys.append(item['key'])
        return keys

    def test_entry_in_system_group_for_admin(self):
        """默认布局下入口位于「系统管理」分组，管理员可见。"""
        layout = sidebar_menu._default_layout()
        system = next(g for g in layout['groups'] if g['key'] == 'system')
        self.assertIn('jingxin_download', system['entries'])
        self.assertEqual(system['title'], '系统管理')

        menu = sidebar_menu.build_sidebar_menu(True, {})
        titles = [g['title'] for g in menu]
        self.assertIn('系统管理', titles)
        self.assertIn('jingxin_download', self._flatten(menu))
        entry = next(i for g in menu for i in g['entries'] if i['key'] == 'jingxin_download')
        self.assertEqual(entry['title'], '资料自动下载(京信)')
        self.assertTrue(entry['url'].endswith('/jingxin_download'))

    def test_entry_hidden_for_non_admin_even_with_system_perm(self):
        """普通用户即使拥有全部其它权限，也看不到该入口。"""
        perms = {code: True for code in
                 __import__('utils.permission_catalog', fromlist=['x']).PERMISSION_CODES}
        menu = sidebar_menu.build_sidebar_menu(False, perms)
        self.assertNotIn('jingxin_download', self._flatten(menu))

    def test_page_def_is_admin_only(self):
        page = sidebar_menu.PAGE_DEFS['jingxin_download']
        self.assertTrue(page.get('admin_only'))
        self.assertIsNone(page.get('perm'))
        self.assertFalse(sidebar_menu._page_allowed('jingxin_download', False, {}))
        self.assertTrue(sidebar_menu._page_allowed('jingxin_download', True, {}))


if __name__ == '__main__':
    unittest.main(verbosity=2)
