"""
权限项目录（Permission Catalog）

作用：
    定义带「模块 / 页面 / 操作」语义的权限项元数据（can_* 编码），
    并在应用启动时可重复执行地同步进 permission 表。

约定：
    - code 沿用历史 can_* 命名，保证兼容现有调用。
    - permission_type 为 page 时表示页面访问权限，action 表示按钮/操作权限。
    - 同一 module_key 的权限项聚合成一个模块卡片，供管理界面分组展示。
"""

# 模块定义：(module_key, module_name, sort_order)
MODULES = [
    ('index', '首页', 10),
    ('file_management', '文件管理', 20),
    ('file_comparison', '文件对比', 30),
    ('eo_change_confirm', 'EO变更确认', 35),
    ('sub_list', 'SubList', 40),
    ('usage_list', 'UsageList', 50),
    ('products', '成品管理', 60),
    ('material_download', '资材量下载', 80),
    ('rw_comparison', 'RW对比', 90),
    ('material_calculator', '资材换算', 100),
    ('invest_tidy', '投入计划书', 110),
    ('auto_loading', '汽车厂装车实际', 130),
    ('corrugated_location', '波纹管位置', 150),
    ('label_print', '标签打印', 160),
    ('data_management', '数据备份管理', 165),
    ('about', '关于', 175),
    ('system_management', '系统管理', 170),
    ('user_management', '用户与权限管理', 180),
    ('wire_lot_login', '补线打端子 - LOT登录', 190),
    ('wire_scan_entry', '补线打端子 - 扫描录入', 200),
    ('wire_crimp_login', '补线打端子 - 压高登陆', 205),
    ('wire_data_download', '补线打端子 - 数据下载', 210),
    ('wire_return_confirm', '补线打端子 - 补线返回确认', 215),
    ('material_inbound_daily', '资材每日入库', 220),
    ('material_inbound', '资材入库', 230),
    ('inventory_stock', '在库管理', 235),
    ('inventory_stock_mobile', '出入库管理', 236),
    ('hissmes_stock', '资材在库', 237),
    ('hissmes_product', '完成品在库查询', 238),
    ('hissmes_supplier', '切压投入指示', 239),
    ('hissmes_unplanned', '计划外产品出入库', 241),
    ('hissmes_mt_outhouse', '资材出入库', 242),
    ('hissmes_package_result', '包装实际查询', 243),
    ('inventory_login', '盘点数据登录', 240),
    ('inventory_check', '盘点实查', 250),
    ('inventory_summary', '盘点数据汇总', 260),
    ('defective_login', '不良品登录', 265),
    ('defective_export', '不良品清单导出', 266),
    ('nas_file_search', 'NAS文件搜索', 270),
    ('mes_group', 'MES结算', 280),
    ('mes_plan', '计划登录', 290),
    ('mes_production', '生产入库', 300),
    ('mes_quality', '品质检查(包装)', 310),
    ('mes_price', '单价登陆', 320),
]

MODULE_NAME_MAP = {key: name for key, name, _ in MODULES}
MODULE_SORT_MAP = {key: order for key, _, order in MODULES}


def _p(code, name, module_key, permission_type, sort_order, remark=None):
    """构造权限项定义"""
    return {
        'code': code,
        'name': name,
        'module_key': module_key,
        'module': MODULE_NAME_MAP.get(module_key, module_key),
        'permission_type': permission_type,
        'sort_order': sort_order,
        'remark': remark,
    }


