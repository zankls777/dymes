# -*- coding: utf-8 -*-
"""京信图纸下载页面与接口（Blueprint: jingxin_bp，前缀 /jingxin_download）。

功能来源：原独立程序 scripts/hissmes_debug/京信图纸下载（标准库 http.server 控制台），
已整体迁入 utils/jingxin_download/ 并复用 bom3 的登录、权限、模板与审计体系。

权限规则（严格）：
    - 页面与全部接口【仅系统管理员】（user.is_admin）可访问；
    - 普通用户（即便拥有系统管理权限 can_system_management）也一律 403，
      且侧边栏不展示入口（见 utils/sidebar_menu.py 的 PAGE_DEFS 权限码）。

接口清单（与原程序 REST API 一一对应）：
    GET  /jingxin_download                       页面
    GET  /jingxin_download/api/status            运行状态快照（含定时计划）
    GET  /jingxin_download/api/logs?since=<id>   增量日志
    GET  /jingxin_download/api/logs/export       导出日志
    GET  /jingxin_download/api/config            获取当前配置
    POST /jingxin_download/api/config            保存配置（白名单字段）
    POST /jingxin_download/api/start             启动抓取（可选 mode）
    POST /jingxin_download/api/stop              停止抓取
    POST /jingxin_download/api/logs/clear        清空内存日志
"""

import logging

from flask import (
    Blueprint, Response, jsonify, redirect, render_template, request, session, url_for,
)

from db import db
from models.user_info import UserInfo
from utils.jingxin_download import config as jx_config
from utils.jingxin_download.runtime_ctx import RUNTIME
from utils.jingxin_download.scheduler import SCHEDULER
from utils.jingxin_download.taskrunner import RUNNER, task_logger

logger = logging.getLogger(__name__)

jingxin_bp = Blueprint('jingxin', __name__, url_prefix='/jingxin_download')

PAGE_TITLE = '资料自动下载(京信)'


# ---------------------------------------------------------------------------
# 权限：仅系统管理员（is_admin）可访问本模块
# ---------------------------------------------------------------------------
def _is_system_admin():
    """当前登录用户是否为系统管理员（实时读库，避免旧会话残留管理员标记）。"""
    user_id = session.get('user_id')
    if not user_id:
        return False
    user = db.session.get(UserInfo, user_id)
    if user is None or not getattr(user, 'is_active', True):
        return False
    return bool(user.is_admin)


def _api_guard():
    """接口鉴权：未登录 401，非系统管理员 403；通过返回 None。"""
    if 'user_id' not in session:
        return jsonify({'success': False, 'error': '未登录'}), 401
    if not _is_system_admin():
        return jsonify({'success': False, 'error': '无权限，仅系统管理员可操作'}), 403
    return None


def _log(action, detail='', success=True):
    """操作审计埋点：写入 bom3 操作日志，失败不影响主流程。"""
    try:
        from utils.operation_logger import log_action
        from models.operation_log import OperationType, TargetType
        log_action(
            OperationType.JINGXIN_DOWNLOAD,
            f"京信图纸下载[{action}] {'成功' if success else '失败'}",
            TargetType.SYSTEM,
            target_name=PAGE_TITLE,
            detail=str(detail)[:2000],
        )
    except Exception as exc:
        logger.debug('记录京信图纸下载操作日志失败: %s', exc)


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------
@jingxin_bp.route('/', methods=['GET'])
@jingxin_bp.route('', methods=['GET'])
def page():
    """资料自动下载(京信) 控制台页面：仅系统管理员可见。"""
    if 'user_id' not in session:
        return redirect(url_for('main.login', next=request.url))
    if not _is_system_admin():
        try:
            from routes import forbidden_page
            return forbidden_page('您没有「资料自动下载(京信)」的访问权限')
        except Exception:
            return '<h3>403 无权访问</h3><p>该功能仅系统管理员可用。</p>', 403
    return render_template('jingxin_download.html', page_title=PAGE_TITLE)


# ---------------------------------------------------------------------------
# 状态 / 日志
# ---------------------------------------------------------------------------
@jingxin_bp.route('/api/status', methods=['GET'])
def api_status():
    """运行状态快照（含定时计划描述），供页面轮询。"""
    denied = _api_guard()
    if denied:
        return denied
    snap = RUNTIME.snapshot()
    cfg = jx_config.load_config()
    snap['sched_plan'] = SCHEDULER.describe_plan(cfg)
    snap['base_url'] = cfg.get('BASE_URL', '')
    snap['output_dir'] = cfg.get('OUTPUT_DIR', '')
    return jsonify(snap)


