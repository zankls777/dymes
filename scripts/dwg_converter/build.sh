#!/usr/bin/env bash
# ============================================================
#  构建 DWG→DXF 转换容器并导出镜像 tar（用于 NAS 离线导入）
#
#  用法：
#      1. 从 ODA 官网下载 Linux 版 **DEB** 包，放到本目录：
#         ODAFileConverter_QT6_lnxX64_*dll_*.deb
#      2. bash build.sh
#      3. 把生成的 bom3-dwg-converter.tar 拷到 NAS，执行：
#         docker load -i bom3-dwg-converter.tar
#         docker run -d --name bom3-dwg --restart unless-stopped \
#                    -p 127.0.0.1:8099:8099 bom3-dwg-converter:1.0
#      4. NAS 上的 BOM3 增加环境变量后重启：
#         DWG_CONVERT_URL=http://127.0.0.1:8099
#
#  说明：ODA 安装包不能公开随镜像分发，请自行构建、自用。
# ============================================================
set -euo pipefail
cd "$(dirname "$0")"

PKG="$(ls ODAFileConverter*.deb 2>/dev/null | head -n1 || true)"
if [ -z "${PKG}" ]; then
    echo "[错误] 未找到 ODAFileConverter*.deb"
    echo "       请从 ODA 官网下载 Linux DEB 包并放到：$(pwd)"
    exit 1
fi

echo "[..] 使用安装包: ${PKG}"
# 国内网络可指定镜像源，例如：
#   BASE_IMAGE=docker.m.daocloud.io/library/python:3.12-slim bash build.sh
BASE_IMAGE="${BASE_IMAGE:-python:3.12-slim}"
echo "[..] 基础镜像: ${BASE_IMAGE}"
docker build --build-arg BASE_IMAGE="${BASE_IMAGE}" -t bom3-dwg-converter:1.0 .
docker save bom3-dwg-converter:1.0 -o bom3-dwg-converter.tar

echo "[OK] 已生成 $(pwd)/bom3-dwg-converter.tar"
echo "     拷贝到 NAS 后执行："
echo "       docker load -i bom3-dwg-converter.tar"
echo "       docker run -d --name bom3-dwg --restart unless-stopped -p 127.0.0.1:8099:8099 bom3-dwg-converter:1.0"
