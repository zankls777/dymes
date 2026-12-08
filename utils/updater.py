# -*- coding: utf-8 -*-
"""系统在线更新与自动重启

职责：
1) 汇总当前运行信息（版本、运行模式、数据库、运行时长等）；
2) 检查 GitHub 是否有新版本：Git 仓库模式走 git fetch，部署包模式走 GitHub/Gitee API；
3) 执行更新：Git 模式快进合并；部署包模式下载源码压缩包覆盖源码文件，
   始终保留 instance/ logs/ backups/ .venv 等运行数据；
4) 更新后由独立助手进程等待旧进程退出再重新拉起服务，避免“更新即掉线”。

说明：
- 仅管理员可执行更新（路由层校验），本模块只负责能力实现；
- 远端优先 GitHub，失败回退 Gitee（同一仓库镜像），适配 NAS 网络环境。
"""
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlparse
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener, urlopen

GITHUB_OWNER = 'zankls777'
GITHUB_REPO = 'dymes'
BRANCH = 'master'
REPO_URL = f'https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}'
GIT_URL = f'{REPO_URL}.git'
# 同一仓库的 Gitee 镜像：GitHub 不通时用于拉取（镜像保留相同提交号，可快进合并）
GITEE_GIT_URL = f'https://gitee.com/{GITHUB_OWNER}/{GITHUB_REPO}.git'
GITHUB_ARCHIVE = (f'https://codeload.github.com/{GITHUB_OWNER}/{GITHUB_REPO}'
                  f'/tar.gz/refs/heads/{BRANCH}')
# github.com 归档地址：加速源（如 gh-proxy）通常只代理这种路径形式
GITHUB_ARCHIVE_WEB = (f'https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}'
                      f'/archive/refs/heads/{BRANCH}.tar.gz')
GITEE_ARCHIVE = (f'https://gitee.com/{GITHUB_OWNER}/{GITHUB_REPO}'
                 f'/repository/archive/{BRANCH}.tar.gz')
GITHUB_COMMIT_API = (f'https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}'
                     f'/commits/{BRANCH}')
GITEE_COMMIT_API = (f'https://gitee.com/api/v5/repos/{GITHUB_OWNER}/{GITHUB_REPO}'
                    f'/commits/{BRANCH}')

# 更新平台定义。检查更新与执行更新始终使用同一平台：
# 两个平台是互为镜像的仓库，同步存在时间差，若检查走 GitHub、更新走 Gitee，
# 提交号永远对不上，会出现「刚更新完又提示有新版本」的死循环。
SOURCES = {
    'github': {
        'label': 'GitHub',
        'commit_api': GITHUB_COMMIT_API,
        'git_url': GIT_URL,
        'archives': (GITHUB_ARCHIVE_WEB, GITHUB_ARCHIVE),
    },
    'gitee': {
        'label': 'Gitee',
        'commit_api': GITEE_COMMIT_API,
        'git_url': GITEE_GIT_URL,
        'archives': (GITEE_ARCHIVE,),
    },
}
DEFAULT_SOURCE = 'github'

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_FILE = os.path.join(APP_ROOT, 'instance', 'update_state.json')
LOG_DIR = os.path.join(APP_ROOT, 'logs')

# 覆盖更新时必须保留的顶层目录（运行数据 / 虚拟环境 / 依赖 / 构建产物）
_SKIP_TOP = {
    '.git', '.venv', 'venv', 'instance', 'logs', 'backups', 'node_modules',
    'dist', '__pycache__', 'tmp_dxf', 'tmp_png', 'testdata', '.screenshots',
    '.trae', '.idea', '.vscode',
}
# 覆盖更新时保留的文件（密钥、日志）
_SKIP_FILES = {'.secret_key', 'server.log', 'debug.log', '.DS_Store'}
# 覆盖前备份已存在源码文件的容量上限（超出后仅覆盖不再备份）
_BACKUP_LIMIT = 50 * 1024 * 1024
# 更新后需要清理「源中已删除文件」的托管目录（只含代码 / 模板 / 静态资源）
# 说明：git merge 只能删除已跟踪文件，早期用部署包覆盖产生、从未入库的旧模板
# 属于未跟踪文件，必须按目录镜像关系单独清理，否则废弃页面会一直残留。
_STALE_DIRS = ('templates', 'static', 'models', 'utils', 'migrations', 'security')
# 清理时始终保留的运行数据子目录（相对项目根，posix 形式）
_STALE_KEEP = ('static/uploads',)

HISTORY_FILE = os.path.join(APP_ROOT, 'instance', 'update_history.json')
CONFIG_FILE = os.path.join(APP_ROOT, 'instance', 'update_config.json')

_UPDATE_LOCK = threading.Lock()

# 更新任务进度（进程内共享，供前端轮询展示）
_PROGRESS_LOCK = threading.Lock()
# 远端提交历史缓存（部署包模式避免每次打开“关于”页都走网络）
_CHANGE_CACHE = {'ts': 0.0, 'data': None}
_PROGRESS = {
    'running': False, 'stage': 'idle', 'percent': 0, 'message': '',
    'started_at': 0.0, 'finished_at': 0.0, 'error': '', 'result': None,
}


# ---------------------------------------------------------------- 基础工具
def _now_text():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _set_progress(stage, percent, message, running=True, error='', result=None):
    """更新任务进度回调：前端通过 /api/about/update/status 轮询读取。"""
    with _PROGRESS_LOCK:
        _PROGRESS.update({
            'running': running, 'stage': stage,
            'percent': max(0, min(100, int(percent))), 'message': message,
            'error': error,
        })
        if result is not None:
            _PROGRESS['result'] = result
        if not running:
            _PROGRESS['finished_at'] = time.time()


def get_update_status():
    """返回当前更新任务状态（含已耗时秒数）。"""
    with _PROGRESS_LOCK:
        data = dict(_PROGRESS)
    started = data.get('started_at') or 0
    end = data.get('finished_at') or time.time()
    data['elapsed'] = int(end - started) if started else 0
    return data


def _git(args, timeout=60):
    """执行 git 命令（工作目录固定为项目根目录），失败抛出可读异常。"""
    exe = shutil.which('git')
    if not exe:
        raise RuntimeError('未安装 git，无法使用 Git 模式更新')
    # 禁止 git 弹出账号密码提示，避免后台请求挂起；代理通过环境变量注入
    env = _network_env({'GIT_TERMINAL_PROMPT': '0'})
    proc = subprocess.run([exe, '-C', APP_ROOT] + list(args), env=env,
                          capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or '').strip()
        raise RuntimeError(detail[:500] or f'git 执行失败: {" ".join(args)}')
    return (proc.stdout or '').strip()


