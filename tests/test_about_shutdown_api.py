"""停机 API 分支逻辑回归测试（不依赖恢复后的大库、不真的杀进程）。

验证点：
1) 未登录 401；2) 非 admin 403；3) admin 密码错误 401；
4) 开发模式 admin 密码正确仍 409 拒绝（且绝不触发 os._exit）；
5) 生产模式 + 正确密码：记录日志后安排延迟退出，返回 200。

运行前提：项目依赖已安装。脚本自带最小 Flask app + 内存 SQLite，
不调用 create_app()，避免对恢复后的 2.9GB 库做结构升级。
"""
import os
import sys
import types

os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from flask import Flask, session
from werkzeug.security import generate_password_hash

import routes
from app_factory import db


def build_app():
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.config['SECRET_KEY'] = 'test-secret'
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    app.config['WTF_CSRF_ENABLED'] = False
    db.init_app(app)

    # routes 里的函数用到 login_required；这里给最小 user_loader 兜底
    from flask_login import LoginManager, UserMixin
    lm = LoginManager()

    class _StubUser(UserMixin):
        def __init__(self, uid):
            self.id = str(uid)

    @lm.user_loader
    def load_user(uid):
        return _StubUser(uid)

    lm.init_app(app)

    with app.app_context():
        db.create_all()  # 用 UserInfo 模型建完整表结构
    app.register_blueprint(routes.main_bp)
    return app


def make_admin(app, username='admin', password='secret', is_admin=True):
    from models.user_info import UserInfo
    with app.app_context():
        UserInfo.query.delete()
        u = UserInfo(id=1, username=username,
                     password=generate_password_hash(password),
                     is_admin=is_admin, is_operator=False, is_active=True)
        db.session.add(u)
        db.session.commit()


def login(client, uid=1):
    with client.session_transaction() as sess:
        sess['_user_id'] = str(uid)       # flask_login 识别
        sess['user_id'] = uid             # 业务代码识别
        sess['is_admin'] = True
        sess['_fresh'] = True


def call(client, password):
    return client.post('/api/about/shutdown', json={'password': password})


def main():
    app = build_app()
    client = app.test_client()

    # 1) 未登录
    r = call(client, 'secret')
    assert r.status_code in (401, 302), f'未登录应被拒，实际 {r.status_code}'
    print('[PASS] 未登录被拒')

    make_admin(app)
    login(client)

    # 2) 密码错误
    r = call(client, 'wrong')
    assert r.status_code == 401 and '密码' in r.get_json().get('error', ''), r.get_data(as_text=True)
    print('[PASS] 密码错误 401')

    # 3) 空密码
    r = call(client, '')
    assert r.status_code == 401, r.get_data(as_text=True)
    print('[PASS] 空密码 401')

    # 4) 开发模式 + 正确密码 => 409，且 os._exit 未被调用
    os.environ['FLASK_CONFIG'] = 'development'
    killed = {'v': False}
    orig_exit = os._exit
    os._exit = lambda code: killed.__setitem__('v', True)
    try:
        r = call(client, 'secret')
    finally:
        os._exit = orig_exit
    assert r.status_code == 409, r.get_data(as_text=True)
    assert not killed['v'], '开发模式不应触发退出'
    print('[PASS] 开发模式正确密码仍 409，未杀进程')

    # 5) 非 admin => 403（即使密码对、生产模式）
    make_admin(app, is_admin=False)
    os.environ['FLASK_CONFIG'] = 'production'
    r = call(client, 'secret')
    assert r.status_code == 403, r.get_data(as_text=True)
    print('[PASS] 非 admin 403')

    # 6) 生产模式 + admin + 正确密码 => 200，安排退出（patch Timer 避免真退出）
    make_admin(app)
    login(client)
    os.environ['FLASK_CONFIG'] = 'production'
    timer_called = {'v': False}
    orig_timer = routes.threading.Timer

    class FakeTimer:
        def __init__(self, delay, fn):
            timer_called['v'] = True
            self.delay, self.fn = delay, fn
        def start(self):
            pass

    routes.threading.Timer = FakeTimer
    try:
        r = call(client, 'secret')
    finally:
        routes.threading.Timer = orig_timer
        os.environ['FLASK_CONFIG'] = 'development'
    assert r.status_code == 200 and r.get_json().get('success'), r.get_data(as_text=True)
    assert timer_called['v'], '生产模式应安排延迟退出'
    print('[PASS] 生产模式 + 正确密码 => 200 且安排延迟退出')

    print('ALL TESTS PASSED')


if __name__ == '__main__':
    main()
