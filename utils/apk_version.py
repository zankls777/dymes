"""纯 Python 解析 APK 内二进制 AndroidManifest.xml 的版本信息。

背景：服务端做「PDA 客户端更新检测」时，需要从用户丢进 updates/ 目录的 APK
里读出 versionCode / versionName。若依赖 aapt2，部署机器就得多装一套
Android SDK；而 AXML 结构固定，这里只实现「字符串池 + manifest 起始元素」
所需的最小解析逻辑，零第三方依赖，Windows/Linux 通用。
"""

import struct
import zipfile

# 二进制 XML 块类型
_RES_STRING_POOL = 0x0001
_RES_XML_RESOURCE_MAP = 0x0180
_RES_XML_START_ELEMENT = 0x0102

# manifest 属性的系统资源 ID（framework 固定值）
_ATTR_VERSION_CODE = 0x0101021B
_ATTR_VERSION_NAME = 0x0101021C

# 属性值数据类型
_TYPE_STRING = 0x03
_TYPE_INT_DEC = 0x10
_TYPE_INT_HEX = 0x11


def _read_len8(data, pos):
    """读取 UTF-8 字符串池中的长度字段（1 或 2 字节，最高位标记两字节）。"""
    first = data[pos]
    if first & 0x80:
        return ((first & 0x7F) << 8) | data[pos + 1], pos + 2
    return first, pos + 1


def _read_len16(data, pos):
    """读取 UTF-16 字符串池中的长度字段（1 或 2 个 16 位字）。"""
    first = struct.unpack_from('<H', data, pos)[0]
    if first & 0x8000:
        second = struct.unpack_from('<H', data, pos + 2)[0]
        return ((first & 0x7FFF) << 16) | second, pos + 4
    return first, pos + 2


def _parse_string_pool(data, offset, header_size):
    """解析字符串池块，返回字符串列表（索引与 AXML 属性值一致）。"""
    count, _style_count, flags, strings_start, _styles_start = struct.unpack_from(
        '<IIIII', data, offset + 8)
    utf8 = bool(flags & 0x100)
    offsets = struct.unpack_from('<%dI' % count, data, offset + header_size)
    base = offset + strings_start
    strings = []
    for off in offsets:
        pos = base + off
        if utf8:
            _char_len, pos = _read_len8(data, pos)   # 字符数，仅用于定位
            byte_len, pos = _read_len8(data, pos)    # 实际字节数
            strings.append(data[pos:pos + byte_len].decode('utf-8', 'replace'))
        else:
            char_len, pos = _read_len16(data, pos)
            strings.append(data[pos:pos + char_len * 2].decode('utf-16-le', 'replace'))
    return strings


def _parse_manifest(xml_data):
    """解析 AndroidManifest.xml 字节串，返回 (包名, versionCode, versionName)。"""
    if len(xml_data) < 8:
        raise ValueError('AndroidManifest.xml 数据过短')

    strings = []
    res_map = []          # 属性名字符串索引 -> 系统资源 ID
    package = ''
    version_code = 0
    version_name = ''

    pos = 8               # 跳过文件头（type + headerSize + size）
    total = len(xml_data)
    while pos + 8 <= total:
        chunk_type, header_size, chunk_size = struct.unpack_from('<HHI', xml_data, pos)
        if chunk_size < 8 or pos + chunk_size > total:
            break

        if chunk_type == _RES_STRING_POOL:
            strings = _parse_string_pool(xml_data, pos, header_size)
        elif chunk_type == _RES_XML_RESOURCE_MAP:
            n = (chunk_size - header_size) // 4
            res_map = list(struct.unpack_from('<%dI' % n, xml_data, pos + header_size))
        elif chunk_type == _RES_XML_START_ELEMENT:
            # 扩展区：ns/name 各 4 字节，随后 attributeStart/Size/Count 等
            ext = pos + header_size
            _ns, name_idx = struct.unpack_from('<II', xml_data, ext)
            attr_start, _attr_size, attr_count = struct.unpack_from('<HHH', xml_data, ext + 8)
            elem_name = strings[name_idx] if name_idx < len(strings) else ''

            if elem_name == 'manifest':
                attr_pos = ext + attr_start
                for i in range(attr_count):
                    p = attr_pos + i * 20      # 每个属性固定 20 字节
                    _ans, aname, _raw = struct.unpack_from('<III', xml_data, p)
                    dtype = xml_data[p + 15]
                    value = struct.unpack_from('<I', xml_data, p + 16)[0]
                    res_id = res_map[aname] if aname < len(res_map) else 0
                    attr_name = strings[aname] if aname < len(strings) else ''

                    if res_id == _ATTR_VERSION_CODE or attr_name == 'versionCode':
                        if dtype in (_TYPE_INT_DEC, _TYPE_INT_HEX):
                            version_code = int(value)
                    elif res_id == _ATTR_VERSION_NAME or attr_name == 'versionName':
                        if dtype == _TYPE_STRING and value < len(strings):
                            version_name = strings[value]
                        elif _raw and _raw < len(strings):
                            version_name = strings[_raw]
                    elif attr_name == 'package' and dtype == _TYPE_STRING and value < len(strings):
                        package = strings[value]
                break   # manifest 是根元素，拿到即可结束

        pos += chunk_size

    return package, version_code, version_name


def read_apk_version(apk_path):
    """读取 APK 的包名与版本号。

    返回 dict：{'package': str, 'version_code': int, 'version_name': str}
    解析失败抛异常（调用方决定是否忽略该文件）。
    """
    with zipfile.ZipFile(apk_path) as zf:
        xml_data = zf.read('AndroidManifest.xml')
    package, code, name = _parse_manifest(xml_data)
    return {'package': package, 'version_code': code, 'version_name': name}
