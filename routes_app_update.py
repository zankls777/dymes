"""PDA 客户端（APK）在线更新接口。

发布方式：
1. 管理页「App 更新管理」在浏览器上传编译好的 APK（推荐，自动解析版本号并写 version.json）；
2. 或直接把 APK 丢进 `updates/` 目录（可用环境变量 APP_UPDATE_DIR 改路径）。

客户端启动或周期性访问 `GET /api/app/version` 获取最新版本，发现更高 versionCode
时提示用户下载安装。

版本/下载接口不要求登录：只暴露版本号与安装包本身，不含业务数据；App 首次启动时也尚未登录。
上传与管理接口仅限管理员或拥有系统管理权限的用户。
"""

import hashlib
import json
import os
import re
import tempfile
import time
from urllib.parse import quote

from flask import (
    Blueprint, current_app, jsonify, redirect, request,
    send_from_directory, session, url_for,
)

app_update_bp = Blueprint('app_update', __name__)

# 解析结果缓存：文件路径 -> (mtime, size, info)，避免每次请求都重算 md5
_CACHE = {}


def _update_dir():
    """更新包目录，默认项目根 updates/。"""
    configured = current_app.config.get('APP_UPDATE_DIR')
    if configured:
        return configured
    # 兜底：本文件位于项目根目录，updates/ 与它同级
    root = os.path.abspath(os.path.dirname(__file__))
    return os.path.join(root, 'updates')