def _has_git_repo():
    return os.path.isdir(os.path.join(APP_ROOT, '.git'))


def _update_mode():
    """决定本次更新方式：有 .git 且系统有 git 时用 git，否则用压缩包覆盖。"""
    if _has_git_repo() and shutil.which('git'):
        return 'git'
    return 'archive'


def _mode_label(mode):
    return 'Git 仓库' if mode == 'git' else '部署包'


def _read_state():
    try:
        with open(STATE_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _normalize_source(value):
    """把平台名 / 仓库 URL 统一归一化为 'github' 或 'gitee'；无法识别返回 ''。"""
    text = str(value or '').strip().lower()
    if not text:
        return ''
    if text in SOURCES:
        return text
    if 'gitee.com' in text:
        return 'gitee'
    if 'github.com' in text or 'githubusercontent.com' in text:
        return 'github'
    return ''


def get_source():
    """当前更新平台：显式配置 > 上次成功使用的平台（粘性） > 默认 GitHub。

    手动指定方式：在 instance/update_config.json 写入 {"source": "gitee"}。
    """
    configured = _normalize_source(_read_config().get('source'))
    if configured:
        return configured
    remembered = _normalize_source(_read_state().get('source'))
    return remembered or DEFAULT_SOURCE


def save_source(value):
    """保存更新平台到 instance/update_config.json（空字符串表示恢复自动）。"""
    text = str(value or '').strip()
    source = _normalize_source(text)
    if text and not source:
        raise ValueError('更新平台仅支持 github 或 gitee')
    cfg = _read_config()
    cfg['source'] = source
    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return source


def _remember_source(source):
    """记录最近成功使用的平台，让后续「检查」与「更新」都沿用同一平台。"""
    source = _normalize_source(source)
    if not source:
        return
    state = _read_state()
    if _normalize_source(state.get('source')) == source:
        return
    state['source'] = source
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _ordered_sources(primary=None):
    """平台尝试顺序：当前平台优先，另一平台仅在前者不可用时兜底。"""
    first = _normalize_source(primary) or get_source()
    return [first] + [name for name in SOURCES if name != first]


def _source_urls(source, kind):
    """取指定平台的地址列表；GitHub 额外带加速源候选，Gitee 不套用加速源。"""
    cfg = SOURCES[source]
    if kind == 'api':
        urls = [cfg['commit_api']]
    elif kind == 'git':
        urls = [cfg['git_url']]
    else:
        urls = list(cfg['archives'])
    return _with_accelerator(urls) if source == 'github' else urls


def _write_state(commit='', source=''):
    """记录一次更新的版本号，**按平台分开保存**。

    - commits: {'github': sha, 'gitee': sha}，检查更新只与同源记录比对；
    - commit 取不到时清空该平台记录，而不是拿另一平台的 sha 充数，
      避免出现「显示已最新，但文件其实是旧版」。
    """
    state = _read_state()
    src = _normalize_source(source) or get_source()
    commits = dict(state.get('commits') or {})
    if commit:
        commits[src] = commit
    else:
        commits.pop(src, None)
    state.update({'commit': commit or '', 'commits': commits, 'source': src,
                  'updated_at': _now_text()})
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _recorded_commit(state, source):
    """读取某平台已记录的版本号（兼容旧版只有单一 commit 字段的状态文件）。"""
    commits = state.get('commits') or {}
    recorded = commits.get(source) or ''
    if not recorded and _normalize_source(state.get('source')) == source:
        recorded = state.get('commit') or ''
    return recorded


def _read_config():
    """读取更新配置（代理等）；文件不存在时返回空字典。"""
    try:
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_proxy():
    """当前生效的代理地址：优先配置文件，其次系统环境变量。"""
    proxy = str(_read_config().get('proxy') or '').strip()
    if proxy:
        return proxy
    for key in ('HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY', 'http_proxy'):
        value = os.environ.get(key)
        if value:
            return value.strip()
    return ''


def normalize_proxy(value):
    """校验代理地址：留空表示不使用；支持 host:port 或 http(s)://host:port。"""
    text = str(value or '').strip()
    if not text:
        return ''
    if '://' not in text:
        text = 'http://' + text
    parsed = urlparse(text)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('代理地址格式应为 http://主机:端口')
    try:
        port = parsed.port
    except ValueError:
        raise ValueError('代理端口无效')
    if not port:
        raise ValueError('代理地址需包含端口，例如 http://127.0.0.1:7890')
    return text


def save_proxy(value):
    """保存代理地址到 instance/update_config.json（空字符串表示清除）。"""
    proxy = normalize_proxy(value)
    cfg = _read_config()
    cfg['proxy'] = proxy
    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return proxy


def get_accelerator():
    """GitHub 加速源前缀（如 https://gh-proxy.com/），空表示未启用。"""
    return str(_read_config().get('accelerator') or '').strip()


def normalize_accelerator(value):
    """校验加速源：留空表示不使用；必须以 http(s):// 开头，自动补结尾斜杠。"""
    text = str(value or '').strip()
    if not text:
        return ''
    if not text.startswith(('http://', 'https://')):
        raise ValueError('加速源需以 http:// 或 https:// 开头')
    if not urlparse(text).hostname:
        raise ValueError('加速源地址无效')
    if not text.endswith('/'):
        text += '/'
    return text


def save_accelerator(value):
    """保存加速源到 instance/update_config.json（空字符串表示清除）。"""
    accel = normalize_accelerator(value)
    cfg = _read_config()
    cfg['accelerator'] = accel
    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return accel


def _with_accelerator(urls):
    """给 GitHub 地址拼接加速源前缀，并保留原始地址作为回退候选。"""
    accel = get_accelerator()
    result = []
    for url in urls:
        if accel and ('github.com' in url or 'githubusercontent.com' in url):
            result.append(accel + url)
        result.append(url)
    return result


def test_accelerator(value=None):
    """测试加速源连通性：拉取一个公开的 GitHub 原始文件。"""
    try:
        accel = normalize_accelerator(value) if value is not None else get_accelerator()
    except ValueError as exc:
        return {'ok': False, 'message': str(exc)}
    if not accel:
        return {'ok': False, 'message': '尚未配置加速源'}
    target = accel + 'https://raw.githubusercontent.com/torvalds/linux/master/README'
    try:
        req = Request(target, headers={'User-Agent': 'BOM3-Updater'})
        with _urlopen(req, timeout=12) as resp:
            resp.read(64)
            return {'ok': True, 'message': f'加速源可用（HTTP {resp.status}）'}
    except Exception as exc:
        return {'ok': False, 'message': '加速源不可用：' + str(exc)[:150]}


def _proxy_opener(proxy):
    """构造带代理的 urllib opener。"""
    return build_opener(ProxyHandler({'http': proxy, 'https': proxy}))


def _urlopen(req, timeout=15):
    """统一外网请求入口：配置了代理时全部走代理。"""
    proxy = get_proxy()
    if proxy:
        return _proxy_opener(proxy).open(req, timeout=timeout)
    return urlopen(req, timeout=timeout)


def _network_env(extra=None):
    """构造子进程环境：注入代理变量，供 git / dulwich 使用。"""
    env = dict(os.environ, **(extra or {}))
    proxy = get_proxy()
    if proxy:
        for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy'):
            env[key] = proxy
    return env


def test_proxy(value=None):
    """测试代理连通性：以检查更新实际使用的提交接口为准。

    说明：只要收到目标站点的 HTTP 响应（包括 403 限流、404 仓库不存在），
    就说明代理转发链路正常；只有连接失败/超时才判定代理不可用。
    """
    try:
        proxy = normalize_proxy(value) if value is not None else get_proxy()
    except ValueError as exc:
        return {'ok': False, 'message': str(exc)}
    if not proxy:
        return {'ok': False, 'message': '尚未配置代理地址'}
    opener = _proxy_opener(proxy)
    headers = {'User-Agent': 'BOM3-Updater', 'Accept': 'application/json'}
    # 使用真实提交接口，避免用不存在的地址（如 /api/v5/version）造成误报
    targets = [('GitHub', GITHUB_COMMIT_API), ('Gitee', GITEE_COMMIT_API)]
    errors = []
    for label, url in targets:
        try:
            with opener.open(Request(url, headers=headers), timeout=10) as resp:
                return {'ok': True,
                        'message': f'代理可用：{label} 已连通（HTTP {resp.status}）'}
        except HTTPError as exc:
            # 能拿到状态码说明代理转发正常；403 多为共享出口 IP 触发 GitHub 限流
            if exc.code == 403 and 'rate limit' in str(exc).lower():
                return {'ok': True,
                        'message': f'代理可用：{label} 已连通（API 限流，检查更新会自动回退 Gitee）'}
            if exc.code in (401, 403, 404):
                return {'ok': True,
                        'message': f'代理可用：{label} 已连通（HTTP {exc.code}）'}
            errors.append(f'{label}: HTTP {exc.code}')
        except Exception as exc:
            errors.append(f'{label}: {str(exc)[:120]}')
    return {'ok': False, 'message': '代理不可用：' + '；'.join(errors)}


def _local_git_version():
    """读取 Git 工作区的当前提交信息；失败返回空字典。"""
    try:
        return {
            'commit': _git(['rev-parse', 'HEAD']),
            'commit_date': _git(['log', '-1', '--format=%ad',
                                 '--date=format:%Y-%m-%d %H:%M:%S']),
            'commit_message': _git(['log', '-1', '--format=%s']),
            'branch': _git(['rev-parse', '--abbrev-ref', 'HEAD']),
        }
    except Exception:
        return {}


def _local_version(mode=None):
    """当前版本信息：Git 模式取提交，部署包模式取更新状态文件。"""
    mode = mode or _update_mode()
    if mode == 'git':
        info = _local_git_version()
        if info:
            return info
    state = _read_state()
    source = get_source()
    return {'commit': _recorded_commit(state, source),
            'commit_date': state.get('updated_at', ''),
            'commit_message': f'部署包模式（覆盖更新，{SOURCES[source]["label"]} 源）',
            'branch': BRANCH}


def _fetch_remote_commit(source=None, allow_fallback=True):
    """获取远端最新提交，默认只查**当前平台**（与执行更新同一平台）。

    - source 指定平台时，只查该平台（allow_fallback 自动失效）：
      用于「下载的是哪个平台的包，就记录哪个平台的版本号」；
    - 未指定且当前平台不可达时，才回退另一平台，并通过 _remember_source
      记住这次切换，后续检查与更新都沿用新平台，不再来回跳。
    """
    if source:
        order = [_normalize_source(source) or get_source()]
    else:
        order = _ordered_sources() if allow_fallback else [get_source()]
    headers = {'User-Agent': 'BOM3-Updater', 'Accept': 'application/json'}
    for name in order:
        for api in _source_urls(name, 'api'):
            try:
                req = Request(api, headers=headers)
                with _urlopen(req, timeout=8) as resp:
                    data = json.loads(resp.read().decode('utf-8'))
                sha = data.get('sha') or ''
                commit = data.get('commit') or {}
                message = (commit.get('message') or '').splitlines()
                committer = commit.get('committer') or {}
                if sha:
                    _remember_source(name)
                    return {'commit': sha,
                            'commit_message': message[0] if message else '',
                            'commit_date': committer.get('date') or data.get('created_at', ''),
                            'source': api, 'platform': name}
            except Exception:
                continue
    return None


# ---------------------------------------------------------------- 对外信息
def get_system_info(app_config=None):
    """返回“关于”页展示的系统与版本信息（不发起网络请求）。"""
    mode = _update_mode()
    local = _local_version(mode)
    config = app_config or {}
    started = float(config.get('APP_STARTED_AT') or 0)
    db_uri = str(config.get('SQLALCHEMY_DATABASE_URI') or '')
    db_path = db_uri[len('sqlite:///'):] if db_uri.startswith('sqlite:///') else db_uri
    return {
        'app_name': '大焱资料管理系统',
        'mode': mode,
        'mode_label': _mode_label(mode),
        'repo_url': REPO_URL,
        'branch': local.get('branch') or BRANCH,
        'commit': local.get('commit', ''),
        'commit_short': (local.get('commit') or '')[:8],
        'commit_date': local.get('commit_date', ''),
        'commit_message': local.get('commit_message', ''),
        'flask_config': os.environ.get('FLASK_CONFIG', 'development'),
        'port': os.environ.get('APP_PORT', '5004'),
        'python_version': platform.python_version(),
        'platform': f'{platform.system()} {platform.release()}',
        'hostname': socket.gethostname(),
        'db_path': db_path,
        'started_at': (datetime.fromtimestamp(started).strftime('%Y-%m-%d %H:%M:%S')
                       if started else ''),
        'uptime_seconds': int(time.time() - started) if started else 0,
        'server_time': _now_text(),
        'proxy': get_proxy(),
        'accelerator': get_accelerator(),
        'update_source': get_source(),
        'update_source_label': SOURCES[get_source()]['label'],
    }


# ---------------------------------------------------------------- 检查更新
def check_update():
    """检查是否有新版本；网络异常时抛出可读异常，由路由转成提示。"""
    mode = _update_mode()
    if mode == 'git':
        return _check_git()
    return _check_archive()


def _git_fetch_any(timeout=90):
    """按当前平台优先的顺序拉取；返回 (实际使用的地址, FETCH_HEAD 提交号)。

    Git 模式的版本判断基于提交图（rev-list HEAD..FETCH_HEAD），与平台无关，
    这里沿用统一的平台顺序只是为了和部署包模式保持一致的来源偏好。
    """
    errors = []
    for name in _ordered_sources():
        for url in _source_urls(name, 'git'):
            try:
                _git(['fetch', '--prune', '--quiet', url, BRANCH], timeout=timeout)
                _remember_source(name)
                return url, _git(['rev-parse', 'FETCH_HEAD'])
            except Exception as exc:
                errors.append(f'{url} -> {exc}')
    raise RuntimeError('GitHub 与 Gitee 均无法连接：' + '；'.join(errors[-4:]))


def _check_git():
    used_url, remote = _git_fetch_any()
    behind = int(_git(['rev-list', '--count', 'HEAD..FETCH_HEAD']) or 0)
    commits = []
    if behind:
        raw = _git(['log', '--pretty=format:%h|%ad|%s',
                    '--date=format:%Y-%m-%d %H:%M', 'HEAD..FETCH_HEAD', '-10'])
        for line in raw.splitlines():
            parts = line.split('|', 2)
            if len(parts) == 3:
                commits.append({'short': parts[0], 'date': parts[1], 'message': parts[2]})
    return {
        'mode': 'git', 'mode_label': _mode_label('git'),
        'local': _local_git_version(), 'remote_commit': remote,
        'update_available': behind > 0, 'behind': behind, 'commits': commits,
        'source': used_url,
        'message': (f'发现 {behind} 个新提交' if behind else '当前已是最新版本')
                   + ('（经 Gitee 镜像获取）' if 'gitee.com' in used_url else ''),
    }


def _parse_dt(text):
    """解析远端提交时间 / 本地更新时间为 UTC；无法解析返回 None。"""
    raw = str(text or '').strip()
    if not raw:
        return None
    # GitHub: 2026-12-03T07:17:02Z；Gitee: 2026-12-02T19:38:49+08:00；
    # 本地 updated_at: 2026-12-04 10:00:00（本机时区）
    normalized = raw.replace('T', ' ').replace('Z', '+00:00')
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone(timezone.utc)


def _remote_is_newer(remote, state):
    """该平台暂无版本记录时的兜底判断：远端提交时间是否晚于本地上次更新时间。

    用于「刚切换平台」的场景：两个镜像同步有时间差，直接比对提交号必然不等，
    而远端提交时间早于上次更新，就说明这份代码本地已经覆盖过，不应再提示更新。
    """
    remote_dt = _parse_dt(remote.get('commit_date'))
    local_dt = _parse_dt(state.get('updated_at'))
    if not remote_dt or not local_dt:
        return True  # 无法判断时保守提示更新
    return remote_dt > local_dt


def _check_archive():
    state = _read_state()
    local = _local_version('archive')
    remote = _fetch_remote_commit()
    if not remote:
        label = SOURCES[get_source()]['label']
        return {
            'mode': 'archive', 'mode_label': _mode_label('archive'),
            'local': local, 'remote_commit': '', 'update_available': None,
            'behind': 0, 'commits': [],
            'platform': get_source(), 'platform_label': label,
            'message': f'无法连接 {label} 获取版本信息，可直接点击更新尝试',
        }
    platform = remote.get('platform') or get_source()
    label = SOURCES[platform]['label']
    remote_sha = remote.get('commit') or ''
    recorded = _recorded_commit(state, platform)

    if recorded:
        # 同源比对：只有本平台的提交号变了才提示更新
        available = remote_sha != recorded
        basis = ''
    elif state.get('updated_at'):
        available = _remote_is_newer(remote, state)
        basis = '（按提交时间比对）'
    else:
        available = True
        basis = ''

    if not recorded and not state.get('updated_at'):
        message = '本地未记录版本号（首次更新），建议执行一次更新'
    elif available:
        message = f'发现新版本{basis}（{label} 源）'
    else:
        message = f'当前已是最新版本{basis}（{label} 源）'
    return {
        'mode': 'archive', 'mode_label': _mode_label('archive'),
        'local': local, 'remote_commit': remote_sha,
        'remote_date': remote.get('commit_date', ''),
        'remote_message': remote.get('commit_message', ''),
        'update_available': available, 'behind': 1 if available else 0,
        'platform': platform, 'platform_label': label,
        'commits': [{'short': remote_sha[:8],
                     'date': remote.get('commit_date', ''),
                     'message': remote.get('commit_message', '')}] if available else [],
        'message': message,
    }


# ---------------------------------------------------------------- 清理旧文件
def _stale_keep(rel):
    """判断相对路径是否属于必须保留的运行数据（如上传文件）。"""
    return any(rel == keep or rel.startswith(keep + '/') for keep in _STALE_KEEP)


def _iter_managed_files():
    """遍历托管目录下的现有文件，返回相对项目根的 posix 路径集合。"""
    result = set()
    for top in _STALE_DIRS:
        base = os.path.join(APP_ROOT, top)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            # 跳过字节码缓存目录，避免无意义的删除与备份
            dirnames[:] = [d for d in dirnames if d != '__pycache__']
            for name in filenames:
                if name.endswith(('.pyc', '.pyo')):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, name), APP_ROOT)
                rel = rel.replace('\\', '/')
                if _stale_keep(rel):
                    continue
                result.add(rel)
    return result


