/* 从 user_management.html 拆分的页面脚本（自动外移的纯 JS 块） */
        // 全局变量，存储所有权限信息
        // 打开弹窗时从服务端加载的权限集合（用于保存时保留页面上无复选框的权限）
        let loadedPermissions = [];
        const allPermissions = {
            // 基础权限
            'can_upload': { id: 'can_upload', name: '上传权限' },
            'can_delete': { id: 'can_delete', name: '删除权限' },
            'can_batch_delete': { id: 'can_batch_delete', name: '批量删除权限' },
            'can_page': { id: 'can_page', name: '用户与权限页面可见' },
            
            // 页面访问权限
            // 车种相关权限保留但不展示（用于将来启用）
            'can_vehicle_types': { id: 'can_vehicle_types', name: '车种管理页面' },
            'can_vehicle_types_add': { id: 'can_vehicle_types_add', name: '添加车种' },
            'can_vehicle_types_edit': { id: 'can_vehicle_types_edit', name: '编辑车种' },
            'can_vehicle_types_delete': { id: 'can_vehicle_types_delete', name: '删除车种' },
            'can_vehicle_types_download': { id: 'can_vehicle_types_download', name: '下载车种' },
            'can_vehicle_types_batch_add': { id: 'can_vehicle_types_batch_add', name: '批量添加车种' },
            'can_vehicle_types_batch_delete': { id: 'can_vehicle_types_batch_delete', name: '批量删除车种' },
            'can_vehicle_types_import': { id: 'can_vehicle_types_import', name: '导入车种(Excel)' },
            'can_products': { id: 'can_products', name: '成品管理页面' },
            'can_material_download': { id: 'can_material_download', name: '资材量下载页面' },
            'can_file_management': { id: 'can_file_management', name: '文件管理页面' },
            'can_file_comparison': { id: 'can_file_comparison', name: '数据对比页面' },
            'can_rw_comparison': { id: 'can_rw_comparison', name: 'RW对比页面' },
            'can_rw_comparison_compare': { id: 'can_rw_comparison_compare', name: '对比文件' },
            'can_rw_comparison_download': { id: 'can_rw_comparison_download', name: '下载对比结果' },
            'can_sub_list': { id: 'can_sub_list', name: 'SubList页面' },
            'can_usage_list': { id: 'can_usage_list', name: 'UsageList页面' },
            
            // 成品页面按钮权限
            'can_products_add': { id: 'can_products_add', name: '添加成品' },
            'can_products_edit': { id: 'can_products_edit', name: '编辑成品' },
            'can_products_delete': { id: 'can_products_delete', name: '删除成品' },
            'can_products_download': { id: 'can_products_download', name: '下载成品' },
            'can_products_import': { id: 'can_products_import', name: '导入成品' },
            'can_products_batch_add': { id: 'can_products_batch_add', name: '批量添加成品' },
            'can_products_batch_delete': { id: 'can_products_batch_delete', name: '批量删除成品' },
            
            // 车种按钮项不注册
            
            // 资材量下载页面按钮权限
            'can_material_download_download': { id: 'can_material_download_download', name: '下载资材量' },
            'can_material_download_update': { id: 'can_material_download_update', name: '更新资材量' },
            
            // 文件管理页面按钮权限
            'can_file_management_upload': { id: 'can_file_management_upload', name: '上传文件' },
            'can_file_management_delete': { id: 'can_file_management_delete', name: '删除文件（单个）' },
            'can_file_management_download': { id: 'can_file_management_download', name: '下载文件' },
            'can_file_management_export_file_list': { id: 'can_file_management_export_file_list', name: '下载文件清单明细' },
            
            // 数据对比页面按钮权限
            'can_file_comparison_compare': { id: 'can_file_comparison_compare', name: '对比文件' },
            'can_file_comparison_download': { id: 'can_file_comparison_download', name: '下载对比结果' },
            
            // SubList页面按钮权限
            'can_sub_list_add': { id: 'can_sub_list_add', name: '添加SubList' },
            'can_sub_list_edit': { id: 'can_sub_list_edit', name: '编辑SubList' },
            'can_sub_list_delete': { id: 'can_sub_list_delete', name: '删除SubList' },
            'can_sub_list_download': { id: 'can_sub_list_download', name: '下载SubList' },
            'can_sub_list_show_differences': { id: 'can_sub_list_show_differences', name: '显示差异' },
            
            // UsageList页面按钮权限
            'can_usage_list_add': { id: 'can_usage_list_add', name: '添加UsageList' },
            'can_usage_list_edit': { id: 'can_usage_list_edit', name: '编辑UsageList' },
            'can_usage_list_delete': { id: 'can_usage_list_delete', name: '删除UsageList' },
            'can_usage_list_download': { id: 'can_usage_list_download', name: '下载UsageList' },

            // 其他页面访问权限
            'can_material_calculator': { id: 'can_material_calculator', name: '资材换算页面' },
            'can_invest_tidy': { id: 'can_invest_tidy', name: '投入计划书页面' },
            'can_auto_loading': { id: 'can_auto_loading', name: '汽车厂装车实际页面' },
            'can_auto_loading_upload': { id: 'can_auto_loading_upload', name: '上传装车实际数据' },
            'can_auto_loading_delete': { id: 'can_auto_loading_delete', name: '删除装车实际数据' },
            'can_auto_loading_export': { id: 'can_auto_loading_export', name: '导出装车实际数据' },
            'can_data_management': { id: 'can_data_management', name: '数据管理页面' },
            'can_corrugated_location': { id: 'can_corrugated_location', name: '波纹管位置页面' },
            'can_index': { id: 'can_index', name: '首页/仪表盘' },

            // 补线打端子页面权限
            'can_wire_lot_login': { id: 'can_wire_lot_login', name: 'LOT登录页面' },
            'can_wire_lot_login_add': { id: 'can_wire_lot_login_add', name: '手动登录' },
            'can_wire_lot_login_upload': { id: 'can_wire_lot_login_upload', name: 'Excel批量导入' },
            'can_wire_lot_login_clear': { id: 'can_wire_lot_login_clear', name: '清空列表' },
            'can_wire_lot_login_download': { id: 'can_wire_lot_login_download', name: '下载LOT登录' },
            'can_wire_scan_entry': { id: 'can_wire_scan_entry', name: '扫描录入页面' },
            'can_wire_scan_entry_scan': { id: 'can_wire_scan_entry_scan', name: '扫码/手动添加' },
            'can_wire_scan_entry_save': { id: 'can_wire_scan_entry_save', name: '保存数据' },
            'can_wire_scan_entry_edit': { id: 'can_wire_scan_entry_edit', name: '修改记录' },
            'can_wire_scan_entry_delete': { id: 'can_wire_scan_entry_delete', name: '删除记录' },
            'can_wire_scan_entry_download': { id: 'can_wire_scan_entry_download', name: '下载扫描数据' },
            'can_wire_data_download': { id: 'can_wire_data_download', name: '数据下载页面' },
            'can_wire_data_download_query': { id: 'can_wire_data_download_query', name: '查询数据' },
            'can_wire_data_download_download': { id: 'can_wire_data_download_download', name: '下载Excel' },
            'can_wire_data_download_edit': { id: 'can_wire_data_download_edit', name: '修改记录' },
            'can_wire_data_download_delete': { id: 'can_wire_data_download_delete', name: '删除记录' },
            'can_wire_crimp_login': { id: 'can_wire_crimp_login', name: '压高登陆页面' },
            'can_wire_crimp_login_upload': { id: 'can_wire_crimp_login_upload', name: 'Excel批量导入' },
            'can_wire_return_confirm': { id: 'can_wire_return_confirm', name: '补线返回确认页面' },
            'can_wire_return_confirm_submit': { id: 'can_wire_return_confirm_submit', name: '扫描确认返回' },
            // 资材入库
            'can_material_inbound_daily': { id: 'can_material_inbound_daily', name: '资材每日入库页面' },
            'can_material_inbound_daily_upload': { id: 'can_material_inbound_daily_upload', name: 'Excel上传明细' },
            'can_material_inbound_daily_add': { id: 'can_material_inbound_daily_add', name: '手动新增明细' },
            'can_material_inbound_daily_edit': { id: 'can_material_inbound_daily_edit', name: '编辑明细' },
            'can_material_inbound_daily_delete': { id: 'can_material_inbound_daily_delete', name: '删除明细' },
            'can_material_inbound_daily_download': { id: 'can_material_inbound_daily_download', name: '导出明细' },
            'can_material_inbound': { id: 'can_material_inbound', name: '资材入库页面' },
            'can_material_inbound_scan': { id: 'can_material_inbound_scan', name: '扫码/搜索定位' },
            'can_material_inbound_submit': { id: 'can_material_inbound_submit', name: '提交入库' },
            'can_material_inbound_revoke': { id: 'can_material_inbound_revoke', name: '撤销入库' },
            // 盘点管理
            'can_inventory_login': { id: 'can_inventory_login', name: '盘点数据登录页面' },
            'can_inventory_check': { id: 'can_inventory_check', name: '盘点实查页面' },
            'can_inventory_summary': { id: 'can_inventory_summary', name: '数据汇总页面' },
            'can_inventory_login_edit': { id: 'can_inventory_login_edit', name: '编辑盘点班组' },
            'can_inventory_check_submit': { id: 'can_inventory_check_submit', name: '提交盘点实查' },
            'can_inventory_summary_delete': { id: 'can_inventory_summary_delete', name: '删除盘点记录' },
            // NAS文件搜索
            'can_nas_file_search': { id: 'can_nas_file_search', name: 'NAS文件搜索页面' },
            'can_nas_file_search_config': { id: 'can_nas_file_search_config', name: 'NAS 连接配置' },
            'can_nas_file_search_search': { id: 'can_nas_file_search_search', name: '上传 Excel 并搜索' },
            'can_nas_file_search_import': { id: 'can_nas_file_search_import', name: '导入文件管理' },
            // 不良品登录
            'can_defective_login': { id: 'can_defective_login', name: '不良品登录页面' },
            'can_defective_login_submit': { id: 'can_defective_login_submit', name: '提交不良品登录' },
            'can_defective_login_delete': { id: 'can_defective_login_delete', name: '删除不良品记录' },
            // 不良品清单导出
            'can_defective_export': { id: 'can_defective_export', name: '不良品导出页面' },
            'can_defective_export_download': { id: 'can_defective_export_download', name: '导出不良品清单' },
            // MES分组
            'can_mes_group': { id: 'can_mes_group', name: 'MES分组页面' },
            'can_mes_group_add': { id: 'can_mes_group_add', name: '新增分组' },
            'can_mes_group_edit': { id: 'can_mes_group_edit', name: '编辑分组' },
            'can_mes_group_delete': { id: 'can_mes_group_delete', name: '删除分组' },
            'can_mes_group_download': { id: 'can_mes_group_download', name: '下载分组数据' },
            'can_mes_group_unmask': { id: 'can_mes_group_unmask', name: '查看结算单价/金额' },
            // 计划登录
            'can_mes_plan': { id: 'can_mes_plan', name: '计划登录页面' },
            'can_mes_plan_add': { id: 'can_mes_plan_add', name: '新增计划' },
            'can_mes_plan_edit': { id: 'can_mes_plan_edit', name: '编辑计划' },
            'can_mes_plan_delete': { id: 'can_mes_plan_delete', name: '删除计划' },
            'can_mes_plan_download': { id: 'can_mes_plan_download', name: '导出计划' },
            // 生产入库
            'can_mes_production': { id: 'can_mes_production', name: '生产入库页面' },
            'can_mes_production_add': { id: 'can_mes_production_add', name: '新增入库' },
            'can_mes_production_edit': { id: 'can_mes_production_edit', name: '编辑入库' },
            'can_mes_production_delete': { id: 'can_mes_production_delete', name: '删除入库' },
            'can_mes_production_download': { id: 'can_mes_production_download', name: '导出入库' },
            'can_mes_production_unmask': { id: 'can_mes_production_unmask', name: '查看生产入库单价' },
            // 品质检查(包装)
            'can_mes_quality': { id: 'can_mes_quality', name: '品质检查页面' },
            'can_mes_quality_add': { id: 'can_mes_quality_add', name: '新增检查' },
            'can_mes_quality_edit': { id: 'can_mes_quality_edit', name: '编辑检查' },
            'can_mes_quality_delete': { id: 'can_mes_quality_delete', name: '删除检查' },
            'can_mes_quality_download': { id: 'can_mes_quality_download', name: '导出检查' },
            // 单价登陆
            'can_mes_price': { id: 'can_mes_price', name: '单价登陆页面' },
            'can_mes_price_add': { id: 'can_mes_price_add', name: '新增单价' },
            'can_mes_price_edit': { id: 'can_mes_price_edit', name: '编辑单价' },
            'can_mes_price_delete': { id: 'can_mes_price_delete', name: '删除单价' },
            'can_mes_price_download': { id: 'can_mes_price_download', name: '导出单价' },
            // 在库管理
            'can_inventory_stock': { id: 'can_inventory_stock', name: '在库管理页面' },
            'can_inventory_stock_edit': { id: 'can_inventory_stock_edit', name: '新增/编辑在库' },
            'can_inventory_stock_delete': { id: 'can_inventory_stock_delete', name: '删除在库' },
            'can_inventory_stock_import': { id: 'can_inventory_stock_import', name: '导入在库数据' },
            // 出入库管理（移动端）
            'can_inventory_stock_mobile': { id: 'can_inventory_stock_mobile', name: '出入库管理页面' },
            'can_inventory_stock_mobile_submit': { id: 'can_inventory_stock_mobile_submit', name: '提交出入库' }
        };

        // 权限管理服务
        const PermissionService = {
            // 用户权限缓存
            userPermissions: null,
            isAdmin: false,

            // 初始化权限数据
            async init() {
                try {
                    // 检查用户是否为管理员
                    this.isAdmin = !!(window.UM_CONFIG && window.UM_CONFIG.isAdmin);

                    // 如果是管理员，拥有所有权限
                    if (this.isAdmin) {
                        this.userPermissions = new Set(Object.keys(allPermissions));
                        return;
                    }

                    // 如果用户未登录，没有权限
                    if (!(window.UM_CONFIG && window.UM_CONFIG.userId)) {
                        this.userPermissions = new Set();
                        return;
                    }

                    // 从服务器获取用户权限
                    const response = await fetch('/api/users/' + (window.UM_CONFIG && window.UM_CONFIG.userId) + '/permissions');
                    if (!response.ok) {
                        throw new Error('获取用户权限失败');
                    }

                    const data = await response.json();
                    const normalize = (perm) => (perm === 'can_vehicle_types_import_excel' ? 'can_vehicle_types_import' : perm);
                    const perms = (data.permissions || []).map(normalize);
                    this.userPermissions = new Set(perms);
                } catch (error) {
                    console.error('初始化权限失败:', error);
                    this.userPermissions = new Set();
                }
            },

            // 检查用户是否拥有特定权限
            hasPermission(permissionName) {
                // 如果未初始化，尝试初始化
                if (this.userPermissions === null) {
                    this.init();
                    return false;
                }

                // 管理员拥有所有权限
                if (this.isAdmin) {
                    return true;
                }

                // 检查用户是否拥有指定权限
                return this.userPermissions.has(permissionName);
            },

            // 刷新权限数据
            async refresh() {
                await this.init();
            }
        };

        // 模态框事件监听
        document.addEventListener('DOMContentLoaded', async function() {
            // 初始化权限服务
            await PermissionService.init();

            // 根据权限控制UI元素显示
            if (!PermissionService.hasPermission('can_page')) {
                // 如果没有用户管理页面权限，重定向到首页
                window.location.href = (window.UM_CONFIG && window.UM_CONFIG.indexUrl) || '/';
            }

            // 控制添加用户按钮显示
            const addUserBtn = document.getElementById('addUserBtn');
            if (!PermissionService.hasPermission('can_page')) {
                addUserBtn.style.display = 'none';
            }

            // 修改密码模态框事件
            const changePasswordModal = document.getElementById('changePasswordModal');
            changePasswordModal.addEventListener('show.bs.modal', function(event) {
                const button = event.relatedTarget;
                const userId = button.getAttribute('data-user-id');
                const username = button.getAttribute('data-username');

                // 调试：打印获取到的 user_id
                console.log('获取到的 user_id:', userId);

                document.getElementById('change_user_id').value = userId;
                document.getElementById('change_username').textContent = username;
            });

            // 密码验证函数
            function validatePasswords(passwordId, confirmId, passwordErrorId, confirmErrorId) {
                const password = document.getElementById(passwordId).value;
                const confirmPassword = document.getElementById(confirmId).value;
                const passwordError = document.getElementById(passwordErrorId);
                const confirmError = document.getElementById(confirmErrorId);

                let isValid = true;

                // 验证两次密码是否一致
                if (password !== confirmPassword) {
                    confirmError.textContent = '两次输入的密码不一致';
                    isValid = false;
                } else {
                    confirmError.textContent = '';
                }

                return isValid;
            }

            // 添加用户表单提交
            document.getElementById('addUserForm').addEventListener('submit', function(e) {
                // 验证密码
                if (!validatePasswords('add_password', 'add_confirm_password', 'add_password_error', 'add_confirm_password_error')) {
                    e.preventDefault();
                    return;
                }

                // 显示加载指示器
                document.getElementById('addUserLoader').style.display = 'inline-block';
            });

            // 修改密码表单提交
            document.getElementById('changePasswordForm').addEventListener('submit', function(e) {
                // 验证密码
                if (!validatePasswords('change_password', 'change_confirm_password', 'change_password_error', 'change_confirm_password_error')) {
                    e.preventDefault();
                    return;
                }

                // 显示加载指示器
                document.getElementById('changePasswordLoader').style.display = 'inline-block';
            });

            // 重置密码模态框事件
            const resetPasswordModal = document.getElementById('resetPasswordModal');
            resetPasswordModal.addEventListener('show.bs.modal', function(event) {
                const button = event.relatedTarget;
                const userId = button.getAttribute('data-user-id');
                const username = button.getAttribute('data-username');

                document.getElementById('reset_user_id').value = userId;
                document.getElementById('reset_username').textContent = username;
            });

            // 删除用户模态框事件
            const deleteUserModal = document.getElementById('deleteUserModal');
            deleteUserModal.addEventListener('show.bs.modal', function(event) {
                const button = event.relatedTarget;
                const userId = button.getAttribute('data-user-id');
                const username = button.getAttribute('data-username');

                document.getElementById('delete_user_id').value = userId;
                document.getElementById('delete_username').textContent = username;
            });

            // 账号启用/禁用模态框事件
            const toggleUserStatusModal = document.getElementById('toggleUserStatusModal');
            toggleUserStatusModal.addEventListener('show.bs.modal', function(event) {
                const button = event.relatedTarget;
                const userId = button.getAttribute('data-user-id');
                const username = button.getAttribute('data-username');
                const active = button.getAttribute('data-active');
                const isEnabling = active === '0'; // 当前禁用 -> 本次操作是启用

                document.getElementById('toggle_user_id').value = userId;
                document.getElementById('toggle_user_enable').value = isEnabling ? '1' : '0';
                document.getElementById('toggleUserStatusModalLabel').textContent = isEnabling ? '启用账号' : '禁用账号';
                document.getElementById('toggleStatusTip').textContent = isEnabling
                    ? '确认启用账号 ' + username + '？启用后该账号可正常登录并恢复原有权限。'
                    : '确认禁用账号 ' + username + '？禁用后该账号将无法登录，已登录的会话会在下次请求时被强制退出。';
                const submitBtn = document.getElementById('toggleStatusSubmitBtn');
                submitBtn.className = 'btn ' + (isEnabling ? 'btn-success' : 'btn-danger');
                submitBtn.textContent = isEnabling ? '确认启用' : '确认禁用';
            });

            // 权限管理模态框事件
            const permissionManagementModal = document.getElementById('permissionManagementModal');
            permissionManagementModal.addEventListener('show.bs.modal', function(event) {
                const button = event.relatedTarget;
                const userId = button.getAttribute('data-user-id');
                const username = button.getAttribute('data-username');

                document.getElementById('permission_user_id').value = userId;
                document.getElementById('permission_username').textContent = username;

                // 清空权限选择
                Object.values(allPermissions).forEach(perm => {
                    const element = document.getElementById(perm.id);
                    if (element) {
                        element.checked = false;
                    }
                });

                // 清空页面复选框状态
                const pageCheckboxes = document.querySelectorAll('.page-checkbox');
                pageCheckboxes.forEach(checkbox => {
                    checkbox.checked = false;
                    checkbox.indeterminate = false;
                });

                // 显示加载中
                document.getElementById('current-permissions-preview').innerHTML = '<span class="text-muted">加载中...</span>';

                // 通过AJAX获取用户的权限信息
                fetch(`/api/users/${userId}/permissions`)
                    .then(response => {
                        if (!response.ok) {
                            throw new Error('Network response was not ok');
                        }
                        return response.json();
                    })
                    .then(data => {
                        console.log('权限数据:', data);
                        // 处理返回的权限数据
                        if (data.permissions) {
                            loadedPermissions = data.permissions.slice();
                            const normalize = (perm) => (perm === 'can_vehicle_types_import_excel' ? 'can_vehicle_types_import' : perm);
                            data.permissions.forEach(rawPerm => {
                                const perm = normalize(rawPerm);
                                if (allPermissions[perm]) {
                                    const element = document.getElementById(allPermissions[perm].id);
                                    if (element) {
                                        element.checked = true;
                                    } else {
                                        console.warn('权限元素不存在:', allPermissions[perm].id);
                                    }
                                }
                            });
                        }
                        
                        // 更新页面复选框状态
                        updatePageCheckboxStates();
                        updatePermissionPreview();
                        
                        // 绑定页面权限联动事件
                        setTimeout(() => {
                            bindPagePermissionEvents();
                        }, 100);
                    })
                    .catch(error => {
                        console.error('Error fetching permissions:', error);
                        document.getElementById('current-permissions-preview').innerHTML = '<span class="text-muted">获取权限信息失败</span>';
                    });

            });

            // 权限管理弹窗隐藏时清空状态
            permissionManagementModal.addEventListener('hidden.bs.modal', function() {
                // 清空权限选择
                Object.values(allPermissions).forEach(perm => {
                    const element = document.getElementById(perm.id);
                    if (element) {
                        element.checked = false;
                    }
                });

                // 清空页面复选框状态
                const pageCheckboxes = document.querySelectorAll('.page-checkbox');
                pageCheckboxes.forEach(checkbox => {
                    checkbox.checked = false;
                    checkbox.indeterminate = false;
                });

                // 清空权限预览
                document.getElementById('current-permissions-preview').innerHTML = '<span class="text-muted">无权限</span>';
            });

            // 更新权限预览（按页面分组：有任一二级权限即展示一级标签）
            function updatePermissionPreview() {
                const previewContainer = document.getElementById('current-permissions-preview');

                // 页面与对应“一级显示名”的映射（使用 allPermissions 中的页面项）
                const pageKeyByName = {
                    'products': 'can_products',
                    // 'vehicle_types': 'can_vehicle_types', // 隐藏车种页面，不在预览中展示
                    'material_download': 'can_material_download',
                    'file_management': 'can_file_management',
                    'file_comparison': 'can_file_comparison',
                    'rw_comparison': 'can_rw_comparison',
                    'sub_list': 'can_sub_list',
                    'usage_list': 'can_usage_list',
                    'material_calculator': 'can_material_calculator',
                    'production': 'can_invest_tidy',
                    'data_management': 'can_data_management',
                    'others': 'can_index',
                    'system_management': 'can_system_management',
                    'wire': 'can_wire_lot_login',
                    'material_inbound': 'can_material_inbound',
                    'inventory': 'can_inventory_login',
                    'auto_loading': 'can_auto_loading',
                    'nas_file_search': 'can_nas_file_search',
                    'defective_login': 'can_defective_login',
                    'defective_export': 'can_defective_export',
                    'mes_group': 'can_mes_group',
                    'mes_plan': 'can_mes_plan',
                    'mes_production': 'can_mes_production',
                    'mes_quality': 'can_mes_quality',
                    'mes_price': 'can_mes_price'
                };

                const pageDisplayNames = [];

                Object.entries(pageKeyByName).forEach(([pageName, pageKey]) => {
                    // 查找该页面下的所有二级权限（包含“页面访问”和各按钮权限）
                    const pagePermissions = document.querySelectorAll(`.page-permission[data-page="${pageName}"]`);
                    const anyChecked = Array.from(pagePermissions).some(p => p.checked);

                    if (anyChecked && allPermissions[pageKey]) {
                        pageDisplayNames.push(allPermissions[pageKey].name);
                    }
                });

                if (pageDisplayNames.length > 0) {
                    previewContainer.innerHTML = pageDisplayNames.map(name =>
                        `<span class="permission-tag">${name}</span>`
                    ).join('');
                } else {
                    previewContainer.innerHTML = '<span class="text-muted">无权限</span>';
                }
            }

            // 更新页面复选框状态
            function updatePageCheckboxStates() {
                const pageCheckboxes = document.querySelectorAll('.page-checkbox');
                pageCheckboxes.forEach(checkbox => {
                    const pageName = checkbox.getAttribute('data-page');
                    const pagePermissions = document.querySelectorAll(`.page-permission[data-page="${pageName}"]`);
                    const checkedPermissions = Array.from(pagePermissions).filter(p => p.checked);
                    
                    if (checkedPermissions.length === pagePermissions.length) {
                        checkbox.checked = true;
                        checkbox.indeterminate = false;
                    } else if (checkedPermissions.length > 0) {
                        checkbox.checked = false;
                        checkbox.indeterminate = true;
                    } else {
                        checkbox.checked = false;
                        checkbox.indeterminate = false;
                    }
                });
            }

            // 监听权限复选框变化，实时更新预览
            Object.values(allPermissions).forEach(perm => {
                const element = document.getElementById(perm.id);
                if (element) {
                    element.addEventListener('change', updatePermissionPreview);
                }
            });
            
            // 页面加载时绑定页面权限联动事件
            document.addEventListener('DOMContentLoaded', function() {
                setTimeout(() => {
                    bindPagePermissionEvents();
                }, 500);
            });

            // 绑定页面权限联动事件
            function bindPagePermissionEvents() {
                // 页面权限二级选择逻辑
                const pageCheckboxes = document.querySelectorAll('.page-checkbox');
                pageCheckboxes.forEach(checkbox => {
                    // 移除之前的事件监听器（如果存在）
                    checkbox.removeEventListener('change', checkbox.pageChangeHandler);
                    
                    // 创建新的事件处理函数
                    checkbox.pageChangeHandler = function() {
                        const pageName = this.getAttribute('data-page');
                        const pagePermissions = document.querySelectorAll(`.page-permission[data-page="${pageName}"]`);
                        const isChecked = this.checked;
                        
                        console.log('页面复选框变化:', pageName, isChecked, '找到权限数量:', pagePermissions.length);
                        
                        // 选中/取消选中该页面下的所有权限
                        pagePermissions.forEach(perm => {
                            perm.checked = isChecked;
                            console.log('设置权限:', perm.id, '为:', isChecked);
                        });
                        
                        updatePermissionPreview();
                    };
                    
                    // 添加事件监听器
                    checkbox.addEventListener('change', checkbox.pageChangeHandler);
                });

                // 页面权限变化时检查页面复选框状态
                const pagePermissions = document.querySelectorAll('.page-permission');
                pagePermissions.forEach(permission => {
                    // 移除之前的事件监听器（如果存在）
                    permission.removeEventListener('change', permission.permissionChangeHandler);
                    
                    // 创建新的事件处理函数
                    permission.permissionChangeHandler = function() {
                        const pageName = this.getAttribute('data-page');
                        const pageCheckbox = document.getElementById(`page_${pageName}`);
                        const pagePermissions = document.querySelectorAll(`.page-permission[data-page="${pageName}"]`);
                        const checkedPermissions = Array.from(pagePermissions).filter(p => p.checked);
                        
                        console.log('权限变化:', this.id, '页面:', pageName, '选中数量:', checkedPermissions.length, '总数量:', pagePermissions.length);
                        
                        // 如果该页面下的所有权限都被选中，则选中页面复选框
                        if (checkedPermissions.length === pagePermissions.length) {
                            pageCheckbox.checked = true;
                            pageCheckbox.indeterminate = false;
                        }
                        // 如果该页面下的部分权限被选中，则设置页面复选框为半选状态
                        else if (checkedPermissions.length > 0) {
                            pageCheckbox.checked = false;
                            pageCheckbox.indeterminate = true;
                        }
                        // 如果该页面下的所有权限都未选中，则取消选中页面复选框
                        else {
                            pageCheckbox.checked = false;
                            pageCheckbox.indeterminate = false;
                        }
                        
                        updatePermissionPreview();
                    };
                    
                    // 添加事件监听器
                    permission.addEventListener('change', permission.permissionChangeHandler);
                });
            }

            // 重置密码表单提交
            document.getElementById('resetPasswordForm').addEventListener('submit', function(e) {
                e.preventDefault();

                // 显示加载指示器
                document.getElementById('resetPasswordLoader').style.display = 'inline-block';

                // 提交表单
                this.submit();
            });

            // 删除用户表单提交
            document.getElementById('deleteUserForm').addEventListener('submit', function(e) {
                e.preventDefault();

                // 显示加载指示器
                document.getElementById('deleteUserLoader').style.display = 'inline-block';

                // 提交表单
                this.submit();
            });

            // 权限管理表单提交
            document.getElementById('permissionManagementForm').addEventListener('submit', function(e) {
                e.preventDefault();

                const userId = document.getElementById('permission_user_id').value;
                const checkedPermissions = [];

                // 获取所有选中的权限
                Object.entries(allPermissions).forEach(([key, perm]) => {
                    const element = document.getElementById(perm.id);
                    if (element && element.checked) {
                        checkedPermissions.push(key);
                    }
                });

                // 保留页面上没有对应复选框的权限（如权限组授予的权限、系统管理等），
                // 避免保存时被静默清空，造成「先增加的权限不显示」
                const normalizePerm = (p) => (p === 'can_vehicle_types_import_excel' ? 'can_vehicle_types_import' : p);
                loadedPermissions.forEach(raw => {
                    const perm = normalizePerm(raw);
                    const meta = allPermissions[perm];
                    const element = document.getElementById(meta ? meta.id : perm);
                    if (!element && !checkedPermissions.includes(raw)) {
                        checkedPermissions.push(raw);
                    }
                });

                // 显示加载指示器
                document.getElementById('permissionManagementLoader').style.display = 'inline-block';

                // 使用AJAX提交权限数据
                fetch(`/api/users/${userId}/permissions`, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': document.querySelector('meta[name="csrf-token"]').getAttribute('content')
                    },
                    body: JSON.stringify({
                        permissions: checkedPermissions
                    })
                })
                .then(response => {
                    if (!response.ok) {
                        throw new Error('Network response was not ok');
                    }
                    return response.json();
                })
                .then(data => {
                    // 隐藏加载指示器
                    document.getElementById('permissionManagementLoader').style.display = 'none';

                    if (data.success) {
                        // 显示成功消息
                        const alert = document.createElement('div');
                        alert.className = 'alert alert-success alert-dismissible fade show';
                        alert.innerHTML = '权限更新成功! <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>';
                        document.body.prepend(alert);

                        // 关闭模态框
                        const modal = bootstrap.Modal.getInstance(document.getElementById('permissionManagementModal'));
                        modal.hide();

                        // 刷新页面
                        setTimeout(() => {
                            appRefreshPage();
                        }, 1000);
                    } else {
                        // 显示错误消息
                        const alert = document.createElement('div');
                        alert.className = 'alert alert-danger alert-dismissible fade show';
                        alert.innerHTML = '权限更新失败! <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>';
                        document.body.prepend(alert);
                    }
                })
                .catch(error => {
                    console.error('Error updating permissions:', error);
                    document.getElementById('permissionManagementLoader').style.display = 'none';

                    // 显示错误消息
                    const alert = document.createElement('div');
                    alert.className = 'alert alert-danger alert-dismissible fade show';
                    alert.innerHTML = '权限更新失败! <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>';
                    document.body.prepend(alert);
                });
            });

            // ==================== 复用权限（完全覆盖） ====================
            const copyPermissionModal = document.getElementById('copyPermissionModal');

            // 打开弹窗：记录目标用户，禁用“目标用户自身”作为模板
            copyPermissionModal.addEventListener('show.bs.modal', function(event) {
                const button = event.relatedTarget;
                const targetId = button.getAttribute('data-user-id');
                document.getElementById('copy_target_user_id').value = targetId;
                document.getElementById('copy_target_username').textContent = button.getAttribute('data-username');

                const select = document.getElementById('copy_source_user_id');
                Array.from(select.options).forEach(function(opt) {
                    opt.disabled = (opt.value === targetId);
                });
                select.value = '';
            });

            // 确认复用：读取模板用户权限 -> 完全覆盖写入目标用户
            document.getElementById('copyPermissionConfirmBtn').addEventListener('click', function() {
                const targetId = document.getElementById('copy_target_user_id').value;
                const sourceSelect = document.getElementById('copy_source_user_id');
                const sourceId = sourceSelect.value;
                const sourceName = sourceSelect.options[sourceSelect.selectedIndex]
                    ? sourceSelect.options[sourceSelect.selectedIndex].getAttribute('data-username') : '';

                if (!sourceId) {
                    alert('请选择模板用户');
                    return;
                }
                if (sourceId === targetId) {
                    alert('模板用户与目标用户不能相同');
                    return;
                }

                const loader = document.getElementById('copyPermissionLoader');
                loader.style.display = 'inline-block';
                const csrfToken = document.querySelector('meta[name="csrf-token"]').getAttribute('content');

                // 1) 读取模板用户的有效权限
                fetch(`/api/users/${sourceId}/permissions`)
                    .then(function(resp) {
                        if (!resp.ok) { throw new Error('读取模板用户权限失败'); }
                        return resp.json();
                    })
                    .then(function(data) {
                        const permissions = data.permissions || [];
                        // 2) 完全覆盖：把模板权限整体写入目标用户
                        return fetch(`/api/users/${targetId}/permissions`, {
                            method: 'POST',
                            headers: {
                                'Content-Type': 'application/json',
                                'X-CSRFToken': csrfToken
                            },
                            body: JSON.stringify({ permissions: permissions })
                        });
                    })
                    .then(function(resp) {
                        if (!resp.ok) { throw new Error('复用权限失败'); }
                        return resp.json();
                    })
                    .then(function(data) {
                        loader.style.display = 'none';
                        if (data.success) {
                            const modal = bootstrap.Modal.getInstance(copyPermissionModal);
                            if (modal) { modal.hide(); }
                            const alert = document.createElement('div');
                            alert.className = 'alert alert-success alert-dismissible fade show';
                            alert.innerHTML = `已复用「${sourceName}」的权限到目标用户! <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>`;
                            document.body.prepend(alert);
                            setTimeout(function() { appRefreshPage(); }, 1000);
                        } else {
                            throw new Error(data.error || '复用权限失败');
                        }
                    })
                    .catch(function(error) {
                        console.error('Error copying permissions:', error);
                        loader.style.display = 'none';
                        const alert = document.createElement('div');
                        alert.className = 'alert alert-danger alert-dismissible fade show';
                        alert.innerHTML = '复用权限失败! <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>';
                        document.body.prepend(alert);
                    });
            });

            // 表单输入事件监听 - 实时验证
            document.getElementById('add_password').addEventListener('input', function() {
                validatePasswords('add_password', 'add_confirm_password', 'add_password_error', 'add_confirm_password_error');
            });

            document.getElementById('add_confirm_password').addEventListener('input', function() {
                validatePasswords('add_password', 'add_confirm_password', 'add_password_error', 'add_confirm_password_error');
            });

            document.getElementById('change_password').addEventListener('input', function() {
                validatePasswords('change_password', 'change_confirm_password', 'change_password_error', 'change_confirm_password_error');
            });

            document.getElementById('change_confirm_password').addEventListener('input', function() {
                validatePasswords('change_password', 'change_confirm_password', 'change_password_error', 'change_confirm_password_error');
            });
        });
