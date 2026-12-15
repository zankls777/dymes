"""about.html 停机按钮前端结构静态检查（Jinja 渲染，不依赖运行中的服务）。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from jinja2 import Environment, FileSystemLoader

env = Environment(loader=FileSystemLoader(os.path.join(ROOT, 'templates')))
env.globals.update(url_for=lambda *a, **k: '#', csrf_token=lambda: 'x',
                   asset_v=lambda p: '1')
html = env.get_template('about.html').render(session={'is_admin': True}, can_manage_app=True)

checks = {
    '停机按钮存在': 'id="shutdownBtn"' in html,
    '按钮默认隐藏(d-none)': 'btn-danger d-none" id="shutdownBtn"' in html,
    '生产模式显示逻辑': "data.flask_config !== 'production'" in html,
    'doShutdown 函数': 'async function doShutdown()' in html,
    '停机两次确认(全页>=3次confirm)': html.count('window.confirm') >= 3,
    '密码 prompt': 'window.prompt' in html,
    '停机 API 地址': "'/api/about/shutdown'" in html,
    '事件绑定': "addEventListener('click', doShutdown)" in html,
}

failed = False
for name, ok in checks.items():
    print(('[PASS] ' if ok else '[FAIL] ') + name)
    if not ok:
        failed = True

if failed:
    raise SystemExit(1)
print('ALL FRONTEND CHECKS PASSED')