def _prune_empty_dirs(path):
    """删除文件后自下而上清理空目录，不越过项目根目录。"""
    root = os.path.realpath(APP_ROOT)
    current = os.path.realpath(os.path.dirname(path))
    while current != root and current.startswith(root + os.sep):
        try:
            os.rmdir(current)  # 目录非空时抛 OSError，正好停止上溯
        except OSError:
            break
        current = os.path.dirname(current)


def _remove_paths(rels, stamp, progress=None, base=90, span=4):
    """备份后删除指定旧文件，返回删除统计（失败项不抛出，交由调用方汇总）。"""
    report = progress or (lambda *args, **kwargs: None)
    backup_dir = os.path.join(APP_ROOT, 'backups', f'auto_update_{stamp}', 'removed')
    removed, failed, errors = [], [], []
    backup_bytes = 0
    total = len(rels) or 1
    for idx, rel in enumerate(rels, 1):
        dst = os.path.join(APP_ROOT, *rel.split('/'))
        try:
            if not os.path.isfile(dst):
                continue
            # 删除前备份，便于更新异常时回退
            if backup_bytes < _BACKUP_LIMIT:
                backup_path = os.path.join(backup_dir, *rel.split('/'))
                os.makedirs(os.path.dirname(backup_path), exist_ok=True)
                shutil.copy2(dst, backup_path)
                backup_bytes += os.path.getsize(dst)
            os.remove(dst)
            _prune_empty_dirs(dst)
            removed.append(rel)
        except Exception as exc:
            failed.append(rel)
            if len(errors) < 10:
                errors.append(f'{rel}: {exc}')
        if idx % 5 == 0 or idx == total:
            report('apply', base + int(span * idx / total),
                   f'正在清理旧文件 {idx}/{total}')
    return {'removed': removed[:300], 'removed_count': len(removed),
            'remove_failed': failed, 'remove_errors': errors,
            'removed_backup': backup_dir if backup_bytes else ''}