def _md5_of(path):
    """分块计算 MD5，供客户端下载后校验完整性。"""
    digest = hashlib.md5()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _load_meta(directory):
    """读取可选 version.json（更新说明、强制更新标记等），缺失时返回空字典。"""
    try:
        with open(os.path.join(directory, 'version.json'), 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _inspect_apk(path, name, stat):
    """解析单个 APK，带 (mtime, size) 缓存。"""
    cached = _CACHE.get(path)
    if cached and cached[0] == stat.st_mtime and cached[1] == stat.st_size:
        return cached[2]

    from utils.apk_version import read_apk_version

    ver = read_apk_version(path)
    info = {
        'file': name,
        'size': stat.st_size,
        'version_code': ver['version_code'],
        'version_name': ver['version_name'] or '未知',
        'package': ver['package'],
        'md5': _md5_of(path),
        'mtime': stat.st_mtime,
    }
    _CACHE[path] = (stat.st_mtime, stat.st_size, info)
    return info


def _scan(directory):
    """扫描目录内所有 APK，返回 versionCode 最大的一个；无可用包返回 None。"""
    if not os.path.isdir(directory):
        return None

    best = None
    for name in os.listdir(directory):
        if not name.lower().endswith('.apk'):
            continue
        path = os.path.join(directory, name)
        try:
            stat = os.stat(path)
            info = _inspect_apk(path, name, stat)
        except Exception as exc:
            # 损坏/非标准 APK 只记日志，不影响其它包
            current_app.logger.warning('解析 APK 版本失败 %s: %s', name, exc)
            continue
        if best is None or info['version_code'] > best['version_code']:
            best = info
    return best


def _pick(directory, meta):
    """优先使用 version.json 指定的包，否则取目录内版本号最大的包。"""
    best = _scan(directory)
    wanted = meta.get('file')
    if wanted:
        path = os.path.join(directory, os.path.basename(str(wanted)))
        if os.path.isfile(path):
            try:
                info = _inspect_apk(path, os.path.basename(path), os.stat(path))
                if best is None or info['version_code'] >= best['version_code']:
                    best = info
            except Exception:
                pass
    return best


# ---------------------------------------------------------------------------
# 上传管理：鉴权、大小限制与落盘辅助
# ---------------------------------------------------------------------------

def _is_system_manager():
    """当前登录用户是否可管理 App 更新：管理员直接放行，其余按系统管理权限判断。"""
    if session.get('is_admin'):
        return True
    user_id = session.get('user_id')
    if not user_id:
        return False
    try:
        from utils.permission_utils import check_permission
        return bool(check_permission(user_id, 'can_system_management'))
    except Exception as exc:
        # 数据库/权限模块异常时按无权限处理，避免越权
        current_app.logger.warning('检查系统管理权限失败: %s', exc)
        return False


def _api_guard():
    """管理接口鉴权，返回错误响应元组；有权限时返回 None。"""
    if not session.get('user_id'):
        return jsonify({'success': False, 'error': '未登录'}), 401
    if not _is_system_manager():
        return jsonify({'success': False, 'error': '无权限，仅管理员可操作'}), 403
    return None


def _log_action(operation_type, operation_desc, target_type=None,
                target_name=None, detail=None):
    """写操作日志：延迟导入并兜底异常，日志失败不影响主流程。

    operation_type 取值见 models/operation_log.py 的 OperationType 常量。
    """
    try:
        from utils.operation_logger import log_action
        return log_action(
            operation_type=operation_type,
            operation_desc=operation_desc,
            target_type=target_type,
            target_name=target_name,
            detail=detail,
        )
    except Exception as exc:
        try:
            current_app.logger.warning('写操作日志失败: %s', exc)
        except Exception:
            pass
        return False


def _updater():
    """延迟导入在线更新模块，便于测试替换且避免蓝图导入期加载网络依赖。"""
    from utils import updater
    return updater


def _max_upload_bytes():
    """上传大小上限，默认 200MB，可用 APP_UPDATE_MAX_MB 配置覆盖。"""
    try:
        mb = int(current_app.config.get('APP_UPDATE_MAX_MB') or 200)
    except (TypeError, ValueError):
        mb = 200
    return max(1, mb) * 1024 * 1024


def _safe_apk_name(version_name, original_name):
    """生成落盘文件名：优先按版本号规范命名，解析不到时回退清洗后的原文件名。"""
    def clean(text):
        # 只保留字母数字与 . _ -，同时去掉首尾分隔符，防止路径穿越
        return re.sub(r'[^0-9A-Za-z._-]', '_', str(text or '')).strip('._')

    version = clean(version_name)
    if version:
        return 'BOM3-PDA-%s.apk' % version

    original = clean(os.path.basename(original_name or ''))
    if not original.lower().endswith('.apk'):
        original = (original or 'app') + '.apk'
    return original


def _save_upload(stream, target, limit):
    """分块写入上传流，边写边计数，超过上限抛 ValueError。"""
    written = 0
    with open(target, 'wb') as fh:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            written += len(chunk)
            if written > limit:
                raise ValueError('文件超过 %d MB 上限' % (limit // (1024 * 1024)))
            fh.write(chunk)
    return written


def _to_int(value, default=0):
    """表单值转整数，非法值回落默认值。"""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _write_meta(directory, filename, form):
    """写 version.json：记录发布包、更新说明与强制更新策略，UTF-8 无 BOM。"""
    meta = {
        'file': filename,
        'notes': (form.get('notes') or '').strip(),
        'force': str(form.get('force') or '').lower() in ('1', 'true', 'on', 'yes'),
        'minVersionCode': _to_int(form.get('minVersionCode'), 0),
        'publishedAt': time.strftime('%Y-%m-%d %H:%M'),
    }
    with open(os.path.join(directory, 'version.json'), 'w', encoding='utf-8') as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)
    return meta


def _with_time(info):
    """给版本信息补充可读时间字段，供模板直接展示。"""
    if not info:
        return None
    item = dict(info)
    item['mtime_text'] = time.strftime('%Y-%m-%d %H:%M', time.localtime(info['mtime']))
    return item


def _format_size(num):
    """字节数转可读大小，供页面展示安装包体积。"""
    try:
        num = float(num)
    except (TypeError, ValueError):
        return '--'
    if num >= 1024 * 1024:
        return '%.1f MB' % (num / (1024 * 1024))
    return '%.0f KB' % max(1.0, num / 1024)


def get_latest_app_info():
    """供页面展示的最新 APK 信息（版本、大小、下载地址）。

    无安装包或读取异常时返回 None，调用方据此隐藏下载入口；
    下载地址用绝对 URL，首页二维码可被手机直接扫描下载。
    """
    try:
        directory = _update_dir()
        info = _pick(directory, _load_meta(directory))
        if not info:
            return None
        item = _with_time(info)
        item['size_text'] = _format_size(info['size'])
        item['download_url'] = url_for(
            'app_update.app_download', filename=info['file'], _external=True)
        return item
    except Exception as exc:
        current_app.logger.warning('读取最新 APK 信息失败: %s', exc)
        return None


def _list_packages(directory):
    """列出目录内全部 APK，按 versionCode 倒序；损坏包跳过。"""
    items = []
    if not os.path.isdir(directory):
        return items
    for name in os.listdir(directory):
        if not name.lower().endswith('.apk'):
            continue
        path = os.path.join(directory, name)
        try:
            items.append(_inspect_apk(path, name, os.stat(path)))
        except Exception as exc:
            current_app.logger.warning('解析 APK 版本失败 %s: %s', name, exc)
    items.sort(key=lambda item: item['version_code'], reverse=True)
    return items


@app_update_bp.route('/api/app/version')
def app_version():
    """返回最新 APK 版本信息，供客户端比对 versionCode。"""
    directory = _update_dir()
    meta = _load_meta(directory)
    info = _pick(directory, meta)
    if not info:
        # 目录为空属于正常状态，用 200 + success=false 让客户端静默跳过
        return jsonify({'success': False, 'error': '暂无可用更新包', 'versionCode': 0})

    return jsonify({
        'success': True,
        'versionCode': info['version_code'],
        'versionName': info['version_name'],
        'size': info['size'],
        'md5': info['md5'],
        'url': '/api/app/download/' + quote(info['file']),
        'notes': meta.get('notes') or '',
        'force': bool(meta.get('force', False)),
        'minVersionCode': int(meta.get('minVersionCode') or 0),
        'publishedAt': meta.get('publishedAt') or time.strftime(
            '%Y-%m-%d %H:%M', time.localtime(info['mtime'])),
    })


@app_update_bp.route('/api/app/download/<path:filename>')
def app_download(filename):
    """下载 APK，conditional=True 支持 Range 断点续传。"""
    directory = _update_dir()
    safe = os.path.basename(filename)
    if safe != filename or not safe.lower().endswith('.apk'):
        return jsonify({'success': False, 'error': '文件名不合法'}), 400

    path = os.path.join(directory, safe)
    if not os.path.isfile(path):
        return jsonify({'success': False, 'error': '文件不存在'}), 404

    resp = send_from_directory(
        directory, safe,
        mimetype='application/vnd.android.package-archive',
        as_attachment=True, download_name=safe, conditional=True)
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


@app_update_bp.route('/api/app/upload', methods=['POST'])
def app_upload():
    """管理员上传开发机编译好的 APK：解析版本、落盘并刷新发布信息。"""
    denied = _api_guard()
    if denied:
        return denied

    upload = request.files.get('file')
    if not upload or not upload.filename:
        return jsonify({'success': False, 'error': '未选择文件'}), 400
    if not upload.filename.lower().endswith('.apk'):
        return jsonify({'success': False, 'error': '仅支持 .apk 文件'}), 400

    limit = _max_upload_bytes()
    # 先按 Content-Length 预检，避免把超大文件整体写盘；预留 1MB 给表单其它字段
    if request.content_length and request.content_length > limit + 1024 * 1024:
        return jsonify({'success': False,
                        'error': '文件超过 %d MB 上限' % (limit // (1024 * 1024))}), 413

    directory = _update_dir()
    os.makedirs(directory, exist_ok=True)
    # 先写同目录临时文件，解析成功后再原子替换，避免半成品被客户端扫到
    fd, tmp_path = tempfile.mkstemp(prefix='.upload_', suffix='.tmp', dir=directory)
    os.close(fd)
    try:
        _save_upload(upload.stream, tmp_path, limit)
        from utils.apk_version import read_apk_version
        try:
            ver = read_apk_version(tmp_path)
        except Exception as exc:
            current_app.logger.warning('上传包解析失败: %s', exc)
            return jsonify({'success': False,
                            'error': '无法解析 APK 版本信息，请确认是有效的安装包'}), 400
        filename = _safe_apk_name(ver.get('version_name'), upload.filename)
        target = os.path.join(directory, filename)
        os.replace(tmp_path, target)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 413
    finally:
        # 成功时已被 os.replace 移走，失败时清理残留临时文件
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    _CACHE.clear()
    info = _inspect_apk(target, filename, os.stat(target))
    best = _scan(directory)
    is_latest = best is not None and best['file'] == filename
    if is_latest:
        # 只有成为当前最新版本时才更新发布说明，旧包上传不会顶掉新版说明
        _write_meta(directory, filename, request.form)
    # 记录上传审计：操作人由 log_action 从 session 自动获取
    _log_action(
        'upload_file',
        '上传APK: %s (versionCode=%s, versionName=%s, %s)' % (
            filename, info['version_code'], info['version_name'],
            '已发布' if is_latest else '未发布'),
        target_type='file',
        target_name=filename,
        detail=filename,
    )
    return jsonify({
        'success': True,
        'active': is_latest,
        'message': ('上传成功，已作为当前版本发布' if is_latest
                    else '上传成功，但版本号低于当前最新包，未作为发布版本'),
        'version': _with_time(info),
    })


@app_update_bp.route('/api/app/packages')
def app_packages():
    """返回当前发布版本与目录内全部 APK，供管理页刷新列表。"""
    denied = _api_guard()
    if denied:
        return denied

    directory = _update_dir()
    current = _pick(directory, _load_meta(directory))
    return jsonify({
        'success': True,
        'current': _with_time(current),
        'packages': [_with_time(item) for item in _list_packages(directory)],
    })


# ---------------------------------------------------------------------------
# 系统在线更新：查看版本信息、检查更新、触发更新
# ---------------------------------------------------------------------------

@app_update_bp.route('/api/app/system/status')
def app_system_status():
    """返回系统版本信息与当前更新任务进度，供管理页展示与轮询。"""
    denied = _api_guard()
    if denied:
        return denied

    updater = _updater()
    try:
        system = updater.get_system_info(current_app.config)
    except Exception as exc:
        current_app.logger.warning('读取系统版本信息失败: %s', exc)
        system = {}
    return jsonify({
        'success': True,
        'system': system,
        'task': updater.get_update_status(),
    })


@app_update_bp.route('/api/app/system/check', methods=['POST'])
def app_system_check():
    """检查是否有新版本：网络异常转成 success=false，便于前端直接提示。"""
    denied = _api_guard()
    if denied:
        return denied

    try:
        result = _updater().check_update()
    except Exception as exc:
        current_app.logger.warning('检查系统更新失败: %s', exc)
        return jsonify({'success': False, 'error': str(exc)})
    return jsonify({'success': True, 'result': result})


@app_update_bp.route('/api/app/system/update', methods=['POST'])
def app_system_update():
    """触发后台更新任务：服务可能在完成后自动重启，前端需轮询状态。"""
    denied = _api_guard()
    if denied:
        return denied

    updater = _updater()
    try:
        updater.start_update_async()
    except RuntimeError as exc:
        # 已有任务在跑，属于可预期的并发冲突
        return jsonify({'success': False, 'error': str(exc)}), 409
    except Exception as exc:
        current_app.logger.exception('启动系统更新失败')
        return jsonify({'success': False, 'error': str(exc)}), 500

    _log_action(
        'system_update',
        '触发系统在线更新',
        target_type='system',
        target_name='system',
    )
    return jsonify({
        'success': True,
        'message': '更新任务已启动',
        'task': updater.get_update_status(),
    })


@app_update_bp.route('/app/update_manage')
def app_update_manage():
    """旧入口兼容：App 发布管理已并入「关于」页面，这里直接跳转。

    保留登录与权限校验，避免未登录用户被直接带到需要权限的页面。
    """
    if not session.get('user_id'):
        return redirect(url_for('main.login', next=request.url))
    if not _is_system_manager():
        try:
            from routes import forbidden_page
            return forbidden_page('无权限访问 App 更新管理')
        except Exception:
            return '无权限访问 App 更新管理', 403

    # App 发布区块已内嵌到关于页，旧地址永久指向新入口
    return redirect(url_for('main.about'))