# 权限项清单：can_* 编码（历史命名保持兼容）
PERMISSION_CATALOG = [
    # ---------- 首页 ----------
    _p('can_index', '首页访问', 'index', 'page', 10),

    # ---------- 文件管理 ----------
    _p('can_file_management', '文件管理页面访问', 'file_management', 'page', 10),
    _p('can_file_management_upload', '上传文件', 'file_management', 'action', 20),
    _p('can_file_management_delete', '删除文件', 'file_management', 'action', 30),
    _p('can_file_management_download', '下载文件', 'file_management', 'action', 40),
    _p('can_file_management_export_file_list', '导出文件清单明细', 'file_management', 'action', 50),
    _p('can_file_management_freeze', '冻结/解冻文件', 'file_management', 'action', 60),
    _p('can_upload', '通用上传', 'file_management', 'action', 70, '兼容旧权限项'),
    _p('can_delete', '通用删除', 'file_management', 'action', 80, '兼容旧权限项'),
    _p('can_batch_delete', '通用批量删除', 'file_management', 'action', 90, '兼容旧权限项'),

    # ---------- 文件对比 ----------
    _p('can_file_comparison', '数据对比页面访问', 'file_comparison', 'page', 10),
    _p('can_file_comparison_compare', '执行对比', 'file_comparison', 'action', 20),
    _p('can_file_comparison_download', '下载对比结果', 'file_comparison', 'action', 30),

    # ---------- EO变更确认 ----------
    _p('can_eo_change_confirm', 'EO变更确认页面访问', 'eo_change_confirm', 'page', 10),
    _p('can_eo_change_confirm_export', '导出对比结果', 'eo_change_confirm', 'action', 20),

    # ---------- SubList ----------
    _p('can_sub_list', 'SubList 页面访问', 'sub_list', 'page', 10),
    _p('can_sub_list_add', '新增', 'sub_list', 'action', 20),
    _p('can_sub_list_edit', '编辑', 'sub_list', 'action', 30),
    _p('can_sub_list_delete', '删除', 'sub_list', 'action', 40),
    _p('can_sub_list_download', '下载', 'sub_list', 'action', 50),
    _p('can_sub_list_show_differences', '显示差异', 'sub_list', 'action', 60),

    # ---------- UsageList ----------
    _p('can_usage_list', 'UsageList 页面访问', 'usage_list', 'page', 10),
    _p('can_usage_list_add', '新增', 'usage_list', 'action', 20),
    _p('can_usage_list_edit', '编辑', 'usage_list', 'action', 30),
    _p('can_usage_list_delete', '删除', 'usage_list', 'action', 40),
    _p('can_usage_list_download', '下载', 'usage_list', 'action', 50),

    # ---------- 成品管理 ----------
    _p('can_products', '成品管理页面访问', 'products', 'page', 10),
    _p('can_products_add', '添加成品', 'products', 'action', 20),
    _p('can_products_batch_add', '批量添加', 'products', 'action', 30),
    _p('can_products_edit', '编辑成品', 'products', 'action', 40),
    _p('can_products_delete', '删除成品', 'products', 'action', 50),
    _p('can_products_batch_delete', '批量删除', 'products', 'action', 60),
    _p('can_products_download', '下载成品', 'products', 'action', 70),
    _p('can_products_import', '导入成品', 'products', 'action', 80),


    # ---------- 资材量下载 ----------
    _p('can_material_download', '资材量下载页面访问', 'material_download', 'page', 10),
    _p('can_material_download_download', '下载资材量', 'material_download', 'action', 20),
    _p('can_material_download_update', '更新资材量', 'material_download', 'action', 30),

    # ---------- RW对比 ----------
    _p('can_rw_comparison', 'RW对比页面访问', 'rw_comparison', 'page', 10),
    _p('can_rw_comparison_compare', '执行对比', 'rw_comparison', 'action', 20),
    _p('can_rw_comparison_download', '下载结果', 'rw_comparison', 'action', 30),

    # ---------- 资材换算 ----------
    _p('can_material_calculator', '资材换算页面访问', 'material_calculator', 'page', 10),

    # ---------- 投入计划书 ----------
    _p('can_invest_tidy', '投入计划书页面访问', 'invest_tidy', 'page', 10),
    _p('can_invest_tidy_upload', '上传/重新上传', 'invest_tidy', 'action', 20),
    _p('can_invest_tidy_download', '下载/批量下载', 'invest_tidy', 'action', 30),
    _p('can_invest_tidy_delete', '删除入库记录', 'invest_tidy', 'action', 40),

    # ---------- 波纹管位置 ----------
    _p('can_corrugated_location', '波纹管位置录入页面访问', 'corrugated_location', 'page', 10),

    # ---------- 标签打印 ----------
    _p('can_label_print', '标签打印页面访问', 'label_print', 'page', 10),
    _p('can_label_print_manage', '管理标签模版', 'label_print', 'action', 20),

    # ---------- 数据备份管理 ----------
    _p('can_data_management', '数据备份管理页面访问', 'data_management', 'page', 10),

    # ---------- 关于 ----------
    _p('can_about', '关于页面访问', 'about', 'page', 10),

    # ---------- 汽车厂装车实际 ----------
    _p('can_auto_loading', '装车实际页面访问', 'auto_loading', 'page', 10),
    _p('can_auto_loading_upload', '上传', 'auto_loading', 'action', 20),
    _p('can_auto_loading_delete', '删除', 'auto_loading', 'action', 30),
    _p('can_auto_loading_export', '导出', 'auto_loading', 'action', 40),

    # ---------- 系统管理 ----------
    _p('can_page', '系统管理菜单显示', 'system_management', 'page', 10),
    _p('can_system_management', '系统管理权限', 'system_management', 'action', 20),
    _p('can_menu_management', '菜单管理(全局侧边栏配置)', 'system_management', 'action', 30),
    _p('can_ops_task', '白名单运维任务', 'system_management', 'page', 40,
       '仅允许执行预登记的脚本任务，不提供任意命令执行'),

    # ---------- 用户与权限管理 ----------
    _p('can_user_mgmt_add_user', '添加用户', 'user_management', 'action', 10),
    _p('can_user_mgmt_change_password', '修改密码', 'user_management', 'action', 20),
    _p('can_user_mgmt_reset_password', '重置密码', 'user_management', 'action', 30),
    _p('can_user_mgmt_edit_user', '编辑人员信息', 'user_management', 'action', 35),
    _p('can_user_mgmt_manage_permissions', '管理用户权限', 'user_management', 'action', 40),
    _p('can_user_mgmt_delete_user', '删除用户', 'user_management', 'action', 50),

    # ---------- 补线打端子 - LOT登录 ----------
    _p('can_wire_lot_login', 'LOT登录页面访问', 'wire_lot_login', 'page', 10),
    _p('can_wire_lot_login_add', '新增LOT', 'wire_lot_login', 'action', 20),
    _p('can_wire_lot_login_upload', '上传LOT资料', 'wire_lot_login', 'action', 30),
    _p('can_wire_lot_login_clear', '清空LOT', 'wire_lot_login', 'action', 40),
    _p('can_wire_lot_login_download', '下载LOT', 'wire_lot_login', 'action', 50),

    # ---------- 补线打端子 - 扫描录入 ----------
    _p('can_wire_scan_entry', '扫描录入页面访问', 'wire_scan_entry', 'page', 10),
    _p('can_wire_scan_entry_scan', '扫描', 'wire_scan_entry', 'action', 20),
    _p('can_wire_scan_entry_save', '保存', 'wire_scan_entry', 'action', 30),
    _p('can_wire_scan_entry_edit', '编辑', 'wire_scan_entry', 'action', 40),
    _p('can_wire_scan_entry_delete', '删除', 'wire_scan_entry', 'action', 50),
    _p('can_wire_scan_entry_download', '下载', 'wire_scan_entry', 'action', 60),

    # ---------- 补线打端子 - 压高登陆 ----------
    _p('can_wire_crimp_login', '压高登陆页面访问', 'wire_crimp_login', 'page', 10),
    _p('can_wire_crimp_login_upload', 'Excel批量导入/删除', 'wire_crimp_login', 'action', 20),

    # ---------- 补线打端子 - 数据下载 ----------
    _p('can_wire_data_download', '数据下载页面访问', 'wire_data_download', 'page', 10),
    _p('can_wire_data_download_query', '查询', 'wire_data_download', 'action', 20),
    _p('can_wire_data_download_download', '下载', 'wire_data_download', 'action', 30),
    _p('can_wire_data_download_edit', '编辑', 'wire_data_download', 'action', 40),
    _p('can_wire_data_download_delete', '删除', 'wire_data_download', 'action', 50),

    # ---------- 补线打端子 - 补线返回确认 ----------
    _p('can_wire_return_confirm', '补线返回确认页面访问', 'wire_return_confirm', 'page', 10),
    _p('can_wire_return_confirm_submit', '扫描确认/删除', 'wire_return_confirm', 'action', 20),

    # ---------- 资材每日入库 ----------
    _p('can_material_inbound_daily', '每日入库页面访问', 'material_inbound_daily', 'page', 10),
    _p('can_material_inbound_daily_upload', '上传', 'material_inbound_daily', 'action', 20),
    _p('can_material_inbound_daily_add', '新增', 'material_inbound_daily', 'action', 30),
    _p('can_material_inbound_daily_edit', '编辑', 'material_inbound_daily', 'action', 40),
    _p('can_material_inbound_daily_delete', '删除', 'material_inbound_daily', 'action', 50),
    _p('can_material_inbound_daily_download', '下载', 'material_inbound_daily', 'action', 60),

    # ---------- 资材入库 ----------
    _p('can_material_inbound', '资材入库页面访问', 'material_inbound', 'page', 10),
    _p('can_material_inbound_scan', '扫码入库', 'material_inbound', 'action', 20),
    _p('can_material_inbound_submit', '提交入库', 'material_inbound', 'action', 30),
    _p('can_material_inbound_revoke', '撤销入库', 'material_inbound', 'action', 40),

    # ---------- 在库管理 ----------
    _p('can_inventory_stock', '在库管理页面访问', 'inventory_stock', 'page', 10),
    _p('can_inventory_stock_edit', '新增/编辑在库记录', 'inventory_stock', 'action', 20),
    _p('can_inventory_stock_delete', '删除在库记录', 'inventory_stock', 'action', 30),
    _p('can_inventory_stock_import', '导入在库数据', 'inventory_stock', 'action', 40),

    # ---------- 资材在库（HISSMES 实时查询） ----------
    _p('can_hissmes_stock', '资材在库页面访问', 'hissmes_stock', 'page', 10),
    _p('can_hissmes_stock_export', '导出资材在库清单', 'hissmes_stock', 'action', 20),
    # 资材在库 / 完成品在库查询 / 切压投入指示 三个页面共用
    _p('can_hissmes_factory_switch', '切换查询工厂', 'hissmes_stock', 'action', 30,
       '未授权时工厂固定为青岛，不可切换'),

    # ---------- 完成品在库查询（HISSMES 实时查询） ----------
    _p('can_hissmes_product', '完成品在库查询页面访问', 'hissmes_product', 'page', 10),
    _p('can_hissmes_product_export', '导出完成品在库清单', 'hissmes_product', 'action', 20),

    # ---------- 切压投入指示（HISSMES 实时查询） ----------
    _p('can_hissmes_supplier', '切压投入指示页面访问', 'hissmes_supplier', 'page', 10),
    _p('can_hissmes_supplier_export', '导出切压投入指示清单', 'hissmes_supplier', 'action', 20),

    # ---------- 计划外产品出入库（HISSMES 实时查询） ----------
    _p('can_hissmes_unplanned', '计划外产品出入库页面访问', 'hissmes_unplanned', 'page', 10),
    _p('can_hissmes_unplanned_export', '导出计划外产品出入库清单', 'hissmes_unplanned', 'action', 20),

    # ---------- 资材出入库（HISSMES 实时查询） ----------
    _p('can_hissmes_mt_outhouse', '资材出入库页面访问', 'hissmes_mt_outhouse', 'page', 10),
    _p('can_hissmes_mt_outhouse_export', '导出资材出入库清单', 'hissmes_mt_outhouse', 'action', 20),

    # ---------- 包装实际查询（HISSMES 实时查询） ----------
    _p('can_hissmes_package_result', '包装实际查询页面访问', 'hissmes_package_result', 'page', 10),
    _p('can_hissmes_package_result_export', '导出包装实际查询清单', 'hissmes_package_result', 'action', 20),

    # ---------- 出入库管理 ----------
    _p('can_inventory_stock_mobile', '出入库管理页面访问', 'inventory_stock_mobile', 'page', 10),
    _p('can_inventory_stock_mobile_submit', '提交出入库', 'inventory_stock_mobile', 'action', 20),

    # ---------- 盘点数据登录 ----------
    _p('can_inventory_login', '盘点数据登录页面访问', 'inventory_login', 'page', 10),
    _p('can_inventory_login_edit', '编辑盘点班组', 'inventory_login', 'action', 20),

    # ---------- 盘点实查 ----------
    _p('can_inventory_check', '盘点实查页面访问', 'inventory_check', 'page', 10),
    _p('can_inventory_check_submit', '提交盘点实查', 'inventory_check', 'action', 20),

    # ---------- 盘点数据汇总 ----------
    _p('can_inventory_summary', '数据汇总页面访问', 'inventory_summary', 'page', 10),
    _p('can_inventory_summary_delete', '删除盘点记录', 'inventory_summary', 'action', 20),

    # ---------- 不良品登录 ----------
    _p('can_defective_login', '不良品登录页面访问', 'defective_login', 'page', 10),
    _p('can_defective_login_submit', '提交不良品登录', 'defective_login', 'action', 20),
    _p('can_defective_login_delete', '删除不良品记录', 'defective_login', 'action', 30),

    # ---------- 不良品清单导出 ----------
    _p('can_defective_export', '不良品导出页面访问', 'defective_export', 'page', 10),
    _p('can_defective_export_download', '导出不良品清单', 'defective_export', 'action', 20),

    # ---------- NAS文件搜索 ----------
    _p('can_nas_file_search', '页面访问', 'nas_file_search', 'page', 10),
    _p('can_nas_file_search_config', 'NAS 连接配置', 'nas_file_search', 'action', 20),
    _p('can_nas_file_search_search', '上传 Excel 并搜索', 'nas_file_search', 'action', 30),
    _p('can_nas_file_search_import', '导入文件管理', 'nas_file_search', 'action', 40),

    # ---------- MES分组 ----------
    _p('can_mes_group', 'MES分组页面访问', 'mes_group', 'page', 10),
    _p('can_mes_group_add', '新增分组', 'mes_group', 'action', 20),
    _p('can_mes_group_edit', '编辑分组', 'mes_group', 'action', 30),
    _p('can_mes_group_delete', '删除分组', 'mes_group', 'action', 40),
    _p('can_mes_group_download', '下载分组数据', 'mes_group', 'action', 50),
    _p('can_mes_group_unmask', '查看结算单价/金额', 'mes_group', 'action', 60),

    # ---------- 计划登录 ----------
    _p('can_mes_plan', '计划登录页面访问', 'mes_plan', 'page', 10),
    _p('can_mes_plan_add', '新增计划', 'mes_plan', 'action', 20),
    _p('can_mes_plan_edit', '编辑计划', 'mes_plan', 'action', 30),
    _p('can_mes_plan_delete', '删除计划', 'mes_plan', 'action', 40),
    _p('can_mes_plan_download', '导出计划', 'mes_plan', 'action', 50),
    _p('can_mes_plan_multi', '同LOT多次计划登录', 'mes_plan', 'action', 60,
       '默认同一 LOT 只允许登录一次计划；开启后允许重复登录'),
    _p('can_mes_plan_batch_delete', '批量删除计划', 'mes_plan', 'action', 70),

    # ---------- 生产入库 ----------
    _p('can_mes_production', '生产入库页面访问', 'mes_production', 'page', 10),
    _p('can_mes_production_add', '新增入库', 'mes_production', 'action', 20),
    _p('can_mes_production_edit', '编辑入库', 'mes_production', 'action', 30),
    _p('can_mes_production_delete', '删除入库', 'mes_production', 'action', 40),
    _p('can_mes_production_download', '导出入库', 'mes_production', 'action', 50),
    _p('can_mes_production_unmask', '查看生产入库单价', 'mes_production', 'action', 60),
    _p('can_mes_production_batch_delete', '批量删除入库', 'mes_production', 'action', 70),

    # ---------- 品质检查(包装) ----------
    _p('can_mes_quality', '品质检查页面访问', 'mes_quality', 'page', 10),
    _p('can_mes_quality_add', '新增检查', 'mes_quality', 'action', 20),
    _p('can_mes_quality_edit', '编辑检查', 'mes_quality', 'action', 30),
    _p('can_mes_quality_delete', '删除检查', 'mes_quality', 'action', 40),
    _p('can_mes_quality_download', '导出检查', 'mes_quality', 'action', 50),
    _p('can_mes_quality_batch_delete', '批量删除检查', 'mes_quality', 'action', 60),

    # ---------- 单价登陆 ----------
    _p('can_mes_price', '单价登陆页面访问', 'mes_price', 'page', 10),
    _p('can_mes_price_add', '新增单价', 'mes_price', 'action', 20),
    _p('can_mes_price_edit', '编辑单价', 'mes_price', 'action', 30),
    _p('can_mes_price_delete', '删除单价', 'mes_price', 'action', 40),
    _p('can_mes_price_download', '导出单价', 'mes_price', 'action', 50),
    _p('can_mes_price_customer', '业体维护', 'mes_price', 'action', 60),
]

# 权限编码集合，供快速校验
PERMISSION_CODES = {item['code'] for item in PERMISSION_CATALOG}

# 页面类权限编码集合
PAGE_PERMISSION_CODES = {item['code'] for item in PERMISSION_CATALOG
                         if item['permission_type'] == 'page'}
