"""PDA 客户端（APK）在线更新接口。

使用方式：把编译好的 APK 丢进 `updates/` 目录（可用环境变量 APP_UPDATE_DIR 改路径），
客户端启动或周期性访问 `GET /api/app/version` 获取最新版本，发现更高 versionCode
时提示用户下载安装。

接口不要求登录：只暴露版本号与安装包本身，不含业务数据；App 首次启动时也尚未登录。
"""

import hashlib
import json
import os
import time
from urllib.parse import quote

from flask import Blueprint, current_app, jsonify, send_from_directory

app_update_bp = Blueprint('app_update', __name__)

# 解析结果缓存：文件路径 -> (mtime, size, info)，避免每次请求都重算 md5
_CACHE = {}


def _update_dir():
    """更新包目录，默认项目根 updates/。"""
    configured = current_app.config.get('APP_UPDATE_DIR')
    if configured:
        return configured
    root = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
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