@jingxin_bp.route('/api/logs', methods=['GET'])
def api_logs():
    """增量日志：返回 id 大于 since 的日志项。"""
    denied = _api_guard()
    if denied:
        return denied
    try:
        since = int(request.args.get('since') or 0)
    except (TypeError, ValueError):
        since = 0
    items = RUNTIME.log_buffer.since(since)
    last = items[-1]['id'] if items else since
    return jsonify({'success': True, 'items': items, 'last': last})


@jingxin_bp.route('/api/logs/clear', methods=['POST'])
def api_logs_clear():
    """清空内存日志缓冲。"""
    denied = _api_guard()
    if denied:
        return denied
    RUNTIME.log_buffer.clear()
    _log('清空日志')
    return jsonify({'ok': True, 'success': True, 'msg': '日志已清空'})


@jingxin_bp.route('/api/logs/export', methods=['GET'])
def api_logs_export():
    """导出当前日志为纯文本文件。"""
    denied = _api_guard()
    if denied:
        return denied
    lines = ["[%s] %s %s" % (r["time"], r["level"], r["msg"])
             for r in RUNTIME.log_buffer.since(0)]
    data = ("\n".join(lines) + "\n").encode("utf-8")
    _log('导出日志', '共 %d 条' % len(lines))
    return Response(data, mimetype='text/plain; charset=utf-8', headers={
        'Content-Disposition': 'attachment; filename=jingxin_download.log',
        'Cache-Control': 'no-store',
    })


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
@jingxin_bp.route('/api/config', methods=['GET'])
def api_config_get():
    """获取当前配置（含默认值与持久化值合并结果）。"""
    denied = _api_guard()
    if denied:
        return denied
    return jsonify(jx_config.load_config())


@jingxin_bp.route('/api/config', methods=['POST'])
def api_config_save():
    """保存配置：仅白名单字段生效，保存后立即重载定时计划。"""
    denied = _api_guard()
    if denied:
        return denied
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({'success': False, 'error': '参数格式错误'}), 400

    cfg = jx_config.save_config(payload)
    SCHEDULER.reload()
    changed = [k for k in payload if k in jx_config.EDITABLE_KEYS]
    _log('保存配置', '变更字段: %s；目标 %s -> %s' % (
        ','.join(changed) or '无', cfg.get('BASE_URL'), cfg.get('OUTPUT_DIR')))
    task_logger().info('配置已更新（%s）', ','.join(changed) or '无变化')
    return jsonify({'ok': True, 'success': True, 'msg': '配置已保存', 'config': cfg})


@jingxin_bp.route('/api/config/reset', methods=['POST'])
def api_config_reset():
    """恢复默认：删除 instance 下的持久化配置，回到代码内置 DEFAULTS。

    与「重新载入」区分：重新载入只是重读已保存的配置文件，
    本接口才是丢弃已保存值、真正回到出厂默认（含完整扩展名列表）。
    """
    denied = _api_guard()
    if denied:
        return denied
    cfg = jx_config.reset_config()
    SCHEDULER.reload()
    _log('恢复默认配置', '已删除持久化配置文件；目标 %s -> %s' % (
        cfg.get('BASE_URL'), cfg.get('OUTPUT_DIR')))
    task_logger().info('配置已恢复默认（持久化文件已移除）')
    return jsonify({'ok': True, 'success': True, 'msg': '已恢复默认配置', 'config': cfg})


# ---------------------------------------------------------------------------
# 任务控制
# ---------------------------------------------------------------------------
@jingxin_bp.route('/api/start', methods=['POST'])
def api_start():
    """启动抓取任务：可传 {"mode": "incr"|"full"} 覆盖默认下载模式。"""
    denied = _api_guard()
    if denied:
        return denied
    payload = request.get_json(silent=True) or {}
    ok, msg = RUNNER.start(mode=payload.get('mode'))
    _log('启动任务', msg, success=ok)
    return jsonify({'success': ok, 'ok': ok, 'msg': msg, 'message': msg}), (200 if ok else 409)


@jingxin_bp.route('/api/stop', methods=['POST'])
def api_stop():
    """请求停止当前抓取任务。"""
    denied = _api_guard()
    if denied:
        return denied
    ok, msg = RUNNER.stop()
    _log('停止任务', msg, success=ok)
    return jsonify({'success': ok, 'ok': ok, 'msg': msg, 'message': msg}), (200 if ok else 400)
