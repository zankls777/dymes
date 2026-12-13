"""旧版本自动冻结服务。

功能：
  1. 复用手动冻结逻辑：按品番分组，冻结 EO 旧版本文件并同步明细冻结状态
  2. 配置持久化（instance/auto_freeze_config.json）：enabled / interval_days / last_run
  3. 后台守护线程：按 30 天周期检查并执行，首次运行错峰避免影响启动预热
  4. 执行历史（instance/auto_freeze_history.json，保留最近 100 条）
"""
import json
import logging
import os
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta

from db import db
from utils.eo_utils import parse_eo, compare_eo
from utils.time_utils import get_utc8_time

logger = logging.getLogger('auto_freeze_service')

_INSTANCE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance')
CONFIG_FILE = os.path.join(_INSTANCE_DIR, 'auto_freeze_config.json')
HISTORY_FILE = os.path.join(_INSTANCE_DIR, 'auto_freeze_history.json')

DEFAULT_INTERVAL_DAYS = 30
CHECK_INTERVAL_SECONDS = 300
HISTORY_LIMIT = 100
AUTO_FREEZE_REASON_PREFIX = '自动冻结：'


def _read_json(path, default):
    """读取 JSON 配置，文件缺失或损坏时返回默认值。"""
    try:
        if os.path.exists(path):
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
    except Exception as exc:
        logger.warning('读取自动冻结配置失败: %s', exc)
    return default