def _remove_stale_files(source_files, stamp, progress=None, base=90, span=4):
    """删除目标目录中「源仓库已不存在」的文件（仅限托管目录）。"""
    stale = sorted(_iter_managed_files() - set(source_files))
    if not stale:
        return {'removed': [], 'removed_count': 0, 'remove_failed': [],
                'remove_errors': [], 'removed_backup': ''}
    return _remove_paths(stale, stamp, progress=progress, base=base, span=span)


def _cleanup_git_stale(stamp, progress=None, base=88, span=4):
    """Git 模式清理：删除托管目录内「未跟踪且未被忽略」的残留文件。

    git merge 只删除已跟踪文件；历史上通过部署包覆盖产生、从未入库的旧模板
    属于未跟踪文件，需要在这里单独清理。--exclude-standard 保证被 .gitignore
    忽略的运行数据（static/uploads、离线依赖包）不受影响。
    """
    empty = {'removed': [], 'removed_count': 0, 'remove_failed': [],
             'remove_errors': [], 'removed_backup': ''}
    try:
        out = _git(['ls-files', '--others', '--exclude-standard', '-z', '--']
                   + list(_STALE_DIRS), timeout=60)
    except Exception:
        # 清理失败不影响更新本身，下次更新会再次尝试
        return empty
    rels = []
    for rel in out.split('\0'):
        rel = rel.strip().replace('\\', '/')
        if not rel or '__pycache__' in rel.split('/'):
            continue
        if rel.endswith(('.pyc', '.pyo')) or _stale_keep(rel):
            continue
        rels.append(rel)
    if not rels:
        return empty
    return _remove_paths(sorted(set(rels)), stamp,
                         progress=progress, base=base, span=span)


