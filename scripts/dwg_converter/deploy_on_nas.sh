#!/usr/bin/env bash
# ============================================================
#  BOM3 DWG→DXF 转换容器 - NAS 一键部署脚本（幂等，可重复执行）
#
#  前提：本目录已放好 ODA 官方 Linux DEB 包
#        ODAFileConverter_QT6_lnxX64_*dll_*.deb
#
#  用法：
#      bash deploy_on_nas.sh                  # 构建镜像 + 重建容器 + 健康检查
#      bash deploy_on_nas.sh --no-build       # 跳过构建，直接用现有镜像
#      bash deploy_on_nas.sh status           # 查看容器状态与健康信息
#      bash deploy_on_nas.sh logs             # 查看容器日志
#      bash deploy_on_nas.sh stop             # 停止并删除容器
#      bash deploy_on_nas.sh check <file.dwg> # 用样例 DWG 做转换自检
#
#  可用环境变量覆盖：
#      IMAGE / NAME / PORT / BASE_IMAGE / HEALTH_TIMEOUT
#
#  说明：ODA 安装包受授权限制，镜像请自建自用，不要公开分发。
# ============================================================
set -euo pipefail
cd "$(dirname "$0")"

IMAGE="${IMAGE:-bom3-dwg-converter:1.0}"
NAME="${NAME:-bom3-dwg}"
PORT="${PORT:-8099}"
BASE_IMAGE="${BASE_IMAGE:-python:3.12-slim}"
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-90}"

DOCKER=""

info() { echo "[..] $1"; }
ok()   { echo "[OK] $1"; }
die()  { echo "[错误] $1" >&2; exit 1; }

# ---------- docker 可用性（普通用户 → sudo 兜底） ----------
resolve_docker() {
    command -v docker >/dev/null 2>&1 \
        || die "未找到 docker，请先在「套件中心」安装 Container Manager"
    if docker info >/dev/null 2>&1; then
        DOCKER="docker"
    elif command -v sudo >/dev/null 2>&1 && sudo -n docker info >/dev/null 2>&1; then
        DOCKER="sudo docker"
    else
        die "当前用户无 docker 权限，请改用：sudo bash deploy_on_nas.sh"
    fi
}

# ---------- 健康检查（curl → wget → python3） ----------
health() {
    local url="http://127.0.0.1:${PORT}/health"
    if command -v curl >/dev/null 2>&1; then
        curl -sf --max-time 3 "$url" 2>/dev/null
    elif command -v wget >/dev/null 2>&1; then
        wget -q -O - --timeout=3 "$url" 2>/dev/null
    else
        python3 -c "import urllib.request,sys;sys.stdout.write(urllib.request.urlopen('$url',timeout=3).read().decode())" 2>/dev/null
    fi
}

container_state() {
    $DOCKER inspect -f '{{.State.Status}}' "$NAME" 2>/dev/null || echo "none"
}

# ---------- 构建镜像 ----------
build_image() {
    local pkg
    pkg="$(ls ODAFileConverter*.deb 2>/dev/null | head -n1 || true)"
    [ -n "$pkg" ] || die "未找到 ODAFileConverter*.deb，请先放到：$(pwd)"
    info "使用安装包: $pkg"
    info "构建镜像: $IMAGE (基础镜像 $BASE_IMAGE)"
    # 国内网络可指定加速源，例如：
    #   BASE_IMAGE=docker.m.daocloud.io/library/python:3.12-slim bash deploy_on_nas.sh
    $DOCKER build --build-arg BASE_IMAGE="$BASE_IMAGE" -t "$IMAGE" . \
        || die "镜像构建失败，请检查上方构建日志"
    ok "镜像构建完成: $IMAGE"
}

# ---------- 启动容器 ----------
run_container() {
    if [ "$(container_state)" != "none" ]; then
        info "删除旧容器: $NAME"
        $DOCKER rm -f "$NAME" >/dev/null
    fi
    info "启动容器: $NAME (127.0.0.1:${PORT} -> 8099)"
    $DOCKER run -d --name "$NAME" --restart unless-stopped \
        -p "127.0.0.1:${PORT}:8099" "$IMAGE" >/dev/null
}

