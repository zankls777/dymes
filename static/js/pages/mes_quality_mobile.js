/* 品质检查手机填报：LOT 扫码带出、状态校验、提交与本地草稿。 */
(function () {
    'use strict';
    var M = window.MesMobile;
    var cfg = window.MES_MOBILE_CFG || {};
    var clientId = M.newClientId();
    var flushing = false;

    var el = {
        lot: document.getElementById('f-lot'), date: document.getElementById('f-date'),
        qty: document.getElementById('f-qty'), checker: document.getElementById('f-checker'),
        operator: document.getElementById('f-operator'), remark: document.getElementById('f-remark'),
        submit: document.getElementById('btn-submit')
    };

    function form() {
        return {
            lot_no: (el.lot.value || '').trim(),
            check_at: el.date.value || M.today(),
            check_qty: (el.qty.value || '').trim(),
            checker: (el.checker.value || '').trim(),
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
        el.date.value = data.check_at || M.today();
        el.qty.value = data.check_qty || '';
        el.checker.value = data.checker || '';
        el.operator.value = data.operator || cfg.defaultOperator || '';
        el.remark.value = data.remark || '';
        lookupLot();
    }

    function save() { M.saveDraft(cfg, form()); }

    function lookupLot() {
        var lotNo = (el.lot.value || '').trim();
        if (!lotNo) return;
        var pno = document.getElementById('v-pno');
        var vehicle = document.getElementById('v-vehicle');
        var msg = document.getElementById('m-lot-msg');
        pno.textContent = '查询中…';
        vehicle.textContent = '—';
        msg.textContent = '正在校验 LOT…';
        M.fetchJson(cfg.lotLookupUrl + '?lot_no=' + encodeURIComponent(lotNo), {})
            .then(function (res) {
                if (!res.success) {
                    pno.textContent = '—';
                    vehicle.textContent = '—';
                    msg.textContent = res.message || '未找到该 LOT';
                    return;
                }
                var info = res.item || {};
                pno.textContent = info.pno || '—';
                vehicle.textContent = info.vehicle_type || '—';
                return M.fetchJson(cfg.statusCheckUrl + '?lot_no=' + encodeURIComponent(lotNo)
                    + '&check_qty=' + encodeURIComponent(el.qty.value || '1'), {})
                    .then(function (st) {
                        var item = (st && st.item) || {};
                        document.getElementById('v-plan-qty').textContent = item.plan_qty || '—';
                        document.getElementById('v-remain').textContent = item.can_submit
                            ? (item.remaining_qty || 0) : '不可提交';
                        msg.textContent = item.message || 'LOT 校验完成';
                    });
            })
            .catch(function () {
                pno.textContent = '—';
                vehicle.textContent = '—';
                msg.textContent = '网络异常，恢复网络后重试';
            });
    }

    function validate(data) {
        if (!data.lot_no) return '请先扫描或输入 LOT';
        if (!data.check_qty || !/^\d+$/.test(data.check_qty) || Number(data.check_qty) <= 0) {
            return '检查数量必须为正整数';
        }
        if (!data.checker) return '请填写检查员';
        return '';
    }

    function submit(draft) {
        if (flushing) return;
        var data = draft || form();
        var error = validate(data);
        if (error) { M.showAlert(error, false); return; }
        var payload = {
            lot_no: data.lot_no, check_at: data.check_at, check_qty: Number(data.check_qty),
            checker: data.checker, operator: data.operator, remark: data.remark
        };
        flushing = true;
        el.submit.disabled = true;
        el.submit.textContent = '提交中…';
        var url = cfg.apiBase;
        var method = 'POST';
        var id = data.id || null;
        if (id) { url += '/' + id; method = 'PUT'; }
        M.fetchJson(cfg.statusCheckUrl + '?lot_no=' + encodeURIComponent(data.lot_no)
            + '&check_qty=' + encodeURIComponent(data.check_qty)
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
                el.submit.textContent = '提交检查';
                if (result.ok) {
                    M.removeDraft(cfg.draftKey, data.clientRequestId);
                    M.showAlert('提交成功', true);
                    el.qty.value = '';
                    el.remark.value = '';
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
        el.lot.addEventListener('change', lookupLot);
        el.lot.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { e.preventDefault(); lookupLot(); }
        });
        el.qty.addEventListener('input', function () {
            var lotNo = (el.lot.value || '').trim();
            if (lotNo && el.qty.value) {
                M.fetchJson(cfg.statusCheckUrl + '?lot_no=' + encodeURIComponent(lotNo)
                    + '&check_qty=' + encodeURIComponent(el.qty.value), {})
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