def _cleanup_note(stats):
    """把清理结果拼成消息后缀（供前端提示与更新历史展示）。"""
    count = stats.get('removed_count') or 0
    failed = len(stats.get('remove_failed') or [])
    note = ''
    if count:
        note += f'，清理旧文件 {count} 个'
    if failed:
        note += f'，{failed} 个旧文件清理失败'
    return note


# ---------------------------------------------------------------- 执行更新
def perform_update(progress=None):
    """执行更新（Git 快进合并 或 压缩包覆盖），返回更新结果；不负责重启。

    progress: 可选回调 (stage, percent, message)，用于向页面汇报进度。
    """
    if not _UPDATE_LOCK.acquire(blocking=False):
        raise RuntimeError('已有更新任务正在执行，请稍后再试')
    try:
        report = progress or (lambda *args, **kwargs: None)
        report('check', 5, '校验运行环境...')
        if _update_mode() == 'git':
            result = _update_git(report)
            result['mode'] = 'git'
        else:
            result = _update_archive(report)
            result['mode'] = 'archive'
        result['mode_label'] = _mode_label(result['mode'])
        result['finished_at'] = _now_text()
        return result
    finally:
        _UPDATE_LOCK.release()


def _update_git(progress=None):
    report = progress or (lambda *args, **kwargs: None)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    before = _git(['rev-parse', 'HEAD'])
    report('download', 25, '正在从远端拉取最新代码...')
    used_url, remote = _git_fetch_any(timeout=180)
    if before == remote:
        # 已是最新也要清理：让老版本残留（未入库的旧模板）在一次点击内被处理
        report('apply', 88, '当前已是最新版本，正在清理历史残留文件...')
        cleaned = _cleanup_git_stale(stamp, progress=report, base=90, span=4)
        return {'updated': False, 'from': before, 'to': before, 'file_count': 0,
                'files': [], 'source': used_url,
                'message': '当前已是最新版本，无需更新' + _cleanup_note(cleaned),
                **cleaned}
    report('apply', 60, '正在快进合并本地代码...')
    try:
        _git(['merge', '--ff-only', 'FETCH_HEAD'], timeout=120)
    except RuntimeError as exc:
        raise RuntimeError(f'自动合并失败（可能存在本地修改或分支冲突）：{exc}')
    after = _git(['rev-parse', 'HEAD'])
    changed = [line for line in _git(['diff', '--name-only', before, after]).splitlines() if line]
    report('apply', 88, '正在清理源中已删除的旧文件...')
    cleaned = _cleanup_git_stale(stamp, progress=report, base=90, span=4)
    report('apply', 95, f'代码合并完成，共 {len(changed)} 个文件变更')
    return {'updated': True, 'from': before, 'to': after,
            'file_count': len(changed), 'files': changed[:300], 'source': used_url,
            'message': f'更新成功，共 {len(changed)} 个文件变更' + _cleanup_note(cleaned),
            **cleaned}