# ---------- 等待健康 ----------
wait_health() {
    info "等待转换服务就绪（最多 ${HEALTH_TIMEOUT}s）..."
    local elapsed=0 body=""
    while [ "$elapsed" -lt "$HEALTH_TIMEOUT" ]; do
        body="$(health || true)"
        # 必须同时拿到 ok 与 exists:true，说明容器内 ODA 可执行文件已就位
        if echo "$body" | grep -q '"ok": *true' && echo "$body" | grep -q '"exists": *true'; then
            ok "转换服务已就绪: $body"
            return 0
        fi
        sleep 2
        elapsed=$((elapsed + 2))
    done
    echo "[错误] 转换服务未在 ${HEALTH_TIMEOUT}s 内就绪" >&2
    echo "      最近日志：" >&2
    $DOCKER logs --tail 30 "$NAME" 2>&1 | sed 's/^/      /' >&2 || true
    exit 1
}

# ---------- 状态 / 日志 / 停止 ----------
do_status() {
    local st
    st="$(container_state)"
    echo "容器   : $NAME"
    echo "状态   : $st"
    echo "镜像   : $IMAGE"
    echo "端口   : 127.0.0.1:${PORT}"
    echo -n "健康   : "
    health || echo "(无响应)"
    echo ""
}

do_stop() {
    if [ "$(container_state)" = "none" ]; then
        info "容器 $NAME 不存在，无需停止"
    else
        $DOCKER rm -f "$NAME" >/dev/null
        ok "已停止并删除容器 $NAME"
    fi
}

# ---------- DWG 转换自检 ----------
do_check() {
    local f="${1:-}"
    [ -n "$f" ] || die "用法：bash deploy_on_nas.sh check <file.dwg>"
    [ -f "$f" ] || die "文件不存在: $f"
    command -v curl >/dev/null 2>&1 || die "自检需要 curl"
    info "上传转换: $f"
    local out code
    out="$(mktemp "${TMPDIR:-/tmp}/bom3_conv_XXXXXX.dxf")"
    code="$(curl -s -o "$out" -w '%{http_code}' --max-time 180 \
        -H 'Content-Type: application/octet-stream' --data-binary @"$f" \
        "http://127.0.0.1:${PORT}/convert" || true)"
    if [ "$code" != "200" ]; then
        echo "[错误] 转换失败 HTTP ${code:-无响应}" >&2
        head -c 300 "$out" >&2; echo "" >&2
        rm -f "$out"
        exit 1
    fi
    [ -s "$out" ] || die "转换返回空文件"
    ok "转换成功: $(wc -c < "$out") 字节 -> $out"
}

# ---------- 主流程 ----------
cmd="${1:-deploy}"
resolve_docker

case "$cmd" in
    deploy)
        no_build=false
        [ "${2:-}" = "--no-build" ] && no_build=true
        if $no_build; then
            $DOCKER image inspect "$IMAGE" >/dev/null 2>&1 \
                || die "镜像 $IMAGE 不存在，去掉 --no-build 重新构建"
            info "跳过构建，使用现有镜像 $IMAGE"
        else
            build_image
        fi
        run_container
        wait_health
        echo ""
        echo "============================================================"
        echo "  转换容器部署完成"
        echo ""
        echo "  容器名称 : $NAME"
        echo "  监听地址 : http://127.0.0.1:${PORT}"
        echo "  健康接口 : http://127.0.0.1:${PORT}/health"
        echo "  转换接口 : POST http://127.0.0.1:${PORT}/convert"
        echo ""
        echo "  BOM3 启动脚本会自动探测 8099 并注入 DWG_CONVERT_URL，"
        echo "  直接重启服务即可；也可手动指定："
        echo "    export DWG_CONVERT_URL=http://127.0.0.1:${PORT}"
        echo ""
        echo "  自检转换 : bash deploy_on_nas.sh check 样例.dwg"
        echo "============================================================"
        ;;
    status) do_status ;;
    logs)   $DOCKER logs --tail 100 -f "$NAME" ;;
    stop)   do_stop ;;
    check)  shift; do_check "${1:-}" ;;
    *)
        echo "未知命令: $cmd"
        echo "用法: bash deploy_on_nas.sh [deploy --no-build | status | logs | stop | check <file.dwg>]"
        exit 1
        ;;
esac
