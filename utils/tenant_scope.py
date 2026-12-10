# -*- coding: utf-8 -*-
"""业体访问范围解析工具

设计要点：
    1. UserInfo.tenant 保留为「主业体」（兼容历史逻辑与旧数据）；
    2. UserInfo.tenant_scope 存完整业体集合（英文逗号分隔）；
    3. 读取时优先取 tenant_scope，为空则回退 tenant，保证老账号行为不变。

本模块只做纯文本处理，不依赖 Flask / SQLAlchemy，便于测试与复用。
"""
import re

# 兼容中英文逗号、分号、竖线、顿号等常见分隔符
_SEPARATORS = re.compile(r'[,，;；|、]+')


def parse_tenants(value):
    """把多值业体输入解析为去重列表（保持首次出现顺序）。

    支持 list / tuple / set / 分隔字符串 / None；空值返回空列表。
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        raw_items = []
        for item in value:
            raw_items.extend(_SEPARATORS.split(str(item or '')))
    else:
        raw_items = _SEPARATORS.split(str(value))
    result = []
    for item in raw_items:
        name = item.strip()
        # 去重且保持顺序
        if name and name not in result:
            result.append(name)
    return result


def normalize_tenants(value):
    """把多值输入规范化为英文逗号分隔字符串，空值返回空串。"""
    return ','.join(parse_tenants(value))


def user_tenants(user):
    """返回用户可访问的业体列表。

    优先读 tenant_scope；若集合为空则回退主业体 tenant；
    若主业体不在集合内，则插到首位，保证「主业体一定可见」。
    """
    if user is None:
        return []
    tenants = parse_tenants(getattr(user, 'tenant_scope', '') or '')
    primary = (getattr(user, 'tenant', '') or '').strip()
    if primary and primary not in tenants:
        tenants.insert(0, primary)
    return tenants


def apply_tenants(user, value):
    """把多值业体写入用户对象：tenant 存首个，tenant_scope 存完整集合。"""
    tenants = parse_tenants(value)
    user.tenant = tenants[0] if tenants else None
    user.tenant_scope = ','.join(tenants) if tenants else None
    return tenants