def _download(url, dest, timeout=180, progress=None, base=10, span=45):
    """下载更新包到本地文件；progress(stage, percent, message) 汇报下载进度。"""
    req = Request(url, headers={'User-Agent': 'BOM3-Updater'})
    with _urlopen(req, timeout=timeout) as resp, open(dest, 'wb') as out:
        total = int(resp.headers.get('Content-Length') or 0)
        done = 0
        last_percent = -1
        while True:
            chunk = resp.read(64 * 1024)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if progress and total:
                percent = base + int(span * done / total)
                if percent != last_percent:
                    last_percent = percent
                    progress('download', percent,
                             f'正在下载更新包 {done // 1024}KB / {total // 1024}KB')
            elif progress and done and done // (512 * 1024) != last_percent:
                last_percent = done // (512 * 1024)
                progress('download', base + span // 3,
                         f'正在下载更新包 {done // 1024}KB ...')
    if progress:
        progress('download', base + span, '更新包下载完成')


def _safe_extract(tar, dest):
    """安全解压：拒绝绝对路径、父级穿越与链接文件，避免写入目录之外。"""
    root = os.path.realpath(dest)
    for member in tar.getmembers():
        target = os.path.realpath(os.path.join(dest, member.name))
        if target != root and not target.startswith(root + os.sep):
            continue
        if member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
            continue
        if member.isdir():
            os.makedirs(target, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        src = tar.extractfile(member)
        if not src:
            continue
        with src, open(target, 'wb') as out:
            shutil.copyfileobj(src, out)


def _overlay_source(src_root, stamp, progress=None, base=70, span=20):
    """把解压出的源码覆盖到项目目录，保留运行数据并备份被覆盖文件。"""
    report = progress or (lambda *args, **kwargs: None)
    backup_dir = os.path.join(APP_ROOT, 'backups', f'auto_update_{stamp}')
    root_real = os.path.realpath(src_root)
    plan = []
    skipped = 0
    for dirpath, dirnames, filenames in os.walk(src_root):
        # 仅跳过顶层的数据/环境目录，避免误伤 static/dist 之类的子目录
        if os.path.realpath(dirpath) == root_real:
            dirnames[:] = [d for d in dirnames if d not in _SKIP_TOP]
        for name in filenames:
            src = os.path.join(dirpath, name)
            rel = os.path.relpath(src, src_root).replace('\\', '/')
            top = rel.split('/', 1)[0]
            if (top in _SKIP_TOP or name in _SKIP_FILES
                    or name.startswith('.env') or name.startswith('server-')):
                skipped += 1
                continue
            plan.append((src, rel))

    copied = failed = 0
    backup_bytes = 0
    errors = []
    total = len(plan) or 1
    for idx, (src, rel) in enumerate(plan, 1):
        dst = os.path.join(APP_ROOT, *rel.split('/'))
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            # 覆盖前备份原文件，便于更新异常时回退
            if os.path.exists(dst) and backup_bytes < _BACKUP_LIMIT:
                backup_path = os.path.join(backup_dir, *rel.split('/'))
                os.makedirs(os.path.dirname(backup_path), exist_ok=True)
                shutil.copy2(dst, backup_path)
                backup_bytes += os.path.getsize(dst)
            shutil.copy2(src, dst)
            if dst.endswith('.sh') and os.name != 'nt':
                os.chmod(dst, 0o755)
            copied += 1
        except Exception as exc:
            failed += 1
            if len(errors) < 10:
                errors.append(f'{rel}: {exc}')
        if idx % 5 == 0 or idx == total:
            report('apply', base + int(span * idx / total),
                   f'正在替换文件 {idx}/{total}')
    stats = {'copied': copied, 'skipped': skipped, 'failed': failed,
             'errors': errors, 'backup_dir': backup_dir if backup_bytes else ''}
    # 覆盖只能新增/更新文件：源仓库中已删除的旧文件（如废弃模板）需单独清理
    stats.update(_remove_stale_files({rel for _, rel in plan}, stamp,
                                     progress=report, base=base + span, span=4))
    return stats


def _git_clone(url, dest, timeout=300):
    """浅克隆仓库到指定目录，返回 HEAD 提交号（公开仓库无需账号）。"""
    exe = shutil.which('git')
    if not exe:
        raise RuntimeError('未安装 git')
    env = _network_env({'GIT_TERMINAL_PROMPT': '0'})
    proc = subprocess.run(
        [exe, 'clone', '--depth', '1', '--single-branch', '--branch', BRANCH, url, dest],
        capture_output=True, text=True, timeout=timeout, env=env)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or '').strip()
        raise RuntimeError(detail[:300] or 'git clone 失败')
    head = subprocess.run([exe, '-C', dest, 'rev-parse', 'HEAD'],
                          capture_output=True, text=True, timeout=30, env=env)
    return (head.stdout or '').strip()


def _dulwich_clone(url, dest, timeout=600):
    """纯 Python 克隆（无需系统 git）：依赖 dulwich，公开仓库可匿名拉取。"""
    try:
        from dulwich import porcelain
    except Exception:
        raise RuntimeError('服务器未安装 git，也未安装 dulwich')
    with open(os.devnull, 'wb') as devnull:
        # dulwich 读取 https_proxy/http_proxy/all_proxy 环境变量
        proxy = get_proxy()
        saved = {}
        if proxy:
            for key in ('https_proxy', 'http_proxy', 'all_proxy'):
                saved[key] = os.environ.get(key)
                os.environ[key] = proxy
        try:
            repo = porcelain.clone(url, dest, depth=1, branch=BRANCH.encode('utf-8'),
                                   errstream=devnull)
        finally:
            for key, old in saved.items():
                if old is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = old
    return repo.head().decode('ascii')


def _clone_repo(url, dest, timeout=300):
    """优先系统 git；缺失时回退 dulwich。返回 HEAD 提交号。"""
    if shutil.which('git'):
        return _git_clone(url, dest, timeout=timeout)
    return _dulwich_clone(url, dest, timeout=timeout)


