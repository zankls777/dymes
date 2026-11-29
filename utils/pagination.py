# -*- coding: utf-8 -*-
"""分页参数统一解析：保证 page >= 1、1 <= per_page <= max_per_page。

避免各路由自行解析导致的 page=0 / per_page 超大等边界问题。
"""
from flask import request

# 单页条数硬上限，防止 per_page=999999 拖垮数据库与内存
MAX_PER_PAGE = 100


def parse_page_per_page(default_per_page=20, max_per_page=MAX_PER_PAGE):
    """从 request.args 解析分页参数。

    Args:
        default_per_page: 未传 per_page 时的默认值。
        max_per_page: 单页条数上限。

    Returns:
        (page, per_page) 元组，page >= 1，1 <= per_page <= max_per_page。
    """
    page = request.args.get('page', 1, type=int) or 1
    per_page = request.args.get('per_page', default_per_page, type=int) or default_per_page
    # type=int 解析失败时 Flask 会回落到默认值，这里再兜底一次
    page = max(1, page)
    per_page = max(1, min(per_page, max_per_page))
    return page, per_page
