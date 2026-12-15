"""从 instance/backups/ 恢复 BOM3 数据库（单入口、零歧义）。

用法：
    1) 把生产备份 .db 拷贝到 instance/backups/ 目录
    2) 确保该目录下只有这一个 .db 文件（有多个或零个都禁止恢复）
    3) 在项目根目录执行：python restore_db_local.py
       脚本会打印快照信息，输入 y 确认后执行恢复

流程：快照校验 → 当前 app.db 自动备份到 instance/恢复前本地备份_时间戳.db
     → SQLite 在线覆盖 → 结构升级 → 默认数据初始化。

注意：恢复前请先停止正在运行的服务（python app.py / waitress），
     否则数据库被占用会失败。
脚本路径基于项目根目录推导，不写死绝对路径。
"""
import os
import sqlite3
import sys
from datetime import datetime

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from data_management_service import _validate_snapshot, get_db_path  # noqa: E402
from app_factory import create_app  # noqa: E402

# 唯一扫描目录：生产快照必须扔这里，脚本只扫这一处
_BACKUP_DIR = os.path.join(PROJECT_ROOT, 'instance', 'backups')


def _human(size):
    """字节数转易读字符串。"""
    return f"{size / 1024 / 1024:.1f} MB"


def _resolve_snapshot():
    """从唯一扫描目录解析出快照。

    规则：目录必须存在，且其中有且仅有一个 .db 文件（排除 app.db 和项目自己的回滚）。
    任何不满足都中止，不做任何猜测。
    """
    if not os.path.isdir(_BACKUP_DIR):
        os.makedirs(_BACKUP_DIR, exist_ok=True)
        print(f"[禁止] 目录不存在，已自动创建：{_BACKUP_DIR}")
        print("       请把生产备份 .db 放进去（确保只有这一个 .db）后重新执行。")
        sys.exit(1)

    all_db = []
    for name in sorted(os.listdir(_BACKUP_DIR)):
        if not name.lower().endswith('.db'):
            continue
        full = os.path.join(_BACKUP_DIR, name)
        if not os.path.isfile(full):
            continue
        # 排除项目自己的 app.db 与自动回滚备份
        if name == 'app.db' or name.startswith('恢复前'):
            continue
        all_db.append(full)

    if len(all_db) == 0:
        print(f"[禁止] {_BACKUP_DIR} 下没有 .db 备份文件")
        print("       请把生产快照拷贝进去（确保目录里只有这一个 .db）后重新执行。")
        sys.exit(1)
    if len(all_db) > 1:
        print(f"[禁止] {_BACKUP_DIR} 下存在 {len(all_db)} 个 .db，无法确定恢复哪一个：")
        for p in all_db:
            stat = os.stat(p)
            when = datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M:%S')
            print(f"       - {os.path.basename(p)}  {_human(stat.st_size)}  {when}")
        print("       请移走多余的备份，只保留一个 .db 后重新执行。")
        sys.exit(1)

    return all_db[0]


def _copy_with_progress(src_path, dst_path, total=None):
    """分块复制文件并打印进度百分比，返回目标路径。"""
    total = total if total is not None else os.path.getsize(src_path)
    chunk = 4 * 1024 * 1024  # 4MB
    copied = 0
    last_pct = -1
    with open(src_path, 'rb') as fsrc, open(dst_path, 'wb') as fdst:
        while True:
            buf = fsrc.read(chunk)
            if not buf:
                break
            fdst.write(buf)
            copied += len(buf)
            pct = int(copied * 100 / total) if total else 100
            if pct >= last_pct + 10 or pct == 100:  # 每 10% 打一次，避免刷屏
                last_pct = pct
                print(f"\r[备份] 当前库 {pct}% ({_human(copied)}/{_human(total)})", end='', flush=True)
    print()  # 进度条结束后换行


def _backup_current(db_path):
    """恢复前把当前库复制一份到同目录，作为回滚点。"""
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    target = os.path.join(os.path.dirname(db_path), f"恢复前本地备份_{stamp}.db")
    _copy_with_progress(db_path, target)
    print(f"[备份] 当前库已备份：{target}")
    return target


def _restore(snapshot_path):
    """用 SQLite backup API 把快照覆盖到当前库（原子、可跨文件），显示百分比。"""
    src = sqlite3.connect(snapshot_path)
    dst = sqlite3.connect(get_db_path())
    total = os.path.getsize(snapshot_path)
    printed = set()
    try:
        def progress(status, remaining, total_pages):
            if total_pages <= 0:
                return
            pct = int((total_pages - remaining) * 100 / total_pages)
            bucket = pct // 10 * 10
            if bucket not in printed:
                printed.add(bucket)
                print(f"\r[恢复] 覆盖中 {min(bucket, 100)}%", end='', flush=True)
        # pages=-1 一次性写完；给 callback 才能显示进度
        src.backup(dst, pages=max(total // (1024 * 1024), 1), progress=progress)
        print()  # 换行
    finally:
        src.close()
        dst.close()


def main():
    # 1) 解析唯一快照
    snapshot_path = _resolve_snapshot()
    size = os.path.getsize(snapshot_path)
    when = datetime.fromtimestamp(os.path.getmtime(snapshot_path)).strftime('%Y-%m-%d %H:%M:%S')
    print(f"[信息] 快照：{snapshot_path}")
    print(f"       大小 {_human(size)}  修改时间 {when}")

    # 2) 必须显式确认（永不跳过）
    try:
        confirm = input("       确认恢复到 instance/app.db ? (y/N) ").strip().lower()
    except EOFError:
        print("[取消] 无交互输入，请在终端里手动执行本脚本")
        sys.exit(0)
    if confirm != 'y':
        print("[取消] 用户中止")
        sys.exit(0)

    # 3) 校验快照
    try:
        _validate_snapshot(snapshot_path)
    except Exception as e:
        print(f"[错误] 快照校验失败：{type(e).__name__}: {e}")
        sys.exit(1)
    print("[信息] 快照校验通过")

    # 4) 覆盖 + 升级
    app = create_app()
    with app.app_context():
        try:
            db_path = get_db_path()
        except Exception as e:
            print(f"[错误] 无法定位当前数据库：{e}")
            sys.exit(1)
        print(f"[信息] 目标库：{db_path} ({_human(os.path.getsize(db_path))})")

        try:
            _backup_current(db_path)
        except Exception as e:
            print(f"[错误] 备份当前库失败，已中止恢复：{e}")
            sys.exit(1)

        try:
            _restore(snapshot_path)
        except Exception as e:
            print(f"[错误] 覆盖恢复失败（请确认服务已停止）：{type(e).__name__}: {e}")
            sys.exit(1)
        print("[信息] 数据覆盖完成，开始结构升级…")

        from utils.schema_upgrade import upgrade_schema, init_default_data
        try:
            stat = upgrade_schema()
            init_default_data()
            print(f"[信息] 结构升级完成：{stat}")
        except Exception as e:
            print(f"[警告] 结构升级/默认数据初始化异常：{type(e).__name__}: {e}")

    print("[完成] 数据库恢复成功，请重新启动服务并刷新页面。")


if __name__ == '__main__':
    main()