def _update_via_clone(report, stamp):
    """git 浅克隆后覆盖源码：当前平台优先，仅在其不可用时才切换另一平台。

    返回的 commit 来自实际克隆的那个仓库，与 source 同源，
    因此写入版本记录时不会出现「文件来自 A 平台、版本号却是 B 平台」。
    """
    temp_dir = tempfile.mkdtemp(prefix='bom3_clone_')
    errors = []
    try:
        for name in _ordered_sources():
            for url in _source_urls(name, 'git'):
                dest = os.path.join(temp_dir, 'repo')
                shutil.rmtree(dest, ignore_errors=True)
                try:
                    report('download', 30,
                           f'正在从 {SOURCES[name]["label"]} 拉取源码...')
                    commit = _clone_repo(url, dest)
                    report('apply', 70, '正在替换源码文件...')
                    stats = _overlay_source(dest, stamp, progress=report)
                    stats.update({'commit': commit, 'source': url, 'platform': name})
                    _remember_source(name)
                    return stats
                except Exception as exc:
                    errors.append(f'{url} -> {exc}')
        raise RuntimeError('；'.join(errors[-2:]))
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _detect_package(path):
    """识别下载内容格式（gzip/zip）；被登录页或网关拦截时给出可读原因。"""
    try:
        with open(path, 'rb') as f:
            magic = f.read(4)
    except OSError as exc:
        raise RuntimeError(f'读取更新包失败：{exc}')
    if magic[:2] == b'\x1f\x8b':
        return 'gzip'
    if magic[:2] == b'PK':
        return 'zip'
    with open(path, 'rb') as f:
        preview = f.read(160).decode('utf-8', 'ignore').replace('\n', ' ')
    raise RuntimeError('下载内容不是压缩包（可能被登录页/网关拦截）：' + preview[:120])


