#!/usr/bin/env bash
# ============================================================
#  BOM3 离线依赖安装脚本（Linux / NAS）
#
#  作用:
#      1. 检测 Python 3.12 与项目目录结构
#      2. 创建/复用项目根目录 .venv 虚拟环境
#      3. 仅从本地 pkgs/linux_x86_64 安装全部依赖
#         （pip --no-index --find-links，全程不访问外网）
#      4. 安装后逐模块自检并输出结果
#
#  用法:
#      bash install_offline.sh
#      # 若提示权限不足: chmod +x install_offline.sh && ./install_offline.sh
# ============================================================
set -u

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

ok()   { echo -e "${GREEN}[OK]${NC} $*"; }
info() { echo -e "${CYAN}[..]${NC} $*"; }
warn() { echo -e "${YELLOW}[警告]${NC} $*"; }
err()  { echo -e "${RED}[错误]${NC} $*"; }

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT="$(cd "$HERE/../.." && pwd)"
LOCK="$HERE/requirements-offline.txt"
VENV="$PROJECT/.venv"
VENVPY="$VENV/bin/python"

ARCH="$(uname -m)"
case "$ARCH" in
    x86_64|amd64) PKGDIR="$HERE/pkgs/linux_x86_64" ;;
    *)
        err "当前架构 $ARCH 没有对应的离线依赖目录（仅提供 linux_x86_64）"
        exit 1
        ;;
esac

echo "============================================================"
echo "  BOM3 离线依赖安装 - 步骤 0/5：目录检查"
echo "============================================================"
[ -f "$PROJECT/app.py" ] || { err "未找到项目根目录：$PROJECT（本脚本应位于 <项目>/scripts/offline_deploy/）"; exit 1; }
[ -d "$PKGDIR" ]         || { err "未找到本地依赖目录：$PKGDIR，请先完整拷贝离线包"; exit 1; }
[ -f "$LOCK" ]           || { err "未找到依赖清单：$LOCK"; exit 1; }

WHEEL_COUNT=$(find "$PKGDIR" -maxdepth 1 -name '*.whl' | wc -l)
if [ "$WHEEL_COUNT" -lt 10 ]; then
    err "依赖目录只有 $WHEEL_COUNT 个 whl，离线包可能不完整"
    exit 1
fi
ok "项目目录：$PROJECT"
ok "依赖目录：$PKGDIR（$WHEEL_COUNT 个 whl）"

echo ""
echo "============================================================"
echo "  步骤 1/5：检测 Python 3.12"
echo "============================================================"
PY=""
if [ -x "$VENVPY" ]; then
    if "$VENVPY" -c 'import sys;raise SystemExit(0 if sys.version_info[:2]==(3,12) else 1)' 2>/dev/null; then
        PY="$VENVPY"
        ok "复用已有 .venv：$VENVPY"
    else
        err "已有 .venv 不是 Python 3.12 创建的，请删除 $VENV 后重试"
        exit 1
    fi
fi
if [ -z "$PY" ]; then
    for candidate in python3.12 python3 python; do
        p="$(command -v "$candidate" 2>/dev/null)" || continue
        if "$p" -c 'import sys;raise SystemExit(0 if sys.version_info[:2]==(3,12) else 1)' 2>/dev/null; then
            PY="$p"
            break
        fi
    done
fi
if [ -z "$PY" ]; then
    err "未找到 Python 3.12。请先安装 Python 3.12（离线环境需提前准备安装包）"
    exit 1
fi
ok "Python：$("$PY" -c 'import sys;print(sys.version.split()[0], "->", sys.executable)')"

echo ""
echo "============================================================"
echo "  步骤 2/5：准备虚拟环境"
echo "============================================================"
if [ ! -x "$VENVPY" ]; then
    info "创建虚拟环境：$VENV"
    if ! "$PY" -m venv "$VENV"; then
        err "创建虚拟环境失败。Debian/Ubuntu 需先安装 python3.12-venv（离线需自带 deb 包）"
        exit 1
    fi
    ok "虚拟环境已创建"
else
    ok "复用已有虚拟环境"
fi
if ! "$VENVPY" -m pip --version >/dev/null 2>&1; then
    info "venv 内缺少 pip，尝试 ensurepip"
    "$VENVPY" -m ensurepip --upgrade >/dev/null 2>&1 || true
fi
if ! "$VENVPY" -m pip --version >/dev/null 2>&1; then
    err "虚拟环境内 pip 不可用，请检查 Python 安装是否完整"
    exit 1
fi
ok "pip 已就绪"

echo ""
echo "============================================================"
echo "  步骤 3/5：从本地离线目录安装依赖（不访问网络）"
echo "  来源：$PKGDIR"
echo "============================================================"
if ! "$VENVPY" -m pip install --no-index --find-links "$PKGDIR" \
        --disable-pip-version-check --no-warn-script-location \
        --progress-bar off -r "$LOCK"; then
    err "离线安装失败。常见原因："
    echo "      1. Python 不是 3.12.x"
    echo "      2. 离线目录缺少当前平台的 whl"
    echo "      3. 文件拷贝不完整（对比 whl 数量）"
    echo "      4. 请向上滚动，找到第一条 'Could not find a version' 确认缺哪个包"
    exit 1
fi
ok "依赖安装完成"

# rapidocr 同时依赖 opencv-python(GUI) 与 opencv-python-headless，
# 最后强制重装 headless，避免 NAS 无图形库时 import cv2 失败
if "$VENVPY" -m pip install --no-index --find-links "$PKGDIR" \
        --disable-pip-version-check --progress-bar off \
        --force-reinstall --no-deps opencv-python-headless==4.14.0.94 >/dev/null 2>&1; then
    ok "opencv headless 已置顶（无需图形库）"
else
    warn "opencv headless 重装失败，若 import cv2 报 libGL 错误请检查离线包"
fi

echo ""
echo "============================================================"
echo "  步骤 4/5：导入自检"
echo "============================================================"
PROBE="flask,sqlalchemy,flask_sqlalchemy,flask_login,flask_wtf,flask_caching,flask_migrate,waitress,openpyxl,pandas,numpy,requests,ezdxf,ezdwg,zxingcpp,rapidocr_onnxruntime,cv2,PIL,dulwich"
if "$VENVPY" -c "
import importlib.util, sys
mods = '$PROBE'.split(',')
bad = [m for m in mods if importlib.util.find_spec(m) is None]
print('[OK] 全部 %d 个模块可导入' % len(mods)) if not bad else print('[错误] 缺少模块:', ', '.join(bad))
sys.exit(1 if bad else 0)
"; then
    : # 自检通过
else
    err "自检失败，部署不完整"
    exit 1
fi

echo ""
echo "============================================================"
echo "  步骤 5/5：完成"
echo "============================================================"
echo "  解释器：$VENVPY"
echo "  下一步：bash start.sh（启动系统）"
echo ""
echo "  本次安装全程仅使用本地文件，未访问任何外网地址。"
