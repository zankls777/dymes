# BOM3 DWG→DXF 转换容器（与 NAS 上的 Flask 服务解耦）
#
# 构建前把 ODA 官方 Linux DEB 包放到本目录：
#   ODAFileConverter_QT6_lnxX64_*dll_*.deb
# 然后执行 build.sh 生成镜像并导出 tar。
# ODA 安装包受授权限制，镜像请自建自用，不要公开分发。

ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}

# 国内构建可加速：把 Debian 官方源换成清华镜像（不需要时可注释）
RUN sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list.d/debian.sources 2>/dev/null || true

# ODA 无头转换所需运行库（Qt 运行时已内置在 ODA 包中）
RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb xauth libx11-6 libxext6 libxrender1 libxkbcommon0 libxcb1 \
        libxcb-util1 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 \
        libxcb-render-util0 libxcb-xinerama0 \
        libgl1 libglx0 libegl1 libopengl0 libglib2.0-0 libfontconfig1 libsm6 libice6 \
        libdbus-1-3 libdouble-conversion3 libpcre2-16-0 libzstd1 libb2-1 libudev1 \
        libinput10 libmtdev1 libharfbuzz0b libfreetype6 libpng16-16 libbrotli1 libgraphite2-3 \
        libxkbcommon-x11-0 libxcb-cursor0 libxcb-xkb1 libxcb-randr0 \
        libxcb-shape0 libxcb-sync1 libxcb-xfixes0 \
    && rm -rf /var/lib/apt/lists/*

# 安装 ODA（apt 自动解析 .deb 依赖）
COPY ODAFileConverter*.deb /tmp/oda.deb
# 注意：新版发行版只提供 libxcb-util.so.1，ODA 仍按 .so.0 查找，需补兼容链接
RUN set -e; \
    apt-get update; \
    apt-get install -y --no-install-recommends /tmp/oda.deb; \
    rm -f /tmp/oda.deb; rm -rf /var/lib/apt/lists/*; \
    if [ ! -e /usr/lib/x86_64-linux-gnu/libxcb-util.so.0 ] \
       && [ -e /usr/lib/x86_64-linux-gnu/libxcb-util.so.1 ]; then \
        ln -s libxcb-util.so.1 /usr/lib/x86_64-linux-gnu/libxcb-util.so.0; \
    fi; \
    test -x /usr/bin/ODAFileConverter

# 构建期校验 ODA 主程序的动态库是否齐全：缺库立即构建失败，
# 避免「容器健康检查通过、实际上传转换却 500」的隐蔽问题。
RUN set -e; \
    BIN="$(ls -1 /usr/bin/ODAFileConverter_*/ODAFileConverter 2>/dev/null | head -n1 || true)"; \
    [ -n "$BIN" ] || BIN=/usr/bin/ODAFileConverter; \
    echo "检查动态库: $BIN"; \
    MISSING="$(ldd "$BIN" 2>/dev/null | grep 'not found' || true)"; \
    if [ -n "$MISSING" ]; then echo "缺失动态库:"; echo "$MISSING"; exit 1; fi; \
    echo "动态库检查通过"

# ODA 在无显示环境下需要 xvfb 包裹，否则可能初始化 GUI 失败
RUN printf '#!/bin/sh\nexec xvfb-run -a /usr/bin/ODAFileConverter "$@"\n' \
        > /usr/local/bin/oda-headless && chmod +x /usr/local/bin/oda-headless

ENV ODA_BIN=/usr/local/bin/oda-headless \
    QT_QPA_PLATFORM=offscreen

COPY server.py /app/server.py
EXPOSE 8099

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8099/health', timeout=3)" || exit 1

CMD ["python", "/app/server.py"]
