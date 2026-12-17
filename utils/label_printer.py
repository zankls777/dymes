# -*- coding: utf-8 -*-
"""标签打印机驱动直打（Windows 打印后台 winspool.drv RAW 方式，零第三方依赖）。

原理
----
Windows 上已安装的标签打印机（Intermec / TSC 等）通过系统打印驱动接收数据；
本模块用 ctypes 调用 winspool.drv 的 OpenPrinter/StartDocPrinter(RAW)/WritePrinter，
把 HISSMES GetBarCodePrinter 返回的标签指令（Intermec 命令串）原样发给打印机，
不经过浏览器打印对话框，适合现场批量打印标签。

兼容性
------
- Windows：完整支持（Server 2008 / 7 / 10 / 11 均自带 winspool.drv）
- 非 Windows（Linux/NAS）：自动降级，list_printers 返回空清单并给出原因，
  print_raw 返回失败，不影响其它功能。
"""
import ctypes
import re
import sys

PRINTER_ENUM_LOCAL = 0x00000002
PRINTER_ENUM_CONNECTIONS = 0x00000004
PLACEHOLDER_RE = re.compile(r"\{([A-Za-z0-9_]+)\}")


def is_windows():
    """当前进程是否运行在 Windows 上。"""
    return sys.platform.startswith("win")


def _load():
    """加载 winspool.drv 并声明所需结构体 / 函数签名。"""
    from ctypes import wintypes

    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)

    class PRINTER_INFO_4W(ctypes.Structure):
        _fields_ = [
            ("pPrinterName", wintypes.LPWSTR),
            ("pServerName", wintypes.LPWSTR),
            ("Attributes", wintypes.DWORD),
        ]

    class DOC_INFO_1W(ctypes.Structure):
        _fields_ = [
            ("pDocName", wintypes.LPWSTR),
            ("pOutputFile", wintypes.LPWSTR),
            ("pDatatype", wintypes.LPWSTR),
        ]

    winspool.EnumPrintersW.argtypes = [
        wintypes.DWORD, wintypes.LPWSTR, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
    ]
    winspool.EnumPrintersW.restype = wintypes.BOOL

    winspool.GetDefaultPrinterW.argtypes = [wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    winspool.GetDefaultPrinterW.restype = wintypes.BOOL

    winspool.OpenPrinterW.argtypes = [
        wintypes.LPWSTR, ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p,
    ]
    winspool.OpenPrinterW.restype = wintypes.BOOL
    winspool.ClosePrinter.argtypes = [wintypes.HANDLE]
    winspool.ClosePrinter.restype = wintypes.BOOL

    winspool.StartDocPrinterW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(DOC_INFO_1W),
    ]
    winspool.StartDocPrinterW.restype = wintypes.DWORD
    winspool.EndDocPrinter.argtypes = [wintypes.HANDLE]
    winspool.EndDocPrinter.restype = wintypes.BOOL

    winspool.StartPagePrinter.argtypes = [wintypes.HANDLE]
    winspool.StartPagePrinter.restype = wintypes.BOOL
    winspool.EndPagePrinter.argtypes = [wintypes.HANDLE]
    winspool.EndPagePrinter.restype = wintypes.BOOL
    winspool.WritePrinter.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    winspool.WritePrinter.restype = wintypes.BOOL

    return winspool, wintypes, PRINTER_INFO_4W, DOC_INFO_1W


def _default_printer(winspool, wintypes):
    """取系统默认打印机名（无则返回空串）。"""
    size = wintypes.DWORD(0)
    winspool.GetDefaultPrinterW(None, ctypes.byref(size))
    if size.value == 0:
        return ""
    buf = ctypes.create_unicode_buffer(size.value)
    if not winspool.GetDefaultPrinterW(buf, ctypes.byref(size)):
        return ""
    return buf.value


