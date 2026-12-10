/**
 * 人员与权限页面（标准版 · 中小工厂）
 * ---------------------------------------------------------------
 * 依赖：templates/user_management.html 中的 DOM 与 window.PP_CONFIG
 * 接口：/api/user-mgmt/*（人员）  /rbac/api/*（角色与权限）
 * 约定：所有请求带 X-CSRFToken；业务失败统一抛错，由调用方 toast
 */
(function () {
    'use strict';

    var CFG = window.PP_CONFIG || {};
    var SCOPE_LABELS = { all: '全部数据', department: '本部门数据', self: '本人创建数据' };

    // 页面状态集中管理，避免散落全局变量
    var state = {
        tab: 'personnel',
        meta: { departments: [], positions: [], tenants: [], groups: [], permission_tree: [] },
        users: {
            list: [], page: 1, size: 20, total: 0, pages: 0,
            keyword: '', dept: '', group: '', status: '', admin: '',
            sortBy: 'id', sortDir: 'asc'
        },
        selected: {},          // 已勾选人员 id 集合
        userPool: [],          // 全量人员（预览下拉 / 角色成员）
        roles: [],
        roleId: 0,
        roleOwn: {},           // 当前角色原始权限映射 code -> 'allow' | 'deny'
        roleEffective: {},
        roleScope: 'all',
        roleMembers: {},       // 当前角色成员 id 集合
        memberKeyword: '',
        permChecked: {},       // 权限树勾选（内存为准，搜索不丢状态）
        permKeyword: '',
        openModules: {},
        loaded: { roles: false, preview: false, audit: false }
    };

    // ------------------------------------------------------------------
    // 基础工具
    // ------------------------------------------------------------------
    function $(sel, root) { return (root || document).querySelector(sel); }
    function $$(sel, root) {
        return Array.prototype.slice.call((root || document).querySelectorAll(sel));
    }
    function esc(v) {
        return String(v == null ? '' : v)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }
    function show(el, visible) { if (el) { el.style.display = visible ? '' : 'none'; } }
    function isEmpty(obj) { return !obj || Object.keys(obj).length === 0; }

    /** 轻提示：右下角浮层，3.2 秒自动消失 */
    function toast(msg, type) {
        var area = $('#ppToastArea');
        if (!area) { return; }
        var div = document.createElement('div');
        div.className = 'pp-toast ' + (type || 'info');
        div.textContent = msg;
        area.appendChild(div);
        setTimeout(function () {
            div.style.opacity = '0';
            setTimeout(function () { if (div.parentNode) { div.parentNode.removeChild(div); } }, 220);
        }, 3200);
    }

    /** 统一请求封装：自动附带 CSRF、解析 JSON、统一错误 */
    function api(url, options) {
        options = options || {};
        var opts = {
            method: options.method || 'GET',
            credentials: 'same-origin',
            headers: { 'X-Requested-With': 'XMLHttpRequest' }
        };
        var meta = document.querySelector('meta[name="csrf-token"]');
        if (meta) { opts.headers['X-CSRFToken'] = meta.getAttribute('content'); }
        if (options.form) {
            opts.body = options.form;
        } else if (options.json !== undefined) {
            opts.headers['Content-Type'] = 'application/json';
            opts.body = JSON.stringify(options.json);
        }
        return fetch(url, opts).then(function (res) {
            if (res.status === 401) {
                // 会话过期：回登录页并带回跳地址
                var next = window.location.pathname + window.location.search;
                window.location.href = '/login?next=' + encodeURIComponent(next);
                throw new Error('登录已过期');
            }
            return res.json().catch(function () {
                return { success: false, error: '服务器返回格式异常（HTTP ' + res.status + '）' };
            });
        }).then(function (data) {
            if (!data || data.success === false) {
                throw new Error((data && (data.error || data.message)) || '请求失败');
            }
            return data;
        });
    }

    // Bootstrap 弹窗实例缓存（bootstrap.bundle 全局可用）
    var modalCache = {};
    function getModal(id) {
        if (!modalCache[id]) {
            modalCache[id] = bootstrap.Modal.getOrCreateInstance(document.getElementById(id));
        }
        return modalCache[id];
    }
    function showModal(id) { getModal(id).show(); }
    function hideModal(id) { getModal(id).hide(); }

    // 通用确认框：返回 Promise<boolean>
    var confirmResolve = null;
    function confirmDialog(title, body, okText) {
        return new Promise(function (resolve) {
            confirmResolve = resolve;
            $('#ppConfirmTitle').textContent = title || '确认操作';
            $('#ppConfirmBody').innerHTML = body || '确定执行该操作？';
            $('#ppConfirmOk').textContent = okText || '确认';
            showModal('ppConfirmModal');
        });
    }
    function settleConfirm(value) {
        var fn = confirmResolve;
        confirmResolve = null;
        if (fn) { fn(value); }
    }

    // ------------------------------------------------------------------
    // 初始化
    // ------------------------------------------------------------------
    document.addEventListener('DOMContentLoaded', function () {
        bindCommonEvents();
        bindUserEvents();
        bindRoleEvents();
        bindPreviewAuditEvents();
        applyPermissionVisibility();

        loadMeta().then(function () {
            return Promise.all([loadUsers(), loadUserPool()]);
        }).then(function () {
            switchTab(CFG.defaultTab || 'personnel');
        }).catch(function (e) {
            toast(e.message || '页面初始化失败', 'err');
        });
    });

    /** 按后端注入的按钮级权限显隐入口 */
    function applyPermissionVisibility() {
        show($('#ppBtnAddUser'), !!CFG.canAddUser);
        show($('#ppBtnImport'), !!CFG.canAddUser);
        show($('#ppBtnOrgOptions'), !!CFG.canEditUser);
        show($('#ppBtnNewRole'), !!CFG.canManagePermissions);
        show($('#ppBtnSavePerms'), !!CFG.canManagePermissions);
        show($('#ppBtnSaveScope'), !!CFG.canManagePermissions);
        show($('#ppBtnSaveMembers'), !!CFG.canManagePermissions);
        show($('#ppBtnEditRole'), !!CFG.canManagePermissions);
        show($('#ppBtnDeleteRole'), !!CFG.canManagePermissions);
        show($('#ppBtnBatchGroup'), !!CFG.canManagePermissions);
    }

    function bindCommonEvents() {
        // 主标签切换
        $$('.pp-tab').forEach(function (btn) {
            btn.addEventListener('click', function () { switchTab(btn.getAttribute('data-tab')); });
        });
        // 确认框
        $('#ppConfirmOk').addEventListener('click', function () {
            hideModal('ppConfirmModal');
            settleConfirm(true);
        });
        $('#ppConfirmModal').addEventListener('hidden.bs.modal', function () { settleConfirm(false); });
        // 全局刷新
        $('#ppBtnRefreshAll').addEventListener('click', function () {
            loadMeta().then(function () {
                return Promise.all([loadUsers(), loadUserPool()]);
            }).then(function () {
                if (state.loaded.roles) { return loadRoles(state.roleId); }
            }).then(function () {
                if (state.tab === 'audit') { return loadAudit(); }
                if (state.tab === 'preview' && $('#ppPreviewUser').value) { return refreshPreview(); }
            }).then(function () { toast('数据已刷新', 'ok'); })
              .catch(function (e) { toast(e.message, 'err'); });
        });
    }

    function switchTab(tab) {
        state.tab = tab || 'personnel';
        $$('.pp-tab').forEach(function (b) {
            b.classList.toggle('active', b.getAttribute('data-tab') === state.tab);
        });
        var panels = {
            personnel: '#ppPanelPersonnel', roles: '#ppPanelRoles',
            preview: '#ppPanelPreview', audit: '#ppPanelAudit'
        };
        Object.keys(panels).forEach(function (key) {
            show($(panels[key]), key === state.tab);
        });
        if (state.tab === 'roles' && !state.loaded.roles) {
            loadRoles();
        } else if (state.tab === 'audit' && !state.loaded.audit) {
            loadAudit();
        }
    }

    // ------------------------------------------------------------------
    // 元数据：部门 / 角色 / 权限目录
    // ------------------------------------------------------------------
    function loadMeta() {
        return api('/api/user-mgmt/meta').then(function (data) {
            state.meta.departments = data.departments || [];
            state.meta.positions = data.positions || [];
            state.meta.tenants = data.tenants || [];
            state.meta.groups = data.groups || [];
            state.meta.permission_tree = data.permission_tree || [];
            fillDeptOptions();
            fillTenantOptions();
            fillGroupOptions();
        });
    }

    function fillDeptOptions() {
        var filter = $('#ppFilterDept');
        var current = filter.value;
        filter.innerHTML = '<option value="">全部部门</option>' +
            state.meta.departments.map(function (d) {
                return '<option value="' + esc(d) + '">' + esc(d) + '</option>';
            }).join('');
        filter.value = current;

        $('#ppDeptOptions').innerHTML = state.meta.departments.map(function (d) {
            return '<option value="' + esc(d) + '"></option>';
        }).join('');

        // 岗位候选值：与部门同样的 datalist 提示方式
        $('#ppPositionOptions').innerHTML = state.meta.positions.map(function (p) {
            return '<option value="' + esc(p) + '"></option>';
        }).join('');
    }

    /** 业体多选下拉：业体主数据（复用历史 Customer 模型）+ 已绑定历史值 */
    function fillTenantOptions(selected) {
        var sel = $('#ppTenant');
        if (!sel) { return; }
        // 支持传入待回填的业体数组；未传时保留当前已选值
        var current = selected || getSelectedTenants();
        var used = {};
        // 已选值逐个记录，渲染后按标记回填（多选不能只设置 value）
        (current || []).forEach(function (t) { used[t] = true; });
        sel.innerHTML = state.meta.tenants.map(function (t) {
            return '<option value="' + esc(t) + '">' + esc(t) + '</option>';
        }).join('');
        // 已选值不在候选中时补一个兜底选项，避免编辑时绑定被清空
        (current || []).forEach(function (t) {
            if (state.meta.tenants.indexOf(t) === -1) {
                sel.insertAdjacentHTML('beforeend',
                    '<option value="' + esc(t) + '">' + esc(t) + '</option>');
            }
        });
        Array.prototype.forEach.call(sel.options, function (opt) {
            opt.selected = !!used[opt.value];
        });
    }

    /** 读取业体多选框的当前选中值 */
    function getSelectedTenants() {
        var sel = $('#ppTenant');
        if (!sel) { return []; }
        return Array.prototype.filter.call(sel.options, function (opt) {
            return opt.selected;
        }).map(function (opt) { return opt.value; });
    }

    function fillGroupOptions() {
        var filter = $('#ppFilterGroup');
        var current = filter.value;
        filter.innerHTML = '<option value="">全部角色</option>' +
            state.meta.groups.map(function (g) {
                return '<option value="' + g.id + '">' + esc(g.name) + '</option>';
            }).join('');
        filter.value = current;
    }

    /** 渲染角色复选框组（人员弹窗 / 批量分配） */
    function fillGroupChecks(selector, checkedIds) {
        var box = $(selector);
        if (!box) { return; }
        var checked = {};
        (checkedIds || []).forEach(function (id) { checked[String(id)] = true; });
        if (!state.meta.groups.length) {
            box.innerHTML = '<span class="text-muted">暂无可分配角色</span>';
            return;
        }
        box.innerHTML = state.meta.groups.map(function (g) {
            return '<label class="form-check mb-0">' +
                '<input class="form-check-input me-1" type="checkbox" value="' + g.id + '"' +
                (checked[String(g.id)] ? ' checked' : '') + '>' +
                '<span class="form-check-label">' + esc(g.name) + '</span></label>';
        }).join('');
    }

    function checkedValues(selector) {
        return $$(selector + ' input[type="checkbox"]:checked').map(function (cb) {
            return parseInt(cb.value, 10);
        });
    }

    // ------------------------------------------------------------------
    // 人员列表
    // ------------------------------------------------------------------
    function loadUsers() {
        var u = state.users;
        var params = ['page=' + u.page, 'size=' + u.size,
            'sort_by=' + encodeURIComponent(u.sortBy), 'sort_dir=' + u.sortDir];
        if (u.keyword) { params.push('keyword=' + encodeURIComponent(u.keyword)); }
        if (u.dept) { params.push('department=' + encodeURIComponent(u.dept)); }
        if (u.group) { params.push('group=' + encodeURIComponent(u.group)); }
        if (u.status) { params.push('status=' + encodeURIComponent(u.status)); }
        if (u.admin) { params.push('is_admin=' + encodeURIComponent(u.admin)); }

        return api('/api/user-mgmt/list?' + params.join('&')).then(function (data) {
            state.users.list = data.data || [];
            state.users.total = data.total || 0;
            state.users.page = data.page || 1;
            state.users.pages = data.pages || 0;
            renderUsers();
        });
    }

    function renderUsers() {
        var body = $('#ppUserTableBody');
        var list = state.users.list;
        if (!list.length) {
            body.innerHTML = '<tr><td colspan="11" class="pp-empty">' +
                '<i class="fa fa-inbox"></i>暂无人员数据</td></tr>';
        } else {
            body.innerHTML = list.map(function (u) { return userRow(u); }).join('');
        }
        $('#ppUserCount').textContent = '共 ' + state.users.total + ' 人';
        renderPager();
        updateSortIcons();
        updateBatchBar();
    }

    function userRow(u) {
        var canTouch = CFG.isAdmin || !u.is_admin;       // 非管理员不能操作管理员账号
        var actions = [];
        if (CFG.canEditUser && canTouch) {
            actions.push('<button type="button" class="btn btn-outline-primary pp-btn-xs" data-act="edit" data-id="' + u.id + '"><i class="fa fa-pencil"></i> 编辑</button>');
        }
        if (CFG.canResetPassword && canTouch) {
            actions.push('<button type="button" class="btn btn-outline-secondary pp-btn-xs" data-act="pwd" data-id="' + u.id + '"><i class="fa fa-key"></i> 密码</button>');
        }
        if (CFG.canDeleteUser && !u.is_admin && !u.is_self) {
            actions.push('<button type="button" class="btn btn-outline-' + (u.is_active ? 'warning' : 'success') + ' pp-btn-xs" data-act="toggle" data-id="' + u.id + '">' +
                (u.is_active ? '停用' : '启用') + '</button>');
            actions.push('<button type="button" class="btn btn-outline-danger pp-btn-xs" data-act="del" data-id="' + u.id + '">删除</button>');
        }
        var roleBadges = (u.group_names || []).length
            ? u.group_names.map(function (n) { return '<span class="pp-badge pp-badge-role">' + esc(n) + '</span>'; }).join('')
            : '<span class="text-muted">—</span>';
        var deptText = esc(u.department || '—');
        if (u.position) { deptText += ' / ' + esc(u.position); }
        // 业体列：多业体用顿号连接，未绑定显示占位符
        var tenantList = u.tenants && u.tenants.length ? u.tenants : (u.tenant ? [u.tenant] : []);
        var tenantText = tenantList.length
            ? tenantList.map(function (t) { return esc(t); }).join('、')
            : '<span class="text-muted">—</span>';

        return '<tr>' +
            '<td><input type="checkbox" class="form-check-input pp-user-check" data-id="' + u.id + '"' +
                (u.is_admin ? ' disabled title="管理员账号不参与批量分配"' : '') +
                (state.selected[String(u.id)] ? ' checked' : '') + '></td>' +
            '<td><div class="pp-user-cell"><span class="pp-avatar' + (u.is_admin ? ' is-admin' : '') + '">' +
                esc((u.username || '?').slice(0, 1).toUpperCase()) + '</span><span>' + esc(u.username) +
                (u.is_admin ? ' <span class="pp-badge pp-badge-admin">管理员</span>' : '') + '</span></div></td>' +
            '<td>' + esc(u.full_name || '—') + '</td>' +
            '<td>' + deptText + '</td>' +
            '<td>' + tenantText + '</td>' +
            '<td>' + roleBadges + '</td>' +
            '<td class="text-center">' + (u.is_admin ? '<span class="text-muted">全部</span>' : u.permission_count) + '</td>' +
            '<td>' + (u.is_active ? '<span class="pp-badge pp-badge-ok">启用</span>' : '<span class="pp-badge pp-badge-off">停用</span>') + '</td>' +
            '<td>' + esc(u.expire_at || '长期') + '</td>' +
            '<td>' + esc(u.create_time || '') + '</td>' +
            '<td>' + (actions.length ? actions.join(' ') : '<span class="text-muted">—</span>') + '</td>' +
            '</tr>';
    }

    function updateSortIcons() {
        $$('th.pp-sortable').forEach(function (th) {
            var icon = th.querySelector('i');
            if (!icon) { return; }
            var active = th.getAttribute('data-sort') === state.users.sortBy;
            icon.className = 'fa ' + (active
                ? (state.users.sortDir === 'desc' ? 'fa-sort-desc' : 'fa-sort-asc')
                : 'fa-sort');
        });
    }

    function renderPager() {
        var pager = $('#ppPager');
        var page = state.users.page;
        var pages = state.users.pages;
        if (pages <= 1) { pager.innerHTML = ''; return; }

        var html = ['<button type="button" class="btn btn-outline-secondary btn-sm" data-page="prev"' +
            (page <= 1 ? ' disabled' : '') + '>上一页</button>'];
        var start = Math.max(1, page - 2);
        var end = Math.min(pages, page + 2);
        for (var i = start; i <= end; i++) {
            html.push('<button type="button" class="btn btn-sm ' +
                (i === page ? 'btn-primary' : 'btn-outline-secondary') + '" data-page="' + i + '">' + i + '</button>');
        }
        html.push('<button type="button" class="btn btn-outline-secondary btn-sm" data-page="next"' +
            (page >= pages ? ' disabled' : '') + '>下一页</button>');
        pager.innerHTML = html.join('');
    }

    function updateBatchBar() {
        var count = Object.keys(state.selected).length;
        $('#ppBatchCount').textContent = count;
        var bar = $('#ppBatchBar');
        if (bar) { bar.classList.toggle('show', count > 0); }
        var all = $$('.pp-user-check:not(:disabled)');
        var checked = all.filter(function (cb) { return cb.checked; });
        var selectAll = $('#ppSelectAll');
        if (selectAll) {
            selectAll.checked = all.length > 0 && checked.length === all.length;
            selectAll.indeterminate = checked.length > 0 && checked.length < all.length;
        }
    }

    function bindUserEvents() {
        // 查询 / 重置筛选
        $('#ppBtnSearchUsers').addEventListener('click', function () {
            state.users.keyword = $('#ppUserKeyword').value.trim();
            state.users.dept = $('#ppFilterDept').value;
            state.users.group = $('#ppFilterGroup').value;
            state.users.status = $('#ppFilterStatus').value;
            state.users.admin = $('#ppFilterAdmin').value;
            state.users.page = 1;
            loadUsers().catch(function (e) { toast(e.message, 'err'); });
        });
        $('#ppUserKeyword').addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { $('#ppBtnSearchUsers').click(); }
        });
        $('#ppBtnResetUsers').addEventListener('click', function () {
            $('#ppUserKeyword').value = '';
            $('#ppFilterDept').value = '';
            $('#ppFilterGroup').value = '';
            $('#ppFilterStatus').value = '';
            $('#ppFilterAdmin').value = '';
            state.users.keyword = state.users.dept = state.users.group = '';
            state.users.status = state.users.admin = '';
            state.users.page = 1;
            loadUsers().catch(function (e) { toast(e.message, 'err'); });
        });

        // 排序
        $$('th.pp-sortable').forEach(function (th) {
            th.addEventListener('click', function () {
                var field = th.getAttribute('data-sort');
                if (state.users.sortBy === field) {
                    state.users.sortDir = state.users.sortDir === 'asc' ? 'desc' : 'asc';
                } else {
                    state.users.sortBy = field;
                    state.users.sortDir = 'asc';
                }
                loadUsers().catch(function (e) { toast(e.message, 'err'); });
            });
        });

        // 分页
        $('#ppPager').addEventListener('click', function (e) {
            var btn = e.target.closest('button[data-page]');
            if (!btn || btn.disabled) { return; }
            var val = btn.getAttribute('data-page');
            var page = state.users.page;
            if (val === 'prev') { page -= 1; }
            else if (val === 'next') { page += 1; }
            else { page = parseInt(val, 10); }
            page = Math.min(Math.max(page, 1), state.users.pages || 1);
            if (page === state.users.page) { return; }
            state.users.page = page;
            loadUsers().catch(function (err) { toast(err.message, 'err'); });
        });

        // 勾选
        $('#ppSelectAll').addEventListener('change', function () {
            var checked = this.checked;
            $$('.pp-user-check:not(:disabled)').forEach(function (cb) {
                cb.checked = checked;
                var id = cb.getAttribute('data-id');
                if (checked) { state.selected[id] = true; } else { delete state.selected[id]; }
            });
            updateBatchBar();
        });
        $('#ppUserTableBody').addEventListener('change', function (e) {
            var cb = e.target.closest('.pp-user-check');
            if (!cb) { return; }
            var id = cb.getAttribute('data-id');
            if (cb.checked) { state.selected[id] = true; } else { delete state.selected[id]; }
            updateBatchBar();
        });
        $('#ppBtnClearSelect').addEventListener('click', function () {
            state.selected = {};
            $$('.pp-user-check').forEach(function (cb) { cb.checked = false; });
            updateBatchBar();
        });

        // 行内操作
        $('#ppUserTableBody').addEventListener('click', function (e) {
            var btn = e.target.closest('button[data-act]');
            if (!btn) { return; }
            var id = parseInt(btn.getAttribute('data-id'), 10);
            var act = btn.getAttribute('data-act');
            if (act === 'edit') { openUserModal(id); }
            else if (act === 'pwd') { openPasswordModal(id); }
            else if (act === 'toggle') { toggleUser(id); }
            else if (act === 'del') { deleteUser(id); }
        });

        // 新增 / 保存
        $('#ppBtnAddUser').addEventListener('click', function () { openUserModal(0); });
        $('#ppBtnSaveUser').addEventListener('click', saveUser);

        // 重置密码
        $('#ppBtnSavePassword').addEventListener('click', savePassword);

        // 批量分配
        $('#ppBtnBatchGroup').addEventListener('click', function () {
            $('#ppBatchGroupCount').textContent = Object.keys(state.selected).length;
            $('#ppBatchMode').value = 'add';
            fillGroupChecks('#ppBatchGroups', []);
            showModal('ppBatchGroupModal');
        });
        $('#ppBtnSaveBatchGroups').addEventListener('click', saveBatchGroups);

        // 导入
        $('#ppBtnImport').addEventListener('click', function () {
            $('#ppImportFile').value = '';
            $('#ppImportResult').innerHTML = '';
            showModal('ppImportModal');
        });
        $('#ppBtnDoImport').addEventListener('click', doImport);

        // 组织设置（部门 / 岗位候选值）
        $('#ppBtnOrgOptions').addEventListener('click', openOrgModal);
        $('#ppBtnAddOrgDept').addEventListener('click', function () { addOrgItem('departments'); });
        $('#ppBtnAddOrgPosition').addEventListener('click', function () { addOrgItem('positions'); });
        $('#ppOrgDeptInput').addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { e.preventDefault(); addOrgItem('departments'); }
        });
        $('#ppOrgPositionInput').addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { e.preventDefault(); addOrgItem('positions'); }
        });
        // 标签删除用事件委托，避免每次重渲染重复绑定
        $('#ppOrgModal').addEventListener('click', function (e) {
            var btn = e.target.closest('button[data-kind]');
            if (!btn) { return; }
            var kind = btn.getAttribute('data-kind');
            var index = parseInt(btn.getAttribute('data-index'), 10);
            if (!orgDraft[kind] || isNaN(index)) { return; }
            orgDraft[kind].splice(index, 1);
            renderOrgTags(kind);
        });
        $('#ppBtnSaveOrg').addEventListener('click', saveOrgOptions);
    }

    // ------------------------------------------------------------------
    // 组织设置：部门 / 岗位候选值维护
    // ------------------------------------------------------------------
    // 弹窗内的临时草稿：增删只改内存，点保存才提交后端
    var orgDraft = { departments: [], positions: [] };

    /** 打开弹窗：先拉取纯预设清单，避免历史数据混进编辑区 */
    function openOrgModal() {
        api('/api/user-mgmt/org-options').then(function (data) {
            orgDraft.departments = (data.departments || []).slice();
            orgDraft.positions = (data.positions || []).slice();
            renderOrgTags('departments');
            renderOrgTags('positions');
            showModal('ppOrgModal');
        }).catch(function (e) { toast(e.message, 'err'); });
    }

    /** 渲染某一列标签：kind 为 departments / positions */
    function renderOrgTags(kind) {
        var box = $(kind === 'departments' ? '#ppOrgDeptList' : '#ppOrgPositionList');
        var items = orgDraft[kind] || [];
        if (!items.length) {
            box.innerHTML = '<span class="pp-org-empty">暂未设置，可直接添加</span>';
            return;
        }
        box.innerHTML = items.map(function (item, index) {
            return '<span class="pp-org-tag">' + esc(item) +
                '<button type="button" data-kind="' + kind + '" data-index="' + index +
                '" title="移除">&times;</button></span>';
        }).join('');
    }

    /** 添加一项：去空、去重、限制数量，成功后清空输入框 */
    function addOrgItem(kind) {
        var input = $(kind === 'departments' ? '#ppOrgDeptInput' : '#ppOrgPositionInput');
        var text = (input.value || '').trim();
        if (!text) { return; }
        var items = orgDraft[kind];
        if (items.indexOf(text) >= 0) {
            toast('「' + text + '」已存在', 'info');
            input.value = '';
            return;
        }
        if (items.length >= 100) { toast('最多维护 100 项', 'info'); return; }
        items.push(text);
        input.value = '';
        renderOrgTags(kind);
        input.focus();
    }

    /** 保存两份清单，成功后刷新元数据，让筛选下拉与 datalist 立即生效 */
    function saveOrgOptions() {
        var btn = $('#ppBtnSaveOrg');
        btn.disabled = true;
        api('/api/user-mgmt/org-options', {
            method: 'POST',
            json: { departments: orgDraft.departments, positions: orgDraft.positions }
        }).then(function () {
            hideModal('ppOrgModal');
            toast('组织选项已保存', 'ok');
            return loadMeta();
        }).catch(function (e) {
            toast(e.message, 'err');
        }).then(function () {
            btn.disabled = false;
        });
    }

    // ------------------------------------------------------------------
    // 人员弹窗：新增 / 编辑
    // ------------------------------------------------------------------
    /** 在列表与全量池中查找人员，避免额外请求 */
    function findUser(id) {
        var pool = (state.users.list || []).concat(state.userPool || []);
        for (var i = 0; i < pool.length; i++) {
            if (Number(pool[i].id) === Number(id)) { return pool[i]; }
        }
        return null;
    }

    function resetUserForm() {
        $('#ppUserForm').reset();
        $('#ppUserId').value = '';
        $('#ppUsername').disabled = false;
        $('#ppUsernameHint').textContent = '3-32 位字母、数字、下划线、点或连字符';
        $('#ppPasswordWrap').style.display = '';
        $('#ppAdminWrap').style.display = CFG.isAdmin ? '' : 'none';
        $('#ppIsAdmin').disabled = false;
        $('#ppUserGroups').innerHTML = '';
    }

    function openUserModal(id) {
        resetUserForm();
        var groupsReady = Promise.resolve([]);
        if (id) {
            var u = findUser(id);
            $('#ppUserModalTitle').textContent = '编辑人员';
            $('#ppUserId').value = id;
            $('#ppUsername').value = u ? u.username : '';
            $('#ppUsername').disabled = true;
            $('#ppUsernameHint').textContent = '用户名创建后不可修改';
            $('#ppPasswordWrap').style.display = 'none';
            $('#ppFullName').value = u ? u.full_name : '';
            $('#ppDepartment').value = u ? u.department : '';
            $('#ppPosition').value = u ? u.position : '';
            // 业体：非管理员账号需绑定业体才能访问 MES 数据，支持绑定多个业体
            if ($('#ppTenant')) {
                var uts = (u && (u.tenants && u.tenants.length ? u.tenants : [u.tenant])) || [];
                fillTenantOptions(uts.filter(Boolean));
            }
            $('#ppExpireAt').value = u ? u.expire_at : '';
            $('#ppIsOperator').checked = !!(u && u.is_operator);
            $('#ppIsAdmin').checked = !!(u && u.is_admin);
            // 管理员账号的“管理员”开关仅管理员可调；编辑自己时禁止取消自己的管理员身份
            if (u && u.is_admin && (!CFG.isAdmin || u.is_self)) {
                $('#ppIsAdmin').disabled = true;
            }
            groupsReady = api('/rbac/api/users/' + id + '/groups')
                .then(function (data) { return data.group_ids || []; });
        } else {
            $('#ppUserModalTitle').textContent = '新增人员';
        }
        groupsReady.then(function (ids) {
            fillGroupChecks('#ppUserGroups', ids);
            showModal('ppUserModal');
        }).catch(function (err) { toast(err.message, 'err'); });
    }

    function saveUser() {
        var id = parseInt($('#ppUserId').value || '0', 10);
        var groupIds = checkedValues('#ppUserGroups');
        var payload = {
            full_name: $('#ppFullName').value.trim(),
            department: $('#ppDepartment').value.trim(),
            position: $('#ppPosition').value.trim(),
            // 所属业体：MES 数据隔离依据，支持多选；空数组表示未绑定
            tenants: $('#ppTenant') ? getSelectedTenants() : [],
            expire_at: $('#ppExpireAt').value,
            is_operator: $('#ppIsOperator').checked,
            is_admin: $('#ppIsAdmin').checked
        };
        var btn = $('#ppBtnSaveUser');
        btn.disabled = true;
        var task;
        if (id) {
            // 编辑：先更新基础信息，再同步权限组
            task = api('/api/user-mgmt/' + id, { method: 'PUT', json: payload })
                .then(function () {
                    return api('/rbac/api/users/' + id + '/groups', {
                        method: 'POST', json: { group_ids: groupIds }
                    });
                });
        } else {
            payload.username = $('#ppUsername').value.trim();
            payload.password = $('#ppPassword').value;
            payload.group_ids = groupIds;
            task = api('/api/user-mgmt/create', { method: 'POST', json: payload });
        }
        task.then(function () {
            toast(id ? '人员信息已更新' : '人员已创建', 'ok');
            hideModal('ppUserModal');
            return Promise.all([loadUsers(), loadUserPool()]);
        }).catch(function (err) {
            toast(err.message, 'err');
        }).then(function () { btn.disabled = false; });
    }

    // ------------------------------------------------------------------
    // 重置密码
    // ------------------------------------------------------------------
    function openPasswordModal(id) {
        var u = findUser(id);
        if (!u) { toast('未找到该人员，请刷新后重试', 'err'); return; }
        $('#ppPasswordUserId').value = id;
        $('#ppPasswordUserName').textContent = u.full_name || u.username;
        $('#ppNewPassword').value = '';
        showModal('ppPasswordModal');
    }

    function savePassword() {
        var id = parseInt($('#ppPasswordUserId').value || '0', 10);
        var pwd = $('#ppNewPassword').value;
        if (pwd.length < 6) { toast('密码至少 6 位', 'err'); return; }
        var btn = $('#ppBtnSavePassword');
        btn.disabled = true;
        api('/api/user-mgmt/' + id + '/reset-password', { method: 'POST', json: { password: pwd } })
            .then(function () {
                toast('密码已重置', 'ok');
                hideModal('ppPasswordModal');
            })
            .catch(function (err) { toast(err.message, 'err'); })
            .then(function () { btn.disabled = false; });
    }

    // ------------------------------------------------------------------
    // 启用 / 停用 / 删除
    // ------------------------------------------------------------------
    function toggleUser(id) {
        var u = findUser(id);
        if (!u) { toast('未找到该人员，请刷新后重试', 'err'); return; }
        var action = u.is_active ? '停用' : '启用';
        confirmDialog(action + '账号',
            '确定要' + action + '「' + u.username + '」吗？', action).then(function (ok) {
            if (!ok) { return; }
            api('/api/user-mgmt/' + id + '/toggle', { method: 'POST' })
                .then(function () {
                    toast(action + '成功', 'ok');
                    return loadUsers();
                })
                .catch(function (err) { toast(err.message, 'err'); });
        });
    }

    function deleteUser(id) {
        var u = findUser(id);
        if (!u) { toast('未找到该人员，请刷新后重试', 'err'); return; }
        confirmDialog('删除人员',
            '删除后该账号将无法登录且不可恢复，确定删除「' + u.username + '」吗？', '删除')
            .then(function (ok) {
                if (!ok) { return; }
                api('/api/user-mgmt/' + id, { method: 'DELETE' })
                    .then(function () {
                        delete state.selected[String(id)];
                        toast('已删除', 'ok');
                        return loadUsers();
                    })
                    .catch(function (err) { toast(err.message, 'err'); });
            });
    }

    // ------------------------------------------------------------------
    // 批量分配角色
    // ------------------------------------------------------------------
    function saveBatchGroups() {
        var ids = Object.keys(state.selected).map(Number);
        if (!ids.length) { toast('请先勾选人员', 'err'); return; }
        var btn = $('#ppBtnSaveBatchGroups');
        btn.disabled = true;
        api('/api/user-mgmt/batch-groups', {
            method: 'POST',
            json: {
                user_ids: ids,
                group_ids: checkedValues('#ppBatchGroups'),
                mode: $('#ppBatchMode').value
            }
        }).then(function (data) {
            var msg = '已处理 ' + (data.changed || 0) + ' 人';
            if (data.errors && data.errors.length) { msg += '，' + data.errors.length + ' 人跳过'; }
            toast(msg, 'ok');
            hideModal('ppBatchGroupModal');
            state.selected = {};
            return loadUsers();
        }).catch(function (err) {
            toast(err.message, 'err');
        }).then(function () { btn.disabled = false; });
    }

    // ------------------------------------------------------------------
    // Excel 导入
    // ------------------------------------------------------------------
    function doImport() {
        var file = $('#ppImportFile').files[0];
        if (!file) { toast('请选择 Excel 文件', 'err'); return; }
        var form = new FormData();
        form.append('file', file);
        var btn = $('#ppBtnDoImport');
        btn.disabled = true;
        $('#ppImportResult').innerHTML = '<div class="pp-hint">正在导入，请稍候…</div>';
        api('/api/user-mgmt/import', { method: 'POST', form: form })
            .then(function (data) {
                var html = '<div class="pp-summary-grid">' +
                    '<div class="pp-summary-card"><div class="pp-sum-label">总行数</div><div class="pp-sum-value">' + (data.total || 0) + '</div></div>' +
                    '<div class="pp-summary-card"><div class="pp-sum-label">成功</div><div class="pp-sum-value">' + (data.success_count || 0) + '</div></div>' +
                    '<div class="pp-summary-card"><div class="pp-sum-label">失败</div><div class="pp-sum-value">' + (data.failed_count || 0) + '</div></div>' +
                    '</div>';
                var failed = (data.results || []).filter(function (r) { return !r.ok; });
                if (failed.length) {
                    html += '<div class="table-responsive mt-2"><table class="table pp-table mb-0">' +
                        '<thead><tr><th style="width:70px">行号</th><th style="width:160px">用户名</th><th>失败原因</th></tr></thead><tbody>';
                    failed.forEach(function (r) {
                        html += '<tr><td>' + r.row + '</td><td>' + esc(r.username || '') +
                            '</td><td>' + esc(r.error || '') + '</td></tr>';
                    });
                    html += '</tbody></table></div>';
                }
                $('#ppImportResult').innerHTML = html;
                if (data.success_count) {
                    loadUsers().catch(function () {});
                    loadUserPool().catch(function () {});
                }
            })
            .catch(function (err) {
                $('#ppImportResult').innerHTML = '<div class="text-danger">' + esc(err.message) + '</div>';
            })
            .then(function () { btn.disabled = false; });
    }

    // ------------------------------------------------------------------
    // 角色：列表与选中
    // ------------------------------------------------------------------
    function loadRoles(selectId) {
        return api('/rbac/api/groups').then(function (data) {
            state.roles = data.groups || [];
            state.loaded.roles = true;
            var target = selectId || state.roleId;
            var exists = state.roles.some(function (r) { return r.id === target; });
            if (!exists) { target = state.roles.length ? state.roles[0].id : 0; }
            renderRoleList();
            if (target) { return selectRole(target); }
            // 一个角色都没有：显示空状态
            state.roleId = 0;
            show($('#ppRoleDetail'), false);
            show($('#ppRoleEmpty'), true);
        });
    }

    function findRole(id) {
        for (var i = 0; i < state.roles.length; i++) {
            if (state.roles[i].id === id) { return state.roles[i]; }
        }
        return null;
    }

    function renderRoleList() {
        var box = $('#ppRoleList');
        if (!state.roles.length) {
            box.innerHTML = '<div class="pp-empty"><i class="fa fa-users"></i>暂无角色，点击「新建角色」创建</div>';
            return;
        }
        box.innerHTML = state.roles.map(function (r) {
            var scope = SCOPE_LABELS[r.data_scope] || SCOPE_LABELS.all;
            return '<button type="button" class="pp-role-item' + (r.id === state.roleId ? ' active' : '') + '" data-id="' + r.id + '">' +
                '<span class="pp-role-name"><span>' + esc(r.name) + '</span>' +
                '<span class="pp-badge pp-badge-scope">' + esc(scope) + '</span></span>' +
                '<span class="pp-role-meta"><span>' + (r.member_count || 0) + ' 人</span>' +
                '<span class="pp-role-code">' + esc(r.code || '') + '</span></span>' +
                '</button>';
        }).join('');
    }

    /** 选中角色：并行拉取权限与成员，再渲染三个子面板 */
    function selectRole(id) {
        state.roleId = id;
        renderRoleList();
        show($('#ppRoleDetail'), true);
        show($('#ppRoleEmpty'), false);
        var role = findRole(id);
        if (role) {
            $('#ppRoleName').textContent = role.name;
            $('#ppRoleMeta').textContent = (role.code || '-') + ' · ' +
                (role.member_count || 0) + ' 人 · ' + (SCOPE_LABELS[role.data_scope] || SCOPE_LABELS.all);
        }
        $('#ppPermTree').innerHTML = '<div class="pp-empty">加载中…</div>';
        return Promise.all([
            api('/rbac/api/groups/' + id + '/permissions'),
            api('/rbac/api/groups/' + id + '/members')
        ]).then(function (res) {
            var perm = res[0].data || {};
            state.roleOwn = perm.own || {};
            state.roleEffective = perm.effective || {};
            state.roleScope = perm.data_scope || 'all';
            // 勾选状态以内存对象为准：搜索重渲染不会丢失
            state.permChecked = {};
            Object.keys(state.roleOwn).forEach(function (code) {
                if (state.roleOwn[code] === 'allow') { state.permChecked[code] = true; }
            });
            state.roleMembers = {};
            (res[1].user_ids || []).forEach(function (uid) { state.roleMembers[String(uid)] = true; });
            state.permKeyword = '';
            $('#ppPermSearch').value = '';
            renderPermissionTree();
            renderScope();
            renderMembers();
        }).catch(function (e) {
            $('#ppPermTree').innerHTML = '<div class="pp-empty">' + esc(e.message) + '</div>';
        });
    }

    // ------------------------------------------------------------------
    // 权限树
    // ------------------------------------------------------------------
    function renderPermissionTree() {
        var box = $('#ppPermTree');
        var kw = (state.permKeyword || '').trim().toLowerCase();
        var html = '';
        var moduleCount = 0;

        state.meta.permission_tree.forEach(function (mod) {
            // 关键字过滤：名称或权限码命中即保留
            var perms = (mod.permissions || []).filter(function (p) {
                if (!kw) { return true; }
                return (p.name || '').toLowerCase().indexOf(kw) >= 0 ||
                    (p.code || '').toLowerCase().indexOf(kw) >= 0;
            });
            if (!perms.length) { return; }
            moduleCount++;

            var checkedCount = perms.filter(function (p) { return !!state.permChecked[p.code]; }).length;
            var isOpen = kw ? true : !!state.openModules[mod.module_key]; // 搜索时强制展开
            html += '<div class="pp-perm-module' + (isOpen ? ' open' : '') + '" data-module="' + esc(mod.module_key) + '">' +
                '<div class="pp-perm-module-head">' +
                '<input type="checkbox" class="form-check-input pp-mod-check" data-module="' + esc(mod.module_key) + '">' +
                '<span class="pp-mod-name">' + esc(mod.module_name) + '</span>' +
                '<span class="pp-mod-count">' + checkedCount + '/' + perms.length + '</span>' +
                '<i class="fa fa-angle-down"></i>' +
                '</div><div class="pp-perm-items">' +
                perms.map(function (p) {
                    return '<label class="pp-perm-item">' +
                        '<input type="checkbox" class="form-check-input pp-perm-check" data-code="' + esc(p.code) + '"' +
                        (state.permChecked[p.code] ? ' checked' : '') + '>' +
                        '<span>' + esc(p.name) + '<span class="pp-perm-code">' + esc(p.code) + '</span></span>' +
                        '</label>';
                }).join('') +
                '</div></div>';
        });

        if (!moduleCount) {
            html = '<div class="pp-empty">' + (kw ? '没有匹配的权限项' : '暂无权限数据') + '</div>';
        }
        box.innerHTML = html;
        // 三态必须在节点插入文档后设置，否则 indeterminate 不生效
        $$('.pp-perm-module', box).forEach(syncModuleCheck);
        updatePermStat();
    }

    /** 同步单个模块的复选框三态与计数 */
    function syncModuleCheck(modEl) {
        var boxes = $$('.pp-perm-check', modEl);
        var checked = boxes.filter(function (b) { return b.checked; }).length;
        var cb = $('.pp-mod-check', modEl);
        if (cb) {
            cb.checked = boxes.length > 0 && checked === boxes.length;
            cb.indeterminate = checked > 0 && checked < boxes.length;
        }
        var countEl = $('.pp-mod-count', modEl);
        if (countEl) { countEl.textContent = checked + '/' + boxes.length; }
    }

    function updatePermStat() {
        var el = $('#ppPermStat');
        if (el) { el.textContent = '已选 ' + Object.keys(state.permChecked).length + ' 项'; }
    }

    /** 展开 / 收起全部模块 */
    function setAllModulesOpen(open) {
        state.meta.permission_tree.forEach(function (m) {
            state.openModules[m.module_key] = !!open;
        });
        renderPermissionTree();
    }

    /** 保存角色权限：allow 取内存集合，未勾选的原 deny 原样回传 */
    function saveRolePermissions() {
        if (!state.roleId) { return; }
        var allows = Object.keys(state.permChecked);
        var denies = Object.keys(state.roleOwn).filter(function (code) {
            return state.roleOwn[code] === 'deny' && !state.permChecked[code];
        });
        var btn = $('#ppBtnSavePerms');
        btn.disabled = true;
        api('/rbac/api/groups/' + state.roleId + '/permissions', {
            method: 'POST', json: { allows: allows, denies: denies }
        }).then(function (data) {
            toast(data.message || '权限已保存', 'ok');
            return loadRoles(state.roleId);
        }).catch(function (e) {
            toast(e.message, 'err');
        }).then(function () { btn.disabled = false; });
    }

    // ------------------------------------------------------------------
    // 角色详情子标签（功能权限 / 数据范围 / 已绑定人员）
    // ------------------------------------------------------------------
    function switchSubTab(sub) {
        $$('#ppRoleDetail .pp-subtab').forEach(function (b) {
            b.classList.toggle('active', b.getAttribute('data-sub') === sub);
        });
        $$('#ppRoleDetail .pp-subpanel').forEach(function (p) {
            p.classList.toggle('active', p.getAttribute('data-sub') === sub);
        });
        if (sub === 'scope') { renderScope(); }
        if (sub === 'members') { renderMembers(); }
    }

    // ------------------------------------------------------------------
    // 数据范围
    // ------------------------------------------------------------------
    function renderScope() {
        var grid = $('#ppScopeGrid');
        if (!grid) { return; }
        $$('input[name="ppScope"]', grid).forEach(function (radio) {
            var on = radio.value === state.roleScope;
            radio.checked = on;
            var card = radio.closest('.pp-scope-card');
            if (card) { card.classList.toggle('active', on); }
        });
    }

    function saveRoleScope() {
        if (!state.roleId) { return; }
        var btn = $('#ppBtnSaveScope');
        btn.disabled = true;
        api('/rbac/api/groups/' + state.roleId, {
            method: 'PUT', json: { data_scope: state.roleScope }
        }).then(function (data) {
            toast(data.message || '数据范围已保存', 'ok');
            return loadRoles(state.roleId);
        }).catch(function (e) {
            toast(e.message, 'err');
        }).then(function () { btn.disabled = false; });
    }

    // ------------------------------------------------------------------
    // 角色成员
    // ------------------------------------------------------------------
    function renderMembers() {
        var box = $('#ppMemberList');
        if (!box) { return; }
        var kw = (state.memberKeyword || '').trim().toLowerCase();
        var list = state.userPool.filter(function (u) {
            if (!kw) { return true; }
            return (u.full_name || '').toLowerCase().indexOf(kw) >= 0 ||
                (u.username || '').toLowerCase().indexOf(kw) >= 0 ||
                (u.department || '').toLowerCase().indexOf(kw) >= 0;
        });
        var bound = Object.keys(state.roleMembers).length;
        $('#ppMemberStat').textContent = '已绑定 ' + bound + ' 人';
        if (!list.length) {
            box.innerHTML = '<div class="pp-empty">没有匹配的人员</div>';
            return;
        }
        box.innerHTML = list.map(function (u) {
            var checked = !!state.roleMembers[String(u.id)];
            return '<label class="pp-member-item">' +
                '<input type="checkbox" class="form-check-input pp-member-check" value="' + u.id + '"' +
                (checked ? ' checked' : '') + '>' +
                '<span class="pp-member-name">' + esc(u.full_name || u.username) + '</span>' +
                '<span class="pp-member-dept">' + esc(u.department || '未设部门') +
                (u.is_admin ? ' · 管理员' : '') + '</span></label>';
        }).join('');
    }

    /** 保存绑定关系：后端以全量覆盖方式写入，并清理被移出成员的用户级覆盖 */
    function saveRoleMembers() {
        if (!state.roleId) { return; }
        var ids = Object.keys(state.roleMembers).map(Number);
        var btn = $('#ppBtnSaveMembers');
        btn.disabled = true;
        api('/rbac/api/groups/' + state.roleId + '/members', {
            method: 'POST', json: { user_ids: ids }
        }).then(function (data) {
            toast(data.message || '成员已保存', 'ok');
            return loadRoles(state.roleId);
        }).catch(function (e) {
            toast(e.message, 'err');
        }).then(function () { btn.disabled = false; });
    }

    // ------------------------------------------------------------------
    // 角色新增 / 编辑 / 删除
    // ------------------------------------------------------------------
    function openGroupModal(groupId) {
        var role = groupId ? findRole(groupId) : null;
        $('#ppGroupModalTitle').textContent = role ? '编辑角色' : '新建角色';
        $('#ppGroupId').value = role ? role.id : '';
        $('#ppGroupName').value = role ? role.name : '';
        $('#ppGroupCode').value = role ? role.code : '';
        $('#ppGroupCode').disabled = !!role; // 编码为唯一标识，创建后不可修改
        $('#ppGroupSort').value = role ? (role.sort_order || 0) : 0;
        $('#ppGroupScope').value = role ? (role.data_scope || 'all') : 'all';
        $('#ppGroupDesc').value = role ? (role.description || '') : '';
        showModal('ppGroupModal');
    }

    function saveGroup() {
        var id = $('#ppGroupId').value;
        var payload = {
            name: $('#ppGroupName').value.trim(),
            description: $('#ppGroupDesc').value.trim(),
            sort_order: parseInt($('#ppGroupSort').value, 10) || 0,
            data_scope: $('#ppGroupScope').value
        };
        if (!payload.name) { toast('请填写角色名称', 'err'); return; }
        if (!id) {
            payload.code = $('#ppGroupCode').value.trim();
            if (!payload.code) { toast('请填写角色编码', 'err'); return; }
        }
        var btn = $('#ppBtnSaveGroup');
        btn.disabled = true;
        var req = id
            ? api('/rbac/api/groups/' + id, { method: 'PUT', json: payload })
            : api('/rbac/api/groups', { method: 'POST', json: payload });
        req.then(function (data) {
            hideModal('ppGroupModal');
            toast(data.message || '保存成功', 'ok');
            var newId = data.group ? data.group.id : Number(id);
            // 角色变更后同步刷新筛选下拉与左侧列表
            return loadMeta().then(function () { return loadRoles(newId); });
        }).catch(function (e) {
            toast(e.message, 'err');
        }).then(function () { btn.disabled = false; });
    }

    function deleteRole() {
        if (!state.roleId) { return; }
        var role = findRole(state.roleId);
        confirmDialog('删除角色',
            '确定删除角色「' + esc(role ? role.name : '') + '」？删除后该角色下的成员将失去对应权限。',
            '删除').then(function (ok) {
                if (!ok) { return; }
                return api('/rbac/api/groups/' + state.roleId, { method: 'DELETE' }).then(function (data) {
                    toast(data.message || '角色已删除', 'ok');
                    state.roleId = 0;
                    return loadMeta().then(function () { return loadRoles(); });
                });
            }).catch(function (e) { toast(e.message, 'err'); });
    }

    // ------------------------------------------------------------------
    // 人员池：预览下拉与角色成员共用（分页拉全量）
    // ------------------------------------------------------------------
    function loadUserPool() {
        var all = [];
        function fetchPage(page) {
            return api('/api/user-mgmt/list?page=' + page + '&size=200&sort_by=username&sort_dir=asc')
                .then(function (data) {
                    all = all.concat(data.data || []);
                    if (page < (data.pages || 0)) { return fetchPage(page + 1); }
                    state.userPool = all;
                    fillPreviewOptions();
                });
        }
        return fetchPage(1);
    }

    function fillPreviewOptions() {
        var sel = $('#ppPreviewUser');
        var current = sel.value;
        sel.innerHTML = '<option value="">选择人员…</option>' +
            state.userPool.map(function (u) {
                return '<option value="' + u.id + '">' +
                    esc((u.full_name || u.username) + '（' + u.username + '）') + '</option>';
            }).join('');
        if (current) { sel.value = current; }
    }

    // ------------------------------------------------------------------
    // 权限预览
    // ------------------------------------------------------------------
    function refreshPreview() {
        var uid = $('#ppPreviewUser').value;
        var body = $('#ppPreviewBody');
        if (!uid) {
            body.innerHTML = '<div class="pp-empty"><i class="fa fa-eye"></i>请选择人员查看其最终生效权限</div>';
            return;
        }
        body.innerHTML = '<div class="pp-empty">加载中…</div>';
        api('/rbac/api/users/' + uid + '/effective').then(function (data) {
            var perms = data.permissions || {};
            var allowed = Object.keys(perms).filter(function (c) { return perms[c]; });
            var user = findUser(Number(uid));
            var groups = (user && user.group_names) || [];
            var html = '<div class="pp-summary-grid">' +
                '<div class="pp-summary-card"><div class="pp-sum-label">数据范围</div><div class="pp-sum-value">' +
                esc(data.data_scope_label || SCOPE_LABELS[data.data_scope] || '-') + '</div></div>' +
                '<div class="pp-summary-card"><div class="pp-sum-label">生效权限</div><div class="pp-sum-value">' +
                allowed.length + ' 项</div></div>' +
                '<div class="pp-summary-card"><div class="pp-sum-label">所属角色</div><div class="pp-sum-value">' +
                groups.length + ' 个</div></div></div>';
            if (groups.length) {
                html += '<div class="pp-hint mt-2">角色：' + groups.map(function (n) {
                    return '<span class="pp-badge pp-badge-role">' + esc(n) + '</span>';
                }).join('') + '</div>';
            }
            // 按模块列出已允许的权限，便于快速核对
            var allowMap = {};
            allowed.forEach(function (c) { allowMap[c] = true; });
            var blocks = '';
            state.meta.permission_tree.forEach(function (mod) {
                var items = (mod.permissions || []).filter(function (p) { return allowMap[p.code]; });
                if (!items.length) { return; }
                blocks += '<div class="pp-preview-module"><div class="pp-pv-title">' + esc(mod.module_name) +
                    '</div><div class="pp-pv-items">' +
                    items.map(function (p) {
                        return '<span class="pp-badge pp-badge-role">' + esc(p.name) + '</span>';
                    }).join('') + '</div></div>';
            });
            body.innerHTML = html + (blocks || '<div class="pp-empty">该人员没有任何生效权限</div>');
        }).catch(function (e) {
            body.innerHTML = '<div class="pp-empty">' + esc(e.message) + '</div>';
        });
    }

    // ------------------------------------------------------------------
    // 审计日志
    // ------------------------------------------------------------------
    var AUDIT_TYPE_LABELS = {
        add_user: '新增人员', update_user: '更新人员', delete_user: '删除人员',
        enable_user: '启用账号', disable_user: '停用账号',
        reset_password: '重置密码', change_password: '修改密码',
        update_permissions: '更新权限', delete_permission: '删除权限',
        add_group: '新增角色', update_group: '更新角色', delete_group: '删除角色',
        set_group_permissions: '配置角色权限', set_user_groups: '分配角色',
        set_user_overrides: '权限覆盖', set_org_options: '更新组织选项'
    };

    function auditTypeClass(type) {
        if (type === 'delete_user' || type === 'delete_group' || type === 'delete_permission') { return 't-danger'; }
        if (type === 'add_user' || type === 'add_group' || type === 'enable_user') { return 't-ok'; }
        return 't-warn';
    }

    function loadAudit() {
        var kw = ($('#ppAuditKeyword').value || '').trim();
        var body = $('#ppAuditBody');
        body.innerHTML = '<tr><td colspan="5" class="pp-empty">加载中…</td></tr>';
        return api('/rbac/api/audit/recent?limit=100&keyword=' + encodeURIComponent(kw)).then(function (data) {
            var logs = data.logs || [];
            state.loaded.audit = true;
            if (!logs.length) {
                body.innerHTML = '<tr><td colspan="5" class="pp-empty">暂无操作记录</td></tr>';
                return;
            }
            body.innerHTML = logs.map(function (l) {
                var type = l.operation_type || '';
                return '<tr>' +
                    '<td>' + esc(l.created_at || '') + '</td>' +
                    '<td>' + esc(l.username || '-') + '</td>' +
                    '<td><span class="pp-audit-type ' + auditTypeClass(type) + '">' +
                    esc(AUDIT_TYPE_LABELS[type] || type || '-') + '</span></td>' +
                    '<td>' + esc(l.operation_desc || '') + '</td>' +
                    '<td>' + esc(l.ip_address || '-') + '</td>' +
                    '</tr>';
            }).join('');
        }).catch(function (e) {
            body.innerHTML = '<tr><td colspan="5" class="pp-empty">' + esc(e.message) + '</td></tr>';
        });
    }

    // ------------------------------------------------------------------
    // 角色面板事件
    // ------------------------------------------------------------------
    function bindRoleEvents() {
        // 左侧角色列表
        $('#ppRoleList').addEventListener('click', function (ev) {
            var item = ev.target.closest('.pp-role-item');
            if (item) { selectRole(Number(item.getAttribute('data-id'))); }
        });
        // 子标签切换
        $$('#ppRoleDetail .pp-subtab').forEach(function (btn) {
            btn.addEventListener('click', function () { switchSubTab(btn.getAttribute('data-sub')); });
        });
        // 模块头：点击折叠 / 展开（复选框交给 change 事件）
        $('#ppPermTree').addEventListener('click', function (ev) {
            if (ev.target.closest('.pp-mod-check')) { return; }
            var head = ev.target.closest('.pp-perm-module-head');
            if (!head) { return; }
            var modEl = head.parentNode;
            var key = modEl.getAttribute('data-module');
            state.openModules[key] = !modEl.classList.contains('open');
            modEl.classList.toggle('open', state.openModules[key]);
        });
        // 权限勾选：模块全选 / 单项勾选
        $('#ppPermTree').addEventListener('change', function (ev) {
            var target = ev.target;
            if (target.classList.contains('pp-mod-check')) {
                // 模块全选只影响当前可见项（搜索过滤后可能只是模块的一部分）
                var modEl = target.closest('.pp-perm-module');
                $$('.pp-perm-check', modEl).forEach(function (cb) {
                    cb.checked = target.checked;
                    var code = cb.getAttribute('data-code');
                    if (target.checked) { state.permChecked[code] = true; }
                    else { delete state.permChecked[code]; }
                });
                syncModuleCheck(modEl);
                updatePermStat();
                return;
            }
            if (target.classList.contains('pp-perm-check')) {
                var code = target.getAttribute('data-code');
                if (target.checked) { state.permChecked[code] = true; }
                else { delete state.permChecked[code]; }
                syncModuleCheck(target.closest('.pp-perm-module'));
                updatePermStat();
            }
        });
        // 权限搜索与批量展开
        $('#ppPermSearch').addEventListener('input', function () {
            state.permKeyword = this.value;
            renderPermissionTree();
        });
        $('#ppBtnExpandPerms').addEventListener('click', function () { setAllModulesOpen(true); });
        $('#ppBtnCollapsePerms').addEventListener('click', function () { setAllModulesOpen(false); });
        $('#ppBtnSavePerms').addEventListener('click', saveRolePermissions);
        // 数据范围单选
        $('#ppScopeGrid').addEventListener('change', function (ev) {
            var radio = ev.target;
            if (radio.name !== 'ppScope') { return; }
            state.roleScope = radio.value;
            renderScope();
        });
        $('#ppBtnSaveScope').addEventListener('click', saveRoleScope);
        // 成员搜索与勾选（change 即写内存，搜索重渲染不丢状态）
        $('#ppMemberSearch').addEventListener('input', function () {
            state.memberKeyword = this.value;
            renderMembers();
        });
        $('#ppMemberList').addEventListener('change', function (ev) {
            var cb = ev.target;
            if (!cb.classList.contains('pp-member-check')) { return; }
            if (cb.checked) { state.roleMembers[cb.value] = true; }
            else { delete state.roleMembers[cb.value]; }
            $('#ppMemberStat').textContent = '已绑定 ' + Object.keys(state.roleMembers).length + ' 人';
        });
        $('#ppBtnSaveMembers').addEventListener('click', saveRoleMembers);
        // 角色增删改
        $('#ppBtnNewRole').addEventListener('click', function () { openGroupModal(0); });
        $('#ppBtnEditRole').addEventListener('click', function () { openGroupModal(state.roleId); });
        $('#ppBtnDeleteRole').addEventListener('click', deleteRole);
        $('#ppBtnSaveGroup').addEventListener('click', saveGroup);
    }

    // ------------------------------------------------------------------
    // 预览与审计事件
    // ------------------------------------------------------------------
    function bindPreviewAuditEvents() {
        $('#ppPreviewUser').addEventListener('change', refreshPreview);
        $('#ppBtnRefreshPreview').addEventListener('click', refreshPreview);
        $('#ppBtnRefreshAudit').addEventListener('click', function () { loadAudit(); });
        $('#ppAuditKeyword').addEventListener('keydown', function (ev) {
            if (ev.key === 'Enter') { loadAudit(); }
        });
    }
})();
