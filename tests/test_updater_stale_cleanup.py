# -*- coding: utf-8 -*-
"""在线更新「清理源中已删除文件」能力的回归测试

背景：
    git 快进合并只会删除已跟踪文件；早期用部署包覆盖产生、从未入库的旧模板
    属于未跟踪文件，会一直残留并可被访问。部署包模式（_overlay_source）同样
    只做覆盖不删除。本测试覆盖两种模式的清理逻辑。

运行：
    python tests/test_updater_stale_cleanup.py
    python -m unittest tests.test_updater_stale_cleanup
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

# 允许直接以脚本方式运行：把项目根目录加入 sys.path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import utils.updater as updater


def _write(path, text='x'):
    """写测试文件，自动创建父目录。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


class UpdaterStaleCleanupTest(unittest.TestCase):
    """用临时目录替换 APP_ROOT，验证清理范围与备份行为。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='bom3_updater_')
        self._old_root = updater.APP_ROOT
        updater.APP_ROOT = self.tmp

    def tearDown(self):
        updater.APP_ROOT = self._old_root
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _touch(self, rel, text='x'):
        _write(os.path.join(self.tmp, *rel.split('/')), text)

    def _exists(self, rel):
        return os.path.isfile(os.path.join(self.tmp, *rel.split('/')))

    def test_remove_stale_files_only_removes_managed_and_backs_up(self):
        """托管目录内的旧文件被删除并备份；运行数据与上传文件保留。"""
        self._touch('templates/old.html', '<h1>old</h1>')
        self._touch('templates/keep.html', '<h1>keep</h1>')
        self._touch('static/js/pages/old.js', '// old')
        self._touch('models/old_model.py', 'pass')
        self._touch('static/uploads/photo.png', 'png')
        self._touch('templates/__pycache__/x.pyc', 'pyc')
        self._touch('instance/app.db', 'db')
        self._touch('logs/app.log', 'log')

        stats = updater._remove_stale_files(
            {'templates/keep.html'}, 'teststamp')

        self.assertEqual(stats['removed_count'], 3)
        self.assertEqual(set(stats['removed']),
                         {'templates/old.html', 'static/js/pages/old.js',
                          'models/old_model.py'})
        self.assertFalse(self._exists('templates/old.html'))
        self.assertFalse(self._exists('static/js/pages/old.js'))
        self.assertFalse(self._exists('models/old_model.py'))
        # 源中存在的文件、上传文件、运行数据、字节码缓存均不受影响
        self.assertTrue(self._exists('templates/keep.html'))
        self.assertTrue(self._exists('static/uploads/photo.png'))
        self.assertTrue(self._exists('instance/app.db'))
        self.assertTrue(self._exists('logs/app.log'))
        self.assertTrue(self._exists('templates/__pycache__/x.pyc'))
        # 删除前已备份，可在更新异常时回退
        self.assertTrue(self._exists(
            'backups/auto_update_teststamp/removed/templates/old.html'))

    def test_cleanup_git_stale_respects_ignored_and_pyc(self):
        """git 模式只删「未跟踪且未被忽略」的托管目录残留。"""
        self._touch('templates/legacy.html')
        self._touch('models/old.py')
        self._touch('static/uploads/a.png')
        self._touch('templates/__pycache__/x.pyc')

        # 模拟 git ls-files --others --exclude-standard 的 NUL 分隔输出
        fake = ('templates/legacy.html\0models/old.py\0'
                'static/uploads/a.png\0templates/__pycache__/x.pyc\0')
        with patch.object(updater, '_git', return_value=fake):
            stats = updater._cleanup_git_stale('gstamp')

        self.assertEqual(stats['removed_count'], 2)
        self.assertEqual(set(stats['removed']),
                         {'templates/legacy.html', 'models/old.py'})
        self.assertFalse(self._exists('templates/legacy.html'))
        self.assertFalse(self._exists('models/old.py'))
        self.assertTrue(self._exists('static/uploads/a.png'))
        self.assertTrue(self._exists('templates/__pycache__/x.pyc'))

    def test_cleanup_git_stale_swallows_git_failure(self):
        """git 不可用时清理失败不应中断更新流程。"""
        self._touch('templates/legacy.html')
        with patch.object(updater, '_git', side_effect=RuntimeError('no git')):
            stats = updater._cleanup_git_stale('fstamp')
        self.assertEqual(stats['removed_count'], 0)
        self.assertTrue(self._exists('templates/legacy.html'))

    def test_overlay_source_copies_and_removes_obsolete(self):
        """部署包模式：覆盖新文件的同时删除源中已不存在的旧文件。"""
        src = tempfile.mkdtemp(prefix='bom3_src_')
        try:
            _write(os.path.join(src, 'templates', 'new.html'), 'new')
            _write(os.path.join(src, 'templates', 'existing.html'), 'v2')
            self._touch('templates/existing.html', 'v1')
            self._touch('templates/obsolete.html', 'obsolete')

            stats = updater._overlay_source(src, 'ostamp')

            self.assertEqual(stats['copied'], 2)
            self.assertEqual(stats['removed_count'], 1)
            self.assertEqual(stats['removed'], ['templates/obsolete.html'])
            with open(os.path.join(self.tmp, 'templates', 'existing.html'),
                      encoding='utf-8') as f:
                self.assertEqual(f.read(), 'v2')
            self.assertTrue(self._exists('templates/new.html'))
            self.assertFalse(self._exists('templates/obsolete.html'))
        finally:
            shutil.rmtree(src, ignore_errors=True)

    def test_cleanup_note_formats_message(self):
        """清理统计能正确拼进更新提示。"""
        note = updater._cleanup_note(
            {'removed_count': 3, 'remove_failed': ['a', 'b']})
        self.assertIn('清理旧文件 3 个', note)
        self.assertIn('2 个旧文件清理失败', note)
        self.assertEqual(updater._cleanup_note({}), '')


if __name__ == '__main__':
    unittest.main(verbosity=2)