def list_printers():
    """枚举服务器本机已安装/已连接的打印机。

    返回 (ok, [{name, is_default}], error)。
    """
    if not is_windows():
        return False, [], "当前服务器不是 Windows，无法使用打印机驱动直打"
    try:
        winspool, wintypes, PRINTER_INFO_4W, _ = _load()
        flags = PRINTER_ENUM_LOCAL | PRINTER_ENUM_CONNECTIONS
        needed = wintypes.DWORD(0)
        returned = wintypes.DWORD(0)
        winspool.EnumPrintersW(flags, None, 4, None, 0,
                               ctypes.byref(needed), ctypes.byref(returned))
        if needed.value == 0:
            return True, [], ""
        buf = ctypes.create_string_buffer(needed.value)
        ok = winspool.EnumPrintersW(flags, None, 4, buf, needed.value,
                                    ctypes.byref(needed), ctypes.byref(returned))
        if not ok:
            return False, [], "枚举打印机失败，错误码 {}".format(ctypes.get_last_error())
        arr = ctypes.cast(buf, ctypes.POINTER(PRINTER_INFO_4W))
        default = _default_printer(winspool, wintypes)
        items = []
        for i in range(returned.value):
            name = arr[i].pPrinterName or ""
            if not name:
                continue
            items.append({
                "name": name,
                "is_default": bool(default and name.lower() == default.lower()),
            })
        items.sort(key=lambda x: (not x["is_default"], x["name"].lower()))
        return True, items, ""
    except Exception as e:  # pragma: no cover - 依赖 Windows 环境
        return False, [], "枚举打印机失败：{}".format(e)


def print_raw(printer_name, data, job_name="BOM3 Label"):
    """以 RAW 方式把标签指令发送给 Windows 打印机驱动。

    data 可为 str（utf-8 编码）或 bytes；返回 (ok, error)。
    """
    if not printer_name:
        return False, "未选择打印机"
    if not is_windows():
        return False, "当前服务器不是 Windows，无法使用打印机驱动直打"
    if isinstance(data, str):
        data = data.encode("utf-8")
    if not data:
        return False, "打印指令为空"
    try:
        winspool, wintypes, _, DOC_INFO_1W = _load()
        handle = wintypes.HANDLE()
        if not winspool.OpenPrinterW(printer_name, ctypes.byref(handle), None):
            return False, "打开打印机失败（{}），错误码 {}".format(
                printer_name, ctypes.get_last_error())
        try:
            doc = DOC_INFO_1W(str(job_name or "BOM3 Label")[:80], None, "RAW")
            if not winspool.StartDocPrinterW(handle, 1, ctypes.byref(doc)):
                return False, "创建打印任务失败，错误码 {}".format(ctypes.get_last_error())
            try:
                if not winspool.StartPagePrinter(handle):
                    return False, "开始打印页失败，错误码 {}".format(ctypes.get_last_error())
                written = wintypes.DWORD(0)
                buf = ctypes.create_string_buffer(data, len(data))
                ok = winspool.WritePrinter(
                    handle, ctypes.cast(buf, ctypes.c_void_p), len(data),
                    ctypes.byref(written))
                if not ok or written.value != len(data):
                    return False, "写入打印机失败，错误码 {}".format(ctypes.get_last_error())
                winspool.EndPagePrinter(handle)
            finally:
                winspool.EndDocPrinter(handle)
        finally:
            winspool.ClosePrinter(handle)
        return True, ""
    except Exception as e:  # pragma: no cover - 依赖 Windows 环境
        return False, "打印失败：{}".format(e)


def placeholders_of(template):
    """提取指令模板里的 {占位} 名称（去重排序）。"""
    return sorted(set(PLACEHOLDER_RE.findall(template or "")))


def render_command(template, context):
    """把指令模板中的 {占位} 替换为实际值；未提供的占位按空串处理。"""
    context = context or {}

    def _repl(m):
        v = context.get(m.group(1), "")
        return "" if v is None else str(v)

    return PLACEHOLDER_RE.sub(_repl, template or "")
