/* 生产入库手机填报：LOT 扫码带出、状态校验、提交与本地草稿。 */
(function () {
    'use strict';
    var M = window.MesMobile;
    var cfg = window.MES_MOBILE_CFG || {};
    var clientId = M.newClientId();
    var statusInfo = null;
    var lotInfo = null;
    var flushing = false;
    var suggestTimer = null;
    var suggestSeq = 0;

    var el = {
        lot: document.getElementById('f-lot'), date: document.getElementById('f-date'),
        qty: document.getElementById('f-qty'), operator: document.getElementById('f-operator'),
        remark: document.getElementById('f-remark'), submit: document.getElementById('btn-submit'),
        suggestions: document.getElementById('m-lot-suggestions')
    };

    function setLotInfo(info) {
        lotInfo = info || null;
        document.getElementById('v-pno').textContent = (info && info.pno) || '—';
        document.getElementById('v-vehicle').textContent = (info && info.vehicle_type) || '—';
    }

    function form() {
        return {
            lot_no: (el.lot.value || '').trim(),
            pno: (lotInfo && lotInfo.pno) || '',
            vehicle_type: (lotInfo && lotInfo.vehicle_type) || '',
            inbound_date: el.date.value || M.today(),
            inbound_qty: (el.qty.value || '').trim(),
            operator: (el.operator.value || '').trim() || cfg.defaultOperator || '',
            remark: (el.remark.value || '').trim(),
            clientRequestId: clientId,
            offline: !navigator.onLine
        };
    }

    function applyForm(data) {
        if (!data) return;
        clientId = data.clientRequestId || M.newClientId();
        el.lot.value = data.lot_no || '';
        setLotInfo({pno: data.pno, vehicle_type: data.vehicle_type});
        el.date.value = data.inbound_date || M.today();
        el.qty.value = data.inbound_qty || '';
        el.operator.value = data.operator || cfg.defaultOperator || '';
        el.remark.value = data.remark || '';
        lookupLot();
    }

    function save() {
        M.saveDraft(cfg, form());
    }

    function hideSuggestions() {
        if (!el.suggestions) return;
        el.suggestions.style.display = 'none';
        el.suggestions.innerHTML = '';
    }

    function renderSuggestions(items, keyword, seq) {
        if (!el.suggestions || seq !== suggestSeq) return;
        el.suggestions.innerHTML = '';
        if (!items.length || !(el.lot.value || '').trim() === keyword || !keyword) {
            hideSuggestions();
            return;
        }
        items.forEach(function (item) {
            var row = document.createElement('div');
            row.className = 'm-suggestion-item';
            var main = document.createElement('div');
            main.className = 'm-suggestion-main';
            main.textContent = item.lot_no;
            var sub = document.createElement('div');
            sub.className = 'm-suggestion-sub';
            sub.textContent = [item.pno, item.vehicle_type,
                '剩余 ' + item.remaining_qty].filter(Boolean).join(' · ');
            row.appendChild(main);
            row.appendChild(sub);
            row.addEventListener('mousedown', function (e) { e.preventDefault(); });
            row.addEventListener('click', function () {
                el.lot.value = item.lot_no;
                hideSuggestions();
                setLotInfo(item);
                lookupLot();
            });
            el.suggestions.appendChild(row);
        });
        el.suggestions.style.display = 'block';
    }

    function suggestLots() {
        if (!el.suggestions || !cfg.lotSuggestUrl) return;
        var keyword = (el.lot.value || '').trim();
        suggestSeq += 1;
        var seq = suggestSeq;
        clearTimeout(suggestTimer);
        if (keyword.length < 2) {
            hideSuggestions();
            return;
        }
        suggestTimer = setTimeout(function () {
            M.fetchJson(cfg.lotSuggestUrl + '?q=' + encodeURIComponent(keyword), {})
                .then(function (res) {
                    renderSuggestions((res && res.items) || [], keyword, seq);
                })
                .catch(function () {
                    if (seq === suggestSeq) hideSuggestions();
                });
        }, 180);
    }

    function lookupLot() {
        var lotNo = (el.lot.value || '').trim();
        if (!lotNo) return;
        var msg = document.getElementById('m-lot-msg');
        setLotInfo(null);
        document.getElementById('v-plan-qty').textContent = '—';
        document.getElementById('v-remain').textContent = '—';
        msg.textContent = '正在校验 LOT…';
        M.fetchJson(cfg.lotLookupUrl + '?lot_no=' + encodeURIComponent(lotNo), {})
            .then(function (res) {
                if (!res.success) {
                    setLotInfo(null);
                    msg.textContent = res.message || '未找到该 LOT';
                    return;
                }
                var info = res.item || {};
                setLotInfo(info);
                return M.fetchJson(cfg.statusCheckUrl + '?lot_no=' + encodeURIComponent(lotNo)
                    + '&inbound_qty=' + encodeURIComponent(el.qty.value || '1'), {})
                    .then(function (st) {
                        var item = (st && st.item) || {};
                        statusInfo = item;
                        document.getElementById('v-plan-qty').textContent = item.plan_qty || '—';
                        document.getElementById('v-remain').textContent = item.can_submit
                            ? (item.remaining_qty || 0) : '不可提交';
                        msg.textContent = item.message || 'LOT 校验完成';
                    });
            })
            .catch(function () {
                setLotInfo(null);
                msg.textContent = '网络异常，恢复网络后重试';
            });
    }

    function validate(data) {
        if (!data.lot_no) return '请先扫描或输入 LOT';
        if (!data.pno) return '未获取到品番，请重新选择 LOT 或联系生管登录计划';
        if (!data.inbound_qty || !/^\d+$/.test(data.inbound_qty) || Number(data.inbound_qty) <= 0) {
            return '入库数量必须为正整数';
        }
        if (!data.operator) return '请填写作业者';
        return '';
    }

    function submit(draft) {
        if (flushing) return;
        var data = draft || form();
        var error = validate(data);
        if (error) { M.showAlert(error, false); return; }
        var payload = {
            lot_no: data.lot_no, pno: data.pno, vehicle_type: data.vehicle_type,
            inbound_date: data.inbound_date,
            inbound_qty: Number(data.inbound_qty), operator: data.operator, remark: data.remark
        };
        flushing = true;
        el.submit.disabled = true;
        el.submit.textContent = '提交中…';
        var url = cfg.apiBase;
        var method = 'POST';
        var id = data.id || null;
        if (id) { url += '/' + id; method = 'PUT'; }
        M.fetchJson(cfg.statusCheckUrl + '?lot_no=' + encodeURIComponent(data.lot_no)
            + '&inbound_qty=' + encodeURIComponent(data.inbound_qty)
            + (id ? '&exclude_id=' + id : ''), {})
            .then(function (st) {
                if (!st || !st.item || !st.item.can_submit) {
                    return {ok: false, message: (st && st.item && st.item.message) || 'LOT 校验未通过'};
                }
                return M.fetchJson(url, {
                    method: method,
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify(payload)
                }).then(function (res) {
                    return {ok: !!(res && res.success), message: (res && res.message) || '保存失败'};
                });
            })
            .catch(function () { return {ok: false, message: '网络异常，已为您暂存，恢复网络后重试'}; })
            .then(function (result) {
                flushing = false;
                el.submit.disabled = false;
                el.submit.textContent = '提交入库';
                if (result.ok) {
                    M.removeDraft(cfg.draftKey, data.clientRequestId);
                    M.showAlert('提交成功', true);
                    el.qty.value = '';
                    el.remark.value = '';
                    statusInfo = null;
                } else {
                    data.lastError = result.message;
                    M.saveDraft(cfg, data);
                    M.showAlert(result.message, false);
                }
            });
    }

    function flushDrafts() {
        if (flushing || !navigator.onLine) return;
        var drafts = M.readDrafts(cfg.draftKey);
        var queued = null;
        for (var i = 0; i < drafts.length; i++) {
            if (drafts[i].status === 'queued') { queued = drafts[i]; break; }
        }
        if (queued) submit(queued);
    }

    function init() {
        el.date.value = M.today();
        el.operator.value = cfg.defaultOperator || '';
        var drafts = M.readDrafts(cfg.draftKey);
        if (drafts.length) {
            var last = drafts[drafts.length - 1];
            document.getElementById('m-draft').style.display = 'block';
            document.getElementById('m-draft-info').textContent = '最近保存：'
                + new Date(last.updatedAt).toLocaleString();
            document.getElementById('m-draft-restore').onclick = function () {
                applyForm(last.form);
            };
        }
        ['input', 'change'].forEach(function (evt) {
            document.querySelector('.m-card:last-child').addEventListener(evt, function () {
                clearTimeout(window.__mesDraftTimer);
                window.__mesDraftTimer = setTimeout(save, 300);
            });
        });
        el.lot.addEventListener('input', suggestLots);
        el.lot.addEventListener('change', function () {
            hideSuggestions();
            lookupLot();
        });
        el.lot.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') {
                e.preventDefault();
                hideSuggestions();
                lookupLot();
            }
        });
        el.qty.addEventListener('input', function () {
            var lotNo = (el.lot.value || '').trim();
            if (lotNo && el.qty.value) {
                M.fetchJson(cfg.statusCheckUrl + '?lot_no=' + encodeURIComponent(lotNo)
                    + '&inbound_qty=' + encodeURIComponent(el.qty.value), {})
                    .then(function (st) {
                        if (!st || !st.success) return;
                        document.getElementById('v-remain').textContent = st.item.can_submit
                            ? st.item.remaining_qty : '不可提交';
                    });
            }
        });
        el.submit.addEventListener('click', function () { submit(); });
        window.addEventListener('online', flushDrafts);
        flushDrafts();
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
