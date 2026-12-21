# -*- coding: utf-8 -*-
"""白名单运维任务页面。

设计原则（安全底线）：
    - 不提供任意命令执行：任务在服务端白名单中预登记，前端只能传 task_id；
    - 参数由服务端固定拼装，不接收任何来自前端的命令/参数字符串；
    - shell=False + 参数数组 + 固定 cwd + 超时，杜绝命令注入；
    - 仅管理员可访问与执行；执行前需二次确认（confirm_token）；
    - 预览(dry-run)与执行(--apply)分离，全部写审计日志。

新增任务：在 OPS_TASKS 中加一项即可，模板会自动列出。
"""

import os
import subprocess
import sys
import uuid

from flask import Blueprint, jsonify, render_template, request, session

from utils.permission_utils import check_permission

ops_bp = Blueprint('ops', __name__, url_prefix='/ops')

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))

# 任务白名单：key -> 定义。params 为服务端固定参数，前端无法修改。
OPS_TASKS = {
    'cleanup_plan_duplicates': {
        'name': '清理计划登录历史重复数据',
        'description': '按 (LOT, 业体) 分组，保留最早一条，删除其余重复计划记录。'
                       '默认不累加数量；不同业体的同 LOT 不合并。',
        'script': 'scripts/cleanup_plan_duplicates.py',
        'params': ['--apply'],
        'timeout': 300,
        'danger': True,
    },
}

# 二次确认令牌：仅内存态，重启即失效；短 TTL 避免长期复用
_confirm_tokens = {}          # token -> (task_id, expires_at)
_CONFIRM_TTL_SECONDS = 300
MAX_OUTPUT_CHARS = 12000


def _guard():
    """统一访问校验：未登录 401，非管理员/无权限 403。"""
    if 'user_id' not in session:
        return jsonify({'success': False, 'error': '未登录'}), 401
    if not session.get('is_admin') and not check_permission(
            session['user_id'], 'can_ops_task', allow_admin=False):
        return jsonify({'success': False, 'error': '权限不足'}), 403
    return None


def _log(task_id, action, detail='', success=True):
    """审计埋点：失败不影响主流程。"""
    try:
        from utils.operation_logger import log_action
        from models.operation_log import OperationType, TargetType
        log_action(
            OperationType.OPS_TASK,
            f"运维任务[{action}] {task_id} {'成功' if success else '失败'}",
            TargetType.SYSTEM,
            target_id=task_id,
            target_name=OPS_TASKS.get(task_id, {}).get('name', task_id),
            detail=detail[:2000],
        )
    except Exception:
        pass


def _run_script(script_rel, params, timeout):
    """执行白名单脚本：固定解释器、固定 cwd、参数数组、shell=False。"""
    script_abs = os.path.join(PROJECT_ROOT, script_rel)
    if not os.path.isfile(script_abs):
        return False, f'脚本文件不存在: {script_rel}', ''
    cmd = [sys.executable, script_abs] + list(params)
    env = dict(os.environ)
    env['PYTHONIOENCODING'] = 'utf-8'
    env['GIT_TERMINAL_PROMPT'] = '0'
    try:
        result = subprocess.run(
            cmd, cwd=PROJECT_ROOT, capture_output=True, text=True,
            timeout=timeout, shell=False, env=env,
            encoding='utf-8', errors='replace',
        )
    except subprocess.TimeoutExpired:
        return False, f'执行超时（{timeout}s）', ''
    except Exception as exc:
        return False, f'执行失败: {exc}', ''
    output = (result.stdout or '') + (result.stderr or '')
    if len(output) > MAX_OUTPUT_CHARS:
        output = output[:MAX_OUTPUT_CHARS] + '\n...[输出已截断]'
    return result.returncode == 0, '', output


@ops_bp.route('/tasks', methods=['GET'])
def tasks_page():
    """运维任务页面（HTML）。"""
    if 'user_id' not in session:
        from flask import redirect, url_for
        return redirect(url_for('main.login', next=request.url))
    if not session.get('is_admin') and not check_permission(
            session['user_id'], 'can_ops_task', allow_admin=False):
        return '<h3>403 无权访问</h3><p>您没有白名单运维任务的访问权限。</p>', 403
    return render_template('ops_tasks.html', tasks=OPS_TASKS, page_title='白名单运维任务')


@ops_bp.route('/api/tasks', methods=['GET'])
def api_tasks():
    """列出白名单任务（不含脚本路径等实现细节）。"""
    err = _guard()
    if err:
        return err
    items = [
        {
            'id': task_id,
            'name': task['name'],
            'description': task['description'],
            'danger': task.get('danger', False),
        }
        for task_id, task in OPS_TASKS.items()
    ]
    return jsonify({'success': True, 'tasks': items})


@ops_bp.route('/api/preview', methods=['POST'])
def api_preview():
    """预演任务：调用脚本但不带写库参数，只打印将清理的数据。"""
    err = _guard()
    if err:
        return err
    task_id = (request.get_json(silent=True) or {}).get('task_id', '')
    task = OPS_TASKS.get(task_id)
    if not task:
        return jsonify({'success': False, 'error': '任务不存在'}), 400

    ok, err_msg, output = _run_script(task['script'], [], task['timeout'])
    _log(task_id, '预览', output, success=ok)
    return jsonify({'success': ok, 'error': err_msg, 'output': output})


@ops_bp.route('/api/confirm-token', methods=['POST'])
def api_confirm_token():
    """申请执行确认令牌：仅当前任务、短时有效、一次性使用。"""
    err = _guard()
    if err:
        return err
    task_id = (request.get_json(silent=True) or {}).get('task_id', '')
    if task_id not in OPS_TASKS:
        return jsonify({'success': False, 'error': '任务不存在'}), 400
    import time
    token = uuid.uuid4().hex
    _confirm_tokens[token] = (task_id, time.time() + _CONFIRM_TTL_SECONDS)
    return jsonify({'success': True, 'token': token, 'task_id': task_id})


@ops_bp.route('/api/run', methods=['POST'])
def api_run():
    """执行任务：必须携带有效确认令牌，令牌一次性消费。"""
    err = _guard()
    if err:
        return err
    payload = request.get_json(silent=True) or {}
    task_id = payload.get('task_id', '')
    token = payload.get('token', '')
    task = OPS_TASKS.get(task_id)
    if not task:
        return jsonify({'success': False, 'error': '任务不存在'}), 400

    import time
    entry = _confirm_tokens.pop(token, None)
    if not entry or entry[0] != task_id or entry[1] < time.time():
        return jsonify({'success': False, 'error': '确认令牌无效或已过期，请重新申请'}), 400

    ok, err_msg, output = _run_script(task['script'], task['params'], task['timeout'])
    _log(task_id, '执行', output, success=ok)
    return jsonify({'success': ok, 'error': err_msg, 'output': output})
