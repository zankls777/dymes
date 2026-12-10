/* MES 移动端填报公共逻辑：本地草稿、状态提示、网络请求。 */
(function () {
    'use strict';

    function showAlert(message, ok) {
        var el = document.getElementById('m-alert');
        if (!el) return;
        el.textContent = message || '';
        el.className = 'alert ' + (ok ? 'alert-success' : 'alert-danger');
        el.style.display = message ? 'block' : 'none';
        if (ok && message) {
            setTimeout(function () { el.style.display = 'none'; }, 3500);
        }
    }

    function readDrafts(key) {
        try {
            var value = JSON.parse(localStorage.getItem(key) || '[]');
            return Array.isArray(value) ? value : [];
        } catch (e) {
            return [];
        }
    }

    function writeDrafts(key, drafts) {
        try { localStorage.setItem(key, JSON.stringify(drafts || [])); } catch (e) { /* 存储不可用时忽略 */ }
    }

    function saveDraft(config, form) {
        var drafts = readDrafts(config.draftKey);
        var clientId = form.clientRequestId;
        var current = null;
        for (var i = 0; i < drafts.length; i++) {
            if (drafts[i].clientRequestId === clientId) { current = drafts[i]; break; }
        }
        if (!current) {
            current = {clientRequestId: clientId, form: {}, status: 'draft',
                createdAt: Date.now(), updatedAt: Date.now(), lastError: ''};
            drafts.push(current);
        }
        current.form = form;
        current.status = form.offline ? 'queued' : 'draft';
        current.updatedAt = Date.now();
        writeDrafts(config.draftKey, drafts);
        var box = document.getElementById('m-draft');
        var info = document.getElementById('m-draft-info');
        if (box && info) {
            box.style.display = 'block';
            info.textContent = '最近保存：' + new Date(current.updatedAt).toLocaleString();
        }
        return current;
    }

    function removeDraft(key, clientId) {
        var rest = readDrafts(key).filter(function (d) { return d.clientRequestId !== clientId; });
        writeDrafts(key, rest);
        if (!rest.length) {
            var box = document.getElementById('m-draft');
            if (box) box.style.display = 'none';
        }
    }

    function fetchJson(url, options) {
        return fetch(url, options).then(function (r) {
            return r.json().catch(function () { return {success: false, message: '服务返回异常，请稍后再试'}; });
        });
    }

    function newClientId() {
        return 'm' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
    }

    function today() {
        var d = new Date();
        return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    }

    window.MesMobile = {
        showAlert: showAlert,
        readDrafts: readDrafts,
        writeDrafts: writeDrafts,
        saveDraft: saveDraft,
        removeDraft: removeDraft,
        fetchJson: fetchJson,
        newClientId: newClientId,
        today: today
    };
})();
