/* EO变更确认 页面交互
 * 流程：选车种 → 加载多EO品番 → 逐品番选基准/对比EO → 开始对比 → 展示差异 → 导出Excel
 * 依赖：window.EO_CONFIRM_CONFIG（字段定义）、meta[name=csrf-token]
 */
(function () {
    'use strict';

    var CFG = window.EO_CONFIRM_CONFIG || {};
    var CSRF = (document.querySelector('meta[name="csrf-token"]') || {}).content || '';

    var PART_RENDER_LIMIT = 100;   // 单次最多渲染的品番行数，避免大车种渲染卡顿
    var partFilterTimer = null;

    var state = {
        vehicle: '',
        includeFrozen: false, // 是否包含已冻结的历史 EO 版本
        parts: [],       // [{part, eos:[{eo,sub_rows,use_rows,frozen}], default_base_eo, default_compare_eo}]
        partIndex: {},   // part -> item，避免渲染时反复线性查找（O(n²) → O(n)）
        selected: {},    // part -> {base_eo, compare_eo, checked}
        result: null,    // 最近一次对比结果，导出时复用
        keyword: ''      // 品番过滤关键字
    };

    var el = {
        vehicle: document.getElementById('vehicleSelect'),
        reload: document.getElementById('btnReloadParts'),
        compare: document.getElementById('btnCompare'),
        exportBtn: document.getElementById('btnExport'),
        partsCard: document.getElementById('partsCard'),
        partsBody: document.getElementById('partsBody'),
        partCountHint: document.getElementById('partCountHint'),
        chkAllTop: document.getElementById('chkAllTop'),
        includeFrozen: document.getElementById('chkIncludeFrozen'),
        scopeHint: document.getElementById('scopeHint'),
        resultArea: document.getElementById('resultArea'),
        mask: document.getElementById('loadingMask'),
        loadingText: document.getElementById('loadingText')
    };

    // ------------------------------------------------------------ 基础工具
    function escapeHtml(v) {
        return String(v === null || v === undefined ? '' : v)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    function showLoading(text) {
        el.loadingText.textContent = text || '处理中…';
        el.mask.classList.add('show');
    }

    function hideLoading() {
        el.mask.classList.remove('show');
    }

    function toast(message, type) {
        var box = document.createElement('div');
        box.className = 'alert alert-' + (type || 'danger') + ' alert-dismissible fade show';
        box.style.cssText = 'position:fixed;top:16px;left:50%;transform:translateX(-50%);z-index:2100;min-width:280px;';
        box.innerHTML = escapeHtml(message) +
            '<button type="button" class="btn-close" data-bs-dismiss="alert"></button>';
        document.body.appendChild(box);
        setTimeout(function () { box.remove(); }, 4000);
    }

    function requestJSON(url, options) {
        var opt = options || {};
        return fetch(url, {
            method: opt.method || 'GET',
            credentials: 'same-origin',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': CSRF,
                'X-Requested-With': 'XMLHttpRequest'
            },
            body: opt.body ? JSON.stringify(opt.body) : undefined
        }).then(function (resp) {
            return resp.json().catch(function () {
                return { success: false, error: '服务端返回异常（HTTP ' + resp.status + '）' };
            });
        });
    }

    // ------------------------------------------------------------ 车种与品番
    /** 车种已由服务端内联渲染；仅当模板未注入时回退到 API 拉取 */
    function loadVehicles() {
        if (el.vehicle && el.vehicle.options.length > 1) {
            return Promise.resolve();   // 服务端已渲染，无需请求
        }
        showLoading('加载车种…');
        return requestJSON('/eo_change_confirm/api/vehicles').then(function (data) {
            if (!data.success) { throw new Error(data.error || '加载车种失败'); }
            el.vehicle.innerHTML = '<option value="">-- 请选择车种 --</option>' +
                data.items.map(function (v) {
                    return '<option value="' + escapeHtml(v) + '">' + escapeHtml(v) + '</option>';
                }).join('');
        }).catch(function (err) {
            toast(err.message);
        }).finally(hideLoading);
    }

    function loadParts(vehicle) {
        state.vehicle = vehicle;
        state.includeFrozen = !!(el.includeFrozen && el.includeFrozen.checked);
        state.parts = [];
        state.selected = {};
        state.result = null;
        el.resultArea.innerHTML = '';
        el.exportBtn.disabled = true;
        el.compare.disabled = true;

        if (el.scopeHint) {
            el.scopeHint.innerHTML = state.includeFrozen
                ? '<b class="text-warning">含冻结历史版本</b>（可追溯完整 EO 演进）'
                : '仅统计未删除且未冻结的数据';
        }

        if (!vehicle) {
            el.partsCard.style.display = 'none';
            el.partCountHint.textContent = '请先选择车种';
            return Promise.resolve();
        }

        showLoading('加载品番与EO…');
        var url = '/eo_change_confirm/api/parts?vehicle=' + encodeURIComponent(vehicle) +
            '&include_frozen=' + (state.includeFrozen ? '1' : '0');
        return requestJSON(url)
            .then(function (data) {
                if (!data.success) { throw new Error(data.error || '加载品番失败'); }
                state.parts = data.items || [];
                // 建立品番索引，渲染时避免每行重复线性查找
                state.partIndex = {};
                state.parts.forEach(function (item) { state.partIndex[item.part] = item; });
                // 为全部品番预置默认选择（不只是渲染出来的部分），
                // 保证「全选」与跨筛选提交时 EO 信息完整。
                // 品番数超过单次对比上限时默认全部不勾选，由用户筛选后自行选择，
                // 避免直接点「开始对比」就被上限拦截。
                var overLimit = CFG.maxParts && state.parts.length > CFG.maxParts;
                state.parts.forEach(function (item) {
                    state.selected[item.part] = {
                        base_eo: item.default_base_eo,
                        compare_eo: item.default_compare_eo,
                        checked: !overLimit
                    };
                });
                renderParts();
            }).catch(function (err) {
                toast(err.message);
            }).finally(hideLoading);
    }

    function eoOptionsHtml(part, currentEo) {
        var item = state.partIndex[part];
        if (!item) { return ''; }
        return item.eos.map(function (e) {
            var sel = e.eo === currentEo ? ' selected' : '';
            // 冻结的历史版本在选项上标注，避免与当前生效版本混淆
            var suffix = e.frozen ? '（冻结）' : '';
            return '<option value="' + escapeHtml(e.eo) + '"' + sel + '>' +
                escapeHtml(e.eo) + suffix + '</option>';
        }).join('');
    }

    function renderParts() {
        var list = state.parts;
        if (state.keyword) {
            var kw = state.keyword.toLowerCase();
            list = list.filter(function (p) { return p.part.toLowerCase().indexOf(kw) >= 0; });
        }

        if (!list.length) {
            el.partsCard.style.display = '';
            el.partsBody.innerHTML = '<tr><td colspan="7" class="empty-block">' +
                (state.parts.length
                    ? '没有匹配「' + escapeHtml(state.keyword) + '」的品番'
                    : (state.includeFrozen
                        ? '该车种（含冻结历史版本）下没有存在多个 EO 的品番'
                        : '该车种下没有存在多个 EO 的品番，可尝试开启「包含冻结数据」查看历史版本')) +
                '</td></tr>';
            el.partCountHint.textContent = state.parts.length
                ? '已过滤，无匹配项' : '无多EO品番';
            el.compare.disabled = true;
            return;
        }

        // 品番过多时只渲染前 N 条：完整数据集仍在 state.parts 中，
        // 勾选状态按 part 名保存在 state.selected，翻页/过滤不会丢。
        var shown = list.slice(0, PART_RENDER_LIMIT);
        el.partsCard.style.display = '';
        el.partsBody.innerHTML = shown.map(function (item) {
            var sel = state.selected[item.part] || {};
            var baseEoValue = sel.base_eo || item.default_base_eo;
            var cmpEoValue = sel.compare_eo || item.default_compare_eo;
            var baseEo = item.eos.find(function (e) { return e.eo === baseEoValue; }) || {};
            var cmpEo = item.eos.find(function (e) { return e.eo === cmpEoValue; }) || {};
            var frozenCount = item.eos.filter(function (e) { return e.frozen; }).length;
            var frozenBadge = frozenCount
                ? ' <span class="badge bg-secondary" title="含冻结历史版本">' + frozenCount + ' 冻结</span>'
                : '';
            var checked = sel.checked === false ? '' : ' checked';
            return '<tr data-part="' + escapeHtml(item.part) + '">' +
                '<td><input type="checkbox" class="form-check-input chk-part"' + checked + '></td>' +
                '<td class="fw-bold">' + escapeHtml(item.part) + '</td>' +
                '<td><span class="badge bg-info">' + item.eos.length + '</span>' + frozenBadge + '</td>' +
                '<td><select class="form-select form-select-sm eo-select sel-base">' +
                eoOptionsHtml(item.part, baseEoValue) + '</select></td>' +
                '<td><select class="form-select form-select-sm eo-select sel-compare">' +
                eoOptionsHtml(item.part, cmpEoValue) + '</select></td>' +
                '<td class="text-muted">' + (baseEo.sub_rows || 0) + ' → ' + (cmpEo.sub_rows || 0) + '</td>' +
                '<td class="text-muted">' + (baseEo.use_rows || 0) + ' → ' + (cmpEo.use_rows || 0) + '</td>' +
                '</tr>';
        }).join('');

        // 提示按事实逐条追加，避免多条信息互相覆盖导致用户看不到关键限制
        var parts = ['共 ' + list.length + ' 个多EO品番' + (state.includeFrozen ? '（含冻结）' : '')];
        if (list.length > shown.length) {
            parts.push('当前显示前 ' + shown.length + ' 个，请用筛选框缩小范围');
        }
        if (CFG.maxParts && list.length > CFG.maxParts) {
            parts.push('超过单次对比上限 ' + CFG.maxParts + ' 个，默认未勾选');
        } else if (list.length > 50) {
            parts.push('建议分批勾选对比');
        }
        el.partCountHint.textContent = parts.join('，');
        el.partCountHint.className = (list.length > shown.length
            || (CFG.maxParts && list.length > CFG.maxParts)
            || list.length > 50) ? 'eo-hint text-warning' : 'eo-hint';

        el.compare.disabled = false;
        el.chkAllTop.checked = false;
        el.chkAllTop.indeterminate = false;
        bindPartEvents();
    }

    function bindPartEvents() {
        el.partsBody.querySelectorAll('tr[data-part]').forEach(function (tr) {
            var part = tr.dataset.part;
            var chk = tr.querySelector('.chk-part');
            var selBase = tr.querySelector('.sel-base');
            var selCompare = tr.querySelector('.sel-compare');
            var cells = tr.querySelectorAll('td');

            // 切换 EO 时同步行数展示，并禁止基准与对比选同一个 EO
            function refreshRowCells() {
                var item = state.partIndex[part];
                if (!item) { return; }
                var b = item.eos.find(function (e) { return e.eo === selBase.value; }) || {};
                var c = item.eos.find(function (e) { return e.eo === selCompare.value; }) || {};
                cells[5].textContent = (b.sub_rows || 0) + ' → ' + (c.sub_rows || 0);
                cells[6].textContent = (b.use_rows || 0) + ' → ' + (c.use_rows || 0);
            }

            chk.addEventListener('change', function () {
                // 勾选状态记在 state.selected 上，切换过滤/重新渲染后不丢失
                state.selected[part] = state.selected[part] || {};
                state.selected[part].checked = this.checked;
                updateTopCheckbox();
            });

            selBase.addEventListener('change', function () {
                state.selected[part].base_eo = this.value;
                refreshRowCells();
            });

            selCompare.addEventListener('change', function () {
                state.selected[part].compare_eo = this.value;
                refreshRowCells();
            });
        });
    }

    /** 当前过滤条件下的完整品番清单（不只是渲染出来的前 N 条） */
    function filteredParts() {
        if (!state.keyword) { return state.parts; }
        var kw = state.keyword.toLowerCase();
        return state.parts.filter(function (p) { return p.part.toLowerCase().indexOf(kw) >= 0; });
    }

    /** 批量设置勾选状态，作用于过滤后的全部品番 */
    function setAllChecked(checked) {
        var list = filteredParts();
        if (checked && CFG.maxParts && list.length > CFG.maxParts) {
            toast('当前筛选有 ' + list.length + ' 个品番，超过单次上限 ' + CFG.maxParts +
                  '，请用筛选框缩小范围后分批对比');
            return;
        }
        list.forEach(function (item) {
            state.selected[item.part] = state.selected[item.part] || {
                base_eo: item.default_base_eo, compare_eo: item.default_compare_eo
            };
            state.selected[item.part].checked = checked;
        });
        el.partsBody.querySelectorAll('.chk-part').forEach(function (c) { c.checked = checked; });
        el.chkAllTop.checked = checked;
        el.chkAllTop.indeterminate = false;
        updateSelectedHint();
    }

    /** 已勾选数量提示 */
    function updateSelectedHint() {
        var n = collectSelectedParts().length;
        if (n && el.partCountHint.textContent.indexOf('已勾选') < 0) {
            el.partCountHint.textContent += ' ｜ 已勾选 ' + n + ' 个';
        }
    }

    /** 返回已勾选的品番（含未渲染的），并校验 EO 合法性 */
    function collectSelectedParts() {
        var out = [];
        state.parts.forEach(function (item) {
            var sel = state.selected[item.part];
            if (sel && sel.checked === false) { return; }
            // 未显式取消的默认视为勾选（与渲染时的默认 checked 一致）
            if (!sel || !sel.base_eo) { return; }
            out.push({ part: item.part, base_eo: sel.base_eo, compare_eo: sel.compare_eo });
        });
        return out;
    }

    function updateTopCheckbox() {
        var all = el.partsBody.querySelectorAll('.chk-part');
        var checked = el.partsBody.querySelectorAll('.chk-part:checked');
        el.chkAllTop.checked = all.length > 0 && all.length === checked.length;
        el.chkAllTop.indeterminate = checked.length > 0 && checked.length < all.length;
        updateSelectedHint();
    }

    function collectItems() {
        var items = collectSelectedParts();
        for (var i = 0; i < items.length; i++) {
            if (!items[i].base_eo || !items[i].compare_eo) {
                toast('品番 ' + items[i].part + ' 未选择 EO');
                return null;
            }
            if (items[i].base_eo === items[i].compare_eo) {
                toast('品番 ' + items[i].part + ' 的基准 EO 与对比 EO 不能相同');
                return null;
            }
        }
        if (!items.length) { toast('请至少勾选一个品番'); return null; }
        if (CFG.maxParts && items.length > CFG.maxParts) {
            toast('单次最多对比 ' + CFG.maxParts + ' 个品番，当前已勾选 ' + items.length +
                  ' 个，请分批对比');
            return null;
        }
        return items;
    }

    // ------------------------------------------------------------ 结果渲染
    var DIFF_META = [
        { key: 'added', label: '新增', cls: 'stat-added', rowCls: 'row-added' },
        { key: 'removed', label: '删除', cls: 'stat-removed', rowCls: 'row-removed' },
        { key: 'modified', label: '修改', cls: 'stat-modified', rowCls: 'row-modified' }
    ];

    function summaryBadges(scopeBlock) {
        var s = scopeBlock.summary;
        var total = s.added + s.removed + s.modified;
        if (!total) { return '<span class="stat-badge stat-none">无差异</span>'; }
        return DIFF_META.map(function (m) {
            return s[m.key] ? '<span class="stat-badge ' + m.cls + ' ms-1">' +
                m.label + ' ' + s[m.key] + '</span>' : '';
        }).join('');
    }

    function baseColumns(fields, withChange) {
        var lead = ['品番', '基准EO', '对比EO'];
        if (withChange) { lead = lead.concat(['变更字段', '基准值', '对比值']); }
        return lead.map(function (h) {
            return '<th>' + escapeHtml(h) + '</th>';
        }).join('') + fields.map(function (f) {
            return '<th>' + escapeHtml(f[1]) + '</th>';
        }).join('');
    }

    /** 标识列：品番 / 基准EO / 对比EO */
    function identityCells(res) {
        return [res.part, res.base_eo, res.compare_eo].map(function (v) {
            return '<td>' + escapeHtml(v) + '</td>';
        }).join('');
    }

    /** 字段值列（不含标识列） */
    function fieldCellsHtml(row, fields) {
        return fields.map(function (f) {
            var v = (row.values && row.values[f[0]] !== undefined) ? row.values[f[0]] : '';
            return '<td>' + escapeHtml(v) + '</td>';
        }).join('');
    }

    function rowValuesHtml(res, row, fields) {
        return identityCells(res) + fieldCellsHtml(row, fields);
    }

    /** 渲染某个差异类型的表格：新增/删除逐行展示，修改按字段展开 */
    function diffTableHtml(res, scope, fields, diffType) {
        var block = res[scope];
        var rows = block[diffType];
        if (!rows || !rows.length) {
            return '<div class="empty-block">无' + DIFF_META.find(function (m) {
                return m.key === diffType;
            }).label + '记录</div>';
        }

        var meta = DIFF_META.find(function (m) { return m.key === diffType; });
        var head = baseColumns(fields, diffType === 'modified');
        var body;

        if (diffType === 'modified') {
            // 变更字段/基准值/对比值紧跟标识列，其余字段列在后
            body = rows.map(function (row) {
                var restCells = fieldCellsHtml(row, fields);
                return row.changes.map(function (ch) {
                    return '<tr class="' + meta.rowCls + '">' +
                        identityCells(res) +
                        '<td class="change-cell">' + escapeHtml(ch.label) + '</td>' +
                        '<td class="val-base">' + escapeHtml(ch.base) + '</td>' +
                        '<td class="val-compare">' + escapeHtml(ch.compare) + '</td>' +
                        restCells + '</tr>';
                }).join('');
            }).join('');
        } else {
            body = rows.map(function (row) {
                return '<tr class="' + meta.rowCls + '">' + rowValuesHtml(res, row, fields) + '</tr>';
            }).join('');
        }

        return '<div class="table-responsive tab-pane-scroll"><table class="table table-sm table-bordered diff-table">' +
            '<thead><tr>' + head + '</tr></thead><tbody>' + body + '</tbody></table></div>';
    }

    function scopeTabsHtml(res, scope, fields, uid) {
        var block = res[scope];
        var tabs = DIFF_META.map(function (m, idx) {
            var count = block.summary[m.key];
            var active = idx === 0 ? ' active' : '';
            var disabledCls = count ? '' : ' text-muted';
            return '<li class="nav-item"><button class="nav-link' + active + disabledCls +
                '" data-bs-toggle="tab" data-bs-target="#' + uid + '-' + m.key + '" type="button">' +
                m.label + ' <span class="badge bg-secondary">' + count + '</span></button></li>';
        }).join('');

        var panes = DIFF_META.map(function (m, idx) {
            return '<div class="tab-pane fade' + (idx === 0 ? ' show active' : '') +
                '" id="' + uid + '-' + m.key + '">' + diffTableHtml(res, scope, fields, m.key) + '</div>';
        }).join('');

        return '<ul class="nav nav-tabs mb-2">' + tabs + '</ul><div class="tab-content">' + panes + '</div>';
    }

    function partCardHtml(res, index) {
        var uid = 'p' + index;
        var sub = res.sublist, use = res.usagelist;
        return '<div class="card result-card">' +
            '<div class="card-header py-2 d-flex flex-wrap justify-content-between align-items-center">' +
            '<div><span class="fw-bold me-2">' + escapeHtml(res.part) + '</span>' +
            '<span class="badge bg-light text-dark border">' + escapeHtml(res.base_eo) +
            ' → ' + escapeHtml(res.compare_eo) + '</span></div>' +
            '<div class="small text-muted">SubList ' + sub.rows.base + '→' + sub.rows.compare +
            ' 行 ｜ UsageList ' + use.rows.base + '→' + use.rows.compare + ' 行</div>' +
            '</div>' +
            '<div class="card-body py-2">' +
            '<ul class="nav nav-pills mb-2" role="tablist">' +
            '<li class="nav-item"><button class="nav-link active" data-bs-toggle="pill" data-bs-target="#' + uid + '-sub" type="button">' +
            'SubList 明细</button></li>' +
            '<li class="nav-item"><button class="nav-link" data-bs-toggle="pill" data-bs-target="#' + uid + '-use" type="button">' +
            'UsageList 明细</button></li>' +
            '</ul>' +
            '<div class="tab-content">' +
            '<div class="tab-pane fade show active" id="' + uid + '-sub">' +
            '<div class="mb-2">' + summaryBadges(sub) + '</div>' +
            scopeTabsHtml(res, 'sublist', CFG.subFields, uid + '-s') + '</div>' +
            '<div class="tab-pane fade" id="' + uid + '-use">' +
            '<div class="mb-2">' + summaryBadges(use) + '</div>' +
            scopeTabsHtml(res, 'usagelist', CFG.useFields, uid + '-u') + '</div>' +
            '</div></div></div>';
    }

    function renderResult(data) {
        var total = data.total;
        var scopeTag = data.include_frozen
            ? '<span class="badge bg-warning text-dark">含冻结历史版本</span>'
            : '<span class="badge bg-light text-dark border">仅活跃数据</span>';
        var head = '<div class="alert alert-' +
            (total.added + total.removed + total.modified ? 'info' : 'success') + ' d-flex flex-wrap gap-3 align-items-center">' +
            '<b>对比完成：</b>' +
            '<span>车种 <b>' + escapeHtml(data.vehicle) + '</b></span>' +
            scopeTag +
            '<span>品番 ' + data.part_count + ' 个（有差异 ' + data.changed_part_count + ' 个）</span>' +
            '<span class="stat-badge stat-added">新增 ' + total.added + '</span>' +
            '<span class="stat-badge stat-removed">删除 ' + total.removed + '</span>' +
            '<span class="stat-badge stat-modified">修改 ' + total.modified + '</span>' +
            '</div>';

        el.resultArea.innerHTML = head + data.results.map(partCardHtml).join('');
        el.exportBtn.disabled = !CFG.canExport;
        window.scrollTo({ top: el.resultArea.offsetTop - 20, behavior: 'smooth' });
    }

    // ------------------------------------------------------------ 事件绑定
    function doCompare() {
        var items = collectItems();
        if (!items) { return; }
        showLoading('对比中，请稍候…');
        requestJSON('/eo_change_confirm/api/compare', {
            method: 'POST',
            body: { vehicle: state.vehicle, items: items,
                    include_frozen: state.includeFrozen }
        }).then(function (data) {
            if (!data.success) { throw new Error(data.error || '对比失败'); }
            state.result = data;
            renderResult(data);
        }).catch(function (err) {
            toast(err.message);
        }).finally(hideLoading);
    }

    function doExport() {
        var items = collectItems();
        if (!items) { return; }
        showLoading('生成Excel中，请稍候…');

        fetch('/eo_change_confirm/api/export', {
            method: 'POST',
            credentials: 'same-origin',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': CSRF,
                'X-Requested-With': 'XMLHttpRequest'
            },
            body: JSON.stringify({ vehicle: state.vehicle, items: items,
                                   include_frozen: state.includeFrozen })
        }).then(function (resp) {
            var type = resp.headers.get('Content-Type') || '';
            if (type.indexOf('application/json') >= 0) {
                return resp.json().then(function (d) {
                    throw new Error(d.error || '导出失败');
                });
            }
            var disposition = resp.headers.get('Content-Disposition') || '';
            var match = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
            var filename = match ? decodeURIComponent(match[1]) : 'EO变更确认.xlsx';
            return resp.blob().then(function (blob) {
                var url = URL.createObjectURL(blob);
                var a = document.createElement('a');
                a.href = url;
                a.download = filename;
                document.body.appendChild(a);
                a.click();
                a.remove();
                URL.revokeObjectURL(url);
            });
        }).catch(function (err) {
            toast(err.message);
        }).finally(hideLoading);
    }

    el.vehicle.addEventListener('change', function () { loadParts(this.value); });
    el.reload.addEventListener('click', function () { loadParts(el.vehicle.value); });
    el.compare.addEventListener('click', doCompare);
    if (el.exportBtn) { el.exportBtn.addEventListener('click', doExport); }

    // 切换「包含冻结数据」：口径变了，必须重新加载品番并清空上一次对比结果
    if (el.includeFrozen) {
        el.includeFrozen.addEventListener('change', function () {
            state.includeFrozen = this.checked;
            if (!el.vehicle.value) {
                if (el.scopeHint) {
                    el.scopeHint.innerHTML = state.includeFrozen
                        ? '<b class="text-warning">含冻结历史版本</b>（可追溯完整 EO 演进）'
                        : '仅统计未删除且未冻结的数据';
                }
                return;
            }
            loadParts(el.vehicle.value);
        });
    }

    el.chkAllTop.addEventListener('change', function () {
        var checked = this.checked;
        el.partsBody.querySelectorAll('tr[data-part]').forEach(function (tr) {
            var part = tr.dataset.part;
            state.selected[part] = state.selected[part] || {};
            state.selected[part].checked = checked;
            tr.querySelector('.chk-part').checked = checked;
        });
        el.chkAllTop.indeterminate = false;
        updateSelectedHint();
    });

    document.getElementById('btnCheckAll').addEventListener('click', function () {
        setAllChecked(true);
    });

    document.getElementById('btnUncheckAll').addEventListener('click', function () {
        setAllChecked(false);
    });

    // 品番筛选：只影响渲染，不改变已保存的勾选与 EO 选择
    var partFilterInput = document.getElementById('partFilter');
    if (partFilterInput) {
        partFilterInput.addEventListener('input', function () {
            var value = this.value.trim();
            clearTimeout(partFilterTimer);
            partFilterTimer = setTimeout(function () {
                state.keyword = value;
                renderParts();
            }, 250);
        });
    }

    loadVehicles();
})();
