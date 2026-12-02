#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DWG→DXF 转换服务（容器内运行，供 NAS 主机上的 BOM3 调用）。

接口：
    GET  /health   -> {"ok": true, "engine": "..."}
    POST /convert  -> 请求体为 DWG 原始字节，返回 DXF 原始字节

环境变量：
    ODA_BIN   ODAFileConverter 可执行文件路径（容器内默认 /usr/local/bin/ODAFileConverter）
    PORT      监听端口，默认 8099
"""
import json
import os
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ODA_BIN = os.environ.get('ODA_BIN', '/usr/local/bin/ODAFileConverter')
PORT = int(os.environ.get('PORT', '8099'))
MAX_BYTES = 80 * 1024 * 1024          # 单文件上限 80MB


def convert_dwg(payload):
    """把 DWG 字节交给 ODA 转换，返回 DXF 字节；失败抛 RuntimeError。"""
    with tempfile.TemporaryDirectory(prefix='oda_') as tmp:
        src_dir = os.path.join(tmp, 'in')
        dst_dir = os.path.join(tmp, 'out')
        os.makedirs(src_dir)
        os.makedirs(dst_dir)
        with open(os.path.join(src_dir, 'input.dwg'), 'wb') as fh:
            fh.write(payload)
        # 参数：输入目录 输出目录 输出版本 输出类型 递归 审核 过滤
        cmd = [ODA_BIN, src_dir, dst_dir, 'ACAD2018', 'DXF', '0', '1', '*.DWG']
        proc = subprocess.run(cmd, capture_output=True, timeout=180)
        outs = [n for n in os.listdir(dst_dir) if n.lower().endswith('.dxf')]
        if not outs:
            detail = (proc.stderr or proc.stdout or b'').decode('utf-8', 'ignore').strip()
            raise RuntimeError(detail[-300:] or 'ODA 未生成 DXF')
        with open(os.path.join(dst_dir, outs[0]), 'rb') as fh:
            return fh.read()


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip('/') in ('/health', ''):
            body = json.dumps({'ok': True, 'engine': 'ODA',
                               'bin': ODA_BIN, 'exists': os.path.isfile(ODA_BIN)}).encode()
            self._send(200, body)
        else:
            self._send(404, b'{"ok": false}')

    def do_POST(self):
        if self.path.rstrip('/') != '/convert':
            self._send(404, b'{"ok": false, "error": "not found"}')
            return
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BYTES:
            self._send(400, json.dumps({'ok': False, 'error': '文件为空或超过 80MB'}).encode())
            return
        payload = self.rfile.read(length)
        try:
            dxf = convert_dwg(payload)
        except Exception as exc:                      # 转换失败统一返回 JSON 错误
            msg = str(exc).replace('\n', ' ')[:300]
            self._send(500, json.dumps({'ok': False, 'error': msg}, ensure_ascii=False).encode())
            return
        self._send(200, dxf, ctype='application/dxf')

    def log_message(self, fmt, *args):
        print('[dwg-converter] ' + fmt % args, flush=True)


if __name__ == '__main__':
    ThreadingHTTPServer(('0.0.0.0', PORT), Handler).serve_forever()