def _write_json(path, data):
    """写入 JSON 配置（原子替换）。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = path + '.tmp'
    with open(tmp_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def get_config():
    """返回自动冻结配置，缺失字段使用默认值补齐。"""
    config = dict(_read_json(CONFIG_FILE, {}))
    config['enabled'] = bool(config.get('enabled', False))
    try:
        config['interval_days'] = max(1, int(config.get('interval_days', DEFAULT_INTERVAL_DAYS)))
    except (TypeError, ValueError):
        config['interval_days'] = DEFAULT_INTERVAL_DAYS
    config['last_run'] = config.get('last_run') or None
    return config


def save_config(updates):
    """合并更新配置并落盘。"""
    config = get_config()
    config.update(updates or {})
    _write_json(CONFIG_FILE, config)
    return config


def get_history(limit=20):
    """返回最近的自动冻结执行记录。"""
    try:
        limit = max(1, min(200, int(limit)))
    except (TypeError, ValueError):
        limit = 20
    history = _read_json(HISTORY_FILE, {})
    records = history.get('records', [])
    return records[:limit] if isinstance(records, list) else []


def _append_history(record):
    """追加执行记录，仅保留最近 HISTORY_LIMIT 条。"""
    history = _read_json(HISTORY_FILE, {})
    records = history.get('records', [])
    if not isinstance(records, list):
        records = []
    records.insert(0, record)
    _write_json(HISTORY_FILE, {'records': records[:HISTORY_LIMIT]})


def get_next_run_info():
    """返回前端展示用的调度状态。"""
    config = get_config()
    last_run = None
    if config.get('last_run'):
        try:
            last_run = datetime.fromisoformat(config['last_run'])
        except (TypeError, ValueError):
            last_run = None
    interval_days = config['interval_days']
    next_run = last_run + timedelta(days=interval_days) if last_run else None
    return {
        'enabled': config['enabled'],
        'interval_days': interval_days,
        'last_run': config['last_run'],
        'next_run': next_run.isoformat(sep=' ') if next_run else None,
        'history': get_history(limit=5),
    }


def _build_groups():
    """按品番分组获取活跃且有 EO 的文件。"""
    from models.file_info import FileInfo

    active_files = FileInfo.query.filter(
        FileInfo.is_frozen == False,
        FileInfo.first_subpno.isnot(None),
        FileInfo.first_subpno != '',
        FileInfo.eo.isnot(None),
        FileInfo.eo != '',
    ).all()

    groups = defaultdict(list)
    for file_info in active_files:
        groups[file_info.first_subpno].append(file_info)
    return groups


def freeze_old_versions(frozen_by=None, auto=False):
    """冻结同品番下 EO 较旧的文件。

    Args:
        frozen_by: 冻结操作人用户 ID；定时任务传 None。
        auto: 是否自动冻结，决定冻结原因文案与审计描述。

    Returns:
        dict: 冻结结果统计。
    """
    from routes import sync_freeze_status_to_data_batch
    from query_cache import query_cache_manager

    groups = _build_groups()
    reason_prefix = AUTO_FREEZE_REASON_PREFIX if auto else ''
    now = get_utc8_time()

    frozen_count = 0
    skipped_count = 0
    groups_processed = 0
    details = []
    to_sync_filenames = []

    def get_eo_sort_key(file_info):
        parsed = parse_eo(file_info.eo)
        return parsed if parsed is not None else (999, 999)

    for subpno, files in groups.items():
        if len(files) <= 1:
            skipped_count += len(files)
            continue

        sorted_files = sorted(files, key=get_eo_sort_key)
        latest_file = sorted_files[-1]
        for old_file in sorted_files[:-1]:
            # compare_eo(latest, old) > 0 表示最新 EO 严格大于旧 EO，才需要冻结
            # 无法解析或相等时不冻结，避免误伤
            eo_compare = compare_eo(latest_file.eo, old_file.eo)
            if eo_compare is None or eo_compare <= 0:
                continue
            old_file.is_frozen = True
            old_file.frozen_at = now
            old_file.frozen_by = frozen_by
            old_file.frozen_reason = (
                f'{reason_prefix}EO版本 {latest_file.eo} 为当前最新版本，'
                f'此版本({old_file.eo})自动冻结'
            )
            frozen_count += 1
            to_sync_filenames.append(old_file.filename)
            details.append({
                'file': old_file.filename,
                'eo': old_file.eo,
                'latest_eo': latest_file.eo,
                'subpno': subpno,
            })
        groups_processed += 1

    result = {
        'success': True,
        'frozen_count': frozen_count,
        'groups_processed': groups_processed,
        'skipped_count': skipped_count,
        'details': details[:20],
    }

    if frozen_count == 0:
        return result

    sync_freeze_status_to_data_batch(to_sync_filenames, True, frozen_by)
    db.session.commit()
    query_cache_manager.invalidate_list_cache()

    try:
        from utils.operation_logger import log_action
        from models.operation_log import OperationType, TargetType

        prefix = '自动冻结历史旧版本' if auto else '批量冻结历史旧版本'
        log_action(
            OperationType.FREEZE_OLD_VERSIONS,
            f'{prefix}文件 {frozen_count} 个（涉及 {groups_processed} 个品番组）',
            TargetType.FILE,
            None,
            f'{frozen_count}个旧版本文件',
        )
    except Exception as exc:
        logger.warning('记录冻结旧版本日志失败: %s', exc)

    return result


def run_auto_freeze_once():
    """执行一次自动冻结并持久化运行记录。"""
    started_at = get_utc8_time()
    record = {
        'started_at': started_at.isoformat(sep=' '),
        'status': 'success',
        'frozen_count': 0,
        'groups_processed': 0,
        'error': None,
    }

    try:
        result = freeze_old_versions(frozen_by=None, auto=True)
        record['frozen_count'] = result.get('frozen_count', 0)
        record['groups_processed'] = result.get('groups_processed', 0)
        logger.info(
            '自动冻结旧版本完成: 冻结 %s 个文件，涉及 %s 个品番组',
            record['frozen_count'], record['groups_processed'],
        )
    except Exception as exc:
        db.session.rollback()
        record['status'] = 'failed'
        record['error'] = str(exc)
        logger.error('自动冻结旧版本失败: %s', exc, exc_info=True)

    finally:
        record['finished_at'] = get_utc8_time().isoformat(sep=' ')
        save_config({'last_run': record['finished_at']})
        _append_history(record)

    return record


def _should_run(config):
    """判断是否到达执行时间。"""
    if not config.get('enabled'):
        return False
    last_run = config.get('last_run')
    if not last_run:
        return True
    try:
        last_run_dt = datetime.fromisoformat(last_run)
    except (TypeError, ValueError):
        return True
    return get_utc8_time() - last_run_dt >= timedelta(days=config['interval_days'])


def start_scheduler(app, initial_delay_seconds=300):
    """启动自动冻结守护线程（默认启动 5 分钟后首次检查）。"""
    def _worker():
        time.sleep(initial_delay_seconds)
        while True:
            try:
                with app.app_context():
                    config = get_config()
                    if _should_run(config):
                        run_auto_freeze_once()
            except Exception as exc:
                logger.warning('自动冻结调度异常(下一周期重试): %s', exc, exc_info=True)
            finally:
                time.sleep(CHECK_INTERVAL_SECONDS)

    thread = threading.Thread(target=_worker, name='auto-freeze', daemon=True)
    thread.start()
    logger.info(
        '自动冻结调度线程已启动(周期 %s 天，首次 %s 秒后检查)',
        DEFAULT_INTERVAL_DAYS, initial_delay_seconds,
    )
    return thread