def _safe_extract_zip(zf, dest):
    """安全解压 zip：拒绝路径穿越。"""
    root = os.path.realpath(dest)
    for info in zf.infolist():
        target = os.path.realpath(os.path.join(dest, info.filename))
        if target != root and not target.startswith(root + os.sep):
            continue
        if info.is_dir():
            os.makedirs(target, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with zf.open(info) as src, open(target, 'wb') as out:
            shutil.copyfileobj(src, out)


def _archive_result(before, stats, commit, source):
    """统一整理覆盖更新的结果。"""
    if stats['failed'] and not stats['copied']:
        raise RuntimeError('更新写入失败：' + '；'.join(stats['errors'][:3]))
    platform = _normalize_source(source)
    label = SOURCES[platform]['label'] if platform else ''
    msg = f"更新完成：覆盖 {stats['copied']} 个文件"
    if label:
        msg += f'（{label} 源）'
    if not commit:
        msg += '；未能确认版本号，下次检查将按提交时间比对'
    if stats['failed']:
        msg += f"，{stats['failed']} 个文件写入失败（可能被占用）"
    msg += _cleanup_note(stats)
    return {'updated': True, 'from': before, 'commit': commit,
            'file_count': stats['copied'], 'failed': stats['failed'],
            'errors': stats['errors'], 'backup_dir': stats['backup_dir'],
            'removed': stats.get('removed', []),
            'removed_count': stats.get('removed_count', 0),
            'remove_failed': stats.get('remove_failed', []),
            'removed_backup': stats.get('removed_backup', ''),
            'source': source, 'platform': platform, 'message': msg}


def _update_archive(progress=None):
    report = progress or (lambda *args, **kwargs: None)
    before = _recorded_commit(_read_state(), get_source())
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    failures = []

    # 1) 优先克隆仓库：公开仓库无需账号，且不受归档页反爬影响
    can_clone = bool(shutil.which('git'))
    if not can_clone:
        try:
            import dulwich  # noqa: F401  纯 Python git，作为无 git 环境的回退
            can_clone = True
        except Exception:
            can_clone = False
    if can_clone:
        try:
            stats = _update_via_clone(report, stamp)
            _write_state(stats.get('commit', ''), stats.get('source', ''))
            return _archive_result(before, stats, stats.get('commit', ''),
                                   stats.get('source', ''))
        except Exception as exc:
            failures.append('git 拉取失败: ' + str(exc))
            report('download', 10, 'git 拉取失败，尝试下载压缩包...')
    else:
        failures.append('服务器未安装 git，也未安装 dulwich（可执行 pip install dulwich）')

    # 2) 回退 HTTP 压缩包（tar.gz / zip），并校验文件头防止保存到登录页
    temp_dir = tempfile.mkdtemp(prefix='bom3_update_')
    try:
        for name in _ordered_sources():
            for url in _source_urls(name, 'archive'):
                pkg = os.path.join(temp_dir, 'update.pkg')
                try:
                    report('download', 10,
                           f'正在从 {SOURCES[name]["label"]} 下载更新包...')
                    _download(url, pkg, progress=report, base=10, span=45)
                    kind = _detect_package(pkg)
                    report('extract', 58, '正在解压并校验更新包...')
                    if kind == 'gzip':
                        with tarfile.open(pkg, 'r:gz') as tar:
                            _safe_extract(tar, temp_dir)
                    else:
                        import zipfile
                        with zipfile.ZipFile(pkg) as zf:
                            _safe_extract_zip(zf, temp_dir)
                    # 压缩包内通常只有一层仓库目录
                    entries = [e for e in os.listdir(temp_dir)
                               if os.path.isdir(os.path.join(temp_dir, e))]
                    if len(entries) != 1:
                        raise RuntimeError('更新包结构异常：未找到唯一的源码根目录')
                    src_root = os.path.join(temp_dir, entries[0])
                    report('apply', 70, '正在替换源码文件...')
                    stats = _overlay_source(src_root, stamp, progress=report)
                    # 版本号必须取自**同一个平台**：压缩包本身不含提交号，
                    # 若拿另一平台 API 的 sha 充数，会出现「显示已最新、文件却是旧版」
                    remote = _fetch_remote_commit(source=name) or {}
                    commit = remote.get('commit', '')
                    _write_state(commit, name)
                    _remember_source(name)
                    return _archive_result(before, stats, commit, url)
                except Exception as exc:
                    failures.append(f'{url} -> {exc}')
                    try:
                        os.remove(pkg)
                    except OSError:
                        pass
        raise RuntimeError('更新包获取失败：' + '；'.join(failures[-3:]))
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


# ---------------------------------------------------------------- 自动重启
def _launch_argv():
    """复用当前启动命令（如 python app.py），保证重启后运行方式一致。"""
    argv = list(sys.argv) or ['app.py']
    entry = argv[0]
    if not os.path.isabs(entry):
        candidate = os.path.join(APP_ROOT, entry)
        if os.path.exists(candidate):
            argv[0] = candidate
    return argv


def schedule_restart(delay=2.0):
    """安排重启：由独立助手进程等待本进程退出后重新拉起服务。

    开发模式（Werkzeug 热重载）下工作进程退出即可由父进程自动重启，无需助手。
    返回 (是否成功, 提示信息)。
    """
    if os.environ.get('WERKZEUG_RUN_MAIN') == 'true':
        threading.Timer(delay, lambda: os._exit(0)).start()
        return True, '开发模式：已交由热重载自动重启'

    helper = os.path.join(APP_ROOT, 'scripts', 'restart_helper.py')
    if not os.path.exists(helper):
        return False, '缺少 scripts/restart_helper.py，请手动执行 bash start.sh'

    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        job_path = os.path.join(LOG_DIR, f'restart_job_{int(time.time())}.json')
        job = {
            'pid': os.getpid(),
            'app_dir': APP_ROOT,
            'python': sys.executable,
            'argv': _launch_argv(),
            'log': os.path.join(LOG_DIR, 'update_restart.log'),
        }
        with open(job_path, 'w', encoding='utf-8') as f:
            json.dump(job, f, ensure_ascii=False)

        popen_kwargs = {'cwd': APP_ROOT, 'stdout': subprocess.DEVNULL,
                        'stderr': subprocess.DEVNULL, 'close_fds': True}
        if os.name == 'nt':
            popen_kwargs['creationflags'] = (subprocess.DETACHED_PROCESS
                                             | subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            popen_kwargs['start_new_session'] = True
        subprocess.Popen([sys.executable, helper, job_path], **popen_kwargs)
    except Exception as exc:
        return False, f'重启助手启动失败：{exc}'

    threading.Timer(delay, lambda: os._exit(0)).start()
    return True, f'服务将在约 {int(delay)} 秒后自动重启'


# ---------------------------------------------------------------- 更新任务（异步 + 进度）
def start_update_async():
    """启动后台更新线程并立即返回，前端轮询 /api/about/update/status 获取进度。"""
    with _PROGRESS_LOCK:
        if _PROGRESS.get('running'):
            raise RuntimeError('已有更新任务正在进行，请稍候')
        _PROGRESS.update({
            'running': True, 'stage': 'check', 'percent': 2,
            'message': '校验运行环境...', 'started_at': time.time(),
            'finished_at': 0.0, 'error': '', 'result': None,
        })
    threading.Thread(target=_run_update_task, name='bom3-updater', daemon=True).start()


def _run_update_task():
    """更新线程：执行更新 → 记录历史 → 安排重启（失败时保留错误信息）。"""
    try:
        result = perform_update(progress=_set_progress)
        if result.get('updated'):
            _record_update_history(result)
            _set_progress('restart', 95, '更新完成，正在重启服务...', result=result)
            ok, message = schedule_restart()
            if not ok:
                # 文件已替换但自动重启没起来：标记 restart_required，
                # 前端据此显示“需要重启”，避免静默停在 100% 却不生效
                result = dict(result, restart_required=True, restart_error=message)
                _set_progress('done', 100,
                              '更新完成，但服务未能自动重启，请执行 bash start.sh --restart 后刷新页面',
                              running=False, result=result, error=message)
        else:
            _set_progress('done', 100, result.get('message') or '已是最新版本',
                          running=False, result=result)
    except Exception as exc:
        _set_progress('error', 0, f'更新失败：{exc}', running=False, error=str(exc))


# ---------------------------------------------------------------- 历史记录
def _short(commit):
    return (commit or '')[:8]


def _read_history():
    try:
        with open(HISTORY_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _record_update_history(result):
    """把本次更新写入本机更新历史（最多保留 20 条）。"""
    _CHANGE_CACHE.update({'ts': 0.0, 'data': None})
    try:
        entry = {
            'time': _now_text(),
            'mode': result.get('mode', ''),
            'mode_label': result.get('mode_label', ''),
            'from': _short(result.get('from', '')),
            'to': _short(result.get('to') or result.get('commit', '')),
            'file_count': result.get('file_count', 0),
            'message': result.get('message', ''),
            'source': result.get('source', ''),
        }
        items = _read_history()
        items.insert(0, entry)
        os.makedirs(os.path.dirname(HISTORY_FILE), exist_ok=True)
        with open(HISTORY_FILE, 'w', encoding='utf-8') as f:
            json.dump(items[:20], f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_update_history():
    """本机执行过的更新记录（新→旧）。"""
    return _read_history()


def _fetch_remote_commits(limit=30):
    """通过 API 获取远端提交列表（GitHub 不通回退 Gitee）。"""
    headers = {'User-Agent': 'BOM3-Updater', 'Accept': 'application/json'}
    apis = [(u, 'GitHub') for u in _with_accelerator([
        f'https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}'
        f'/commits?sha={BRANCH}&per_page={limit}'])] + [
        (f'https://gitee.com/api/v5/repos/{GITHUB_OWNER}/{GITHUB_REPO}'
         f'/commits?sha={BRANCH}&per_page={limit}', 'Gitee'),
    ]
    for api, label in apis:
        try:
            req = Request(api, headers=headers)
            with _urlopen(req, timeout=10) as resp:
                rows = json.loads(resp.read().decode('utf-8'))
            commits = []
            for row in rows if isinstance(rows, list) else []:
                commit = row.get('commit') or {}
                message = (commit.get('message') or '').splitlines()
                commits.append({
                    'short': (row.get('sha') or '')[:8],
                    'date': (commit.get('author') or {}).get('date', '')[:19].replace('T', ' '),
                    'message': message[0] if message else '',
                })
            if commits:
                return commits, label
        except Exception:
            continue
    return [], ''


def get_change_history(limit=30):
    """变更修复历史：优先本地 Git 日志，部署包模式回退远端 API。"""
    mode = _update_mode()
    if mode == 'git':
        try:
            raw = _git(['log', f'-{limit}', '--pretty=format:%h|%ad|%s',
                        '--date=format:%Y-%m-%d %H:%M'], timeout=30)
            changes = []
            for line in raw.splitlines():
                parts = line.split('|', 2)
                if len(parts) == 3:
                    changes.append({'short': parts[0], 'date': parts[1], 'message': parts[2]})
            if changes:
                return {'source': 'git', 'source_label': '本地 Git 提交',
                        'changes': changes, 'updates': get_update_history()}
        except Exception:
            pass

    # 远端历史缓存 5 分钟，避免每次打开页面都等待网络超时
    if _CHANGE_CACHE['data'] and time.time() - _CHANGE_CACHE['ts'] < 300:
        data = dict(_CHANGE_CACHE['data'])
        data['updates'] = get_update_history()
        return data

    changes, label = _fetch_remote_commits(limit)
    data = {
        'source': 'api' if changes else 'none',
        'source_label': f'{label} 提交记录' if changes else '',
        'changes': changes,
        'updates': get_update_history(),
        'message': '' if changes else '暂时无法获取远端提交记录（网络不可达）',
    }
    if changes:
        _CHANGE_CACHE.update({'ts': time.time(), 'data': dict(data)})
    return data
