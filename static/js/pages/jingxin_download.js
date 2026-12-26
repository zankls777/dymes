/* 资料自动下载(京信) 控制台前端逻辑。
 * 与原独立程序 web/static/index.html 的内嵌脚本保持同等功能：
 * 状态轮询、日志增量拉取/清空/导出、配置读写、任务启停（增量/全量）。
 * 接口前缀统一为 /jingxin_download。
 */
(function () {
    'use strict';

    var API = '/jingxin_download';
    var lastLogId = 0, logCount = 0, timer = null, running = false, currentCfg = {};
    var csrfToken = (document.querySelector('meta[name="csrf-token"]') || {}).content || '';

    function $(id) { return document.getElementById(id); }

    function fmtDur(s) {
        if (s === null || s === undefined) return '--';
        s = Math.floor(s);
        var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
        if (h > 0) return h + 'h ' + m + 'm';
        if (m > 0) return m + 'm ' + sec + 's';
        return sec + 's';
    }

    function fmtBytes(n) {
        if (!n) return '0 B';
        var u = ['B', 'KB', 'MB', 'GB', 'TB'], i = 0;
        while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
        return (i === 0 ? Math.round(n) : n.toFixed(1)) + ' ' + u[i];
    }

    function toast(msg, isErr) {
        var el = $('jxToast');
        if (!el) return;
        $('jxToastMsg').textContent = msg;
        el.className = 'toast align-items-center border-0 ' + (isErr ? 'text-bg-danger' : 'text-bg-dark');
        if (window.bootstrap && window.bootstrap.Toast) {
            window.bootstrap.Toast.getOrCreateInstance(el, { delay: 2600 }).show();
        }
    }

    function api(path, opts) {
        opts = opts || {};
        opts.headers = Object.assign({
            'X-CSRFToken': csrfToken,
            'X-Requested-With': 'XMLHttpRequest'
        }, opts.headers || {});
        return fetch(API + path, opts).then(function (r) {
            return r.json().catch(function () { return { success: false, error: '响应解析失败' }; });
        });
    }

    // ---------- 日志 ----------
    function appendLogs(items) {
        if (!items.length) return;
        var box = $('jxLog');
        var atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
        var frag = document.createDocumentFragment();
        items.forEach(function (it) {
            var cls = it.level === 'WARNING' ? ' warn'
                : ((it.level === 'ERROR' || it.level === 'CRITICAL') ? ' err' : '');
            var div = document.createElement('div');
            div.className = 'jx-ln' + cls;
            var t = document.createElement('span'); t.className = 't'; t.textContent = it.time;
            var lv = document.createElement('span'); lv.className = 'lv'; lv.textContent = String(it.level).slice(0, 5);
            var m = document.createElement('span'); m.className = 'm'; m.textContent = it.msg;
            div.appendChild(t); div.appendChild(lv); div.appendChild(m);
            frag.appendChild(div);
        });
        box.appendChild(frag);
        logCount += items.length;
        $('jxLogCount').textContent = logCount > 0 ? logCount + ' 条' : '';
        // 限制 DOM 数量，长期运行防内存膨胀
        while (box.childNodes.length > 3000) box.removeChild(box.firstChild);
        if ($('jxAutoScroll').checked || atBottom) box.scrollTop = box.scrollHeight;
    }

    function loadLogs() {
        return api('/api/logs?since=' + lastLogId).then(function (res) {
            if (res.items && res.items.length) {
                lastLogId = res.last;
                appendLogs(res.items);
            }
        });
    }

    // ---------- 状态 ----------
    function setRunning(v) {
        if (v === running) return;
        running = v;
        $('jxDot').className = 'jx-dot' + (v ? ' run' : '');
        $('jxState').textContent = v ? '运行中' : '已停止';
        $('jxBtnStartIncr').disabled = v;
        $('jxBtnStartFull').disabled = v;
        $('jxBtnStop').disabled = !v;
        $('jxSpin').style.display = v ? 'block' : 'none';
    }

    function loadStatus() {
        return api('/api/status').then(function (s) {
            if (s.success === false) {
                if (s.error) {
                    var box = $('jxAlert');
                    box.textContent = s.error;
                    box.classList.remove('d-none');
                }
                return;
            }
            setRunning(!!s.running);
            $('jxmSpeed').textContent = fmtBytes(s.speed) + '/s';
            $('jxmReqRate').textContent = (s.req_rate || 0).toFixed(2) + ' /s';
            $('jxmBytes').textContent = fmtBytes(s.total_bytes);
            $('jxmPages').textContent = s.pages || 0;
            $('jxmFiles').textContent = s.files || 0;
            $('jxmSkipped').textContent = s.skipped || 0;
            $('jxmElapsed').textContent = (!s.running && !s.elapsed) ? '--' : fmtDur(s.elapsed);
            $('jxmIdle').textContent = s.running ? fmtDur(s.idle) : '--';
            $('jxmThread').textContent = s.thread || '—';
            $('jxmMode').textContent = s.mode === 'full' ? '全量' : '增量';
            $('jxSchedPlan').textContent = '当前：' + (s.sched_plan || '未启用');
            $('jxCurTarget').textContent = (s.base_url || '—') + '  →  ' + (s.output_dir || '—');
            $('jxCurItem').textContent = s.error ? ('错误: ' + s.error) : (s.current || '—');
        });
    }

    // ---------- 轮询 ----------
    function tick() {
        if (!document.body.contains($('jxLog'))) {   // 页面已被标签页框架移除
            clearInterval(timer); timer = null; return;
        }
        Promise.all([loadStatus(), loadLogs()]).catch(function () {});
    }

    function startPolling() {
        if (timer) return;
        tick();
        timer = setInterval(tick, 1000);
    }

    document.addEventListener('visibilitychange', function () {
        if (document.hidden) { clearInterval(timer); timer = null; }
        else startPolling();
    });

    // ---------- 任务控制 ----------
    function doStart(mode, btn) {
        btn.disabled = true;
        api('/api/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ mode: mode })
        }).then(function (r) {
            toast(r.msg || r.message || r.error || '启动完成', !r.success);
            tick();
        }).catch(function () {
            toast('启动请求失败', true);
        }).finally(function () {
            // 状态由 next tick 统一驱动按钮可用性，避免网络异常后按钮永久禁用
            tick();
        });
    }

    $('jxBtnStartIncr').addEventListener('click', function () { doStart('incr', this); });
    $('jxBtnStartFull').addEventListener('click', function () { doStart('full', this); });
    $('jxBtnStop').addEventListener('click', function () {
        api('/api/stop', { method: 'POST' }).then(function (r) {
            toast(r.msg || r.error || '已发送停止指令', !r.success);
            tick();
        });
    });
    $('jxBtnClear').addEventListener('click', function () {
        api('/api/logs/clear', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
            .then(function () {
                $('jxLog').innerHTML = '';
                logCount = 0; lastLogId = 0; $('jxLogCount').textContent = '';
            });
    });
    $('jxBtnExport').addEventListener('click', function () {
        window.location.href = API + '/api/logs/export';
    });

    // ---------- 配置 ----------
    function toggleSchedFields() {
        var isDaily = $('jxSchedMode').value === 'daily';
        document.querySelectorAll('.daily-only').forEach(function (el) { el.classList.toggle('hidden', !isDaily); });
        document.querySelectorAll('.interval-only').forEach(function (el) { el.classList.toggle('hidden', isDaily); });
    }

    function fillConfig(cfg) {
        currentCfg = cfg || {};
        document.querySelectorAll('[data-key]').forEach(function (el) {
            var k = el.getAttribute('data-key'), v = cfg[k];
            if (el.type === 'checkbox') el.checked = !!v;
            else if (Array.isArray(v)) el.value = v.join(', ');
            else el.value = (v === undefined || v === null) ? '' : v;
        });
        toggleSchedFields();
    }

    $('jxSchedMode').addEventListener('change', toggleSchedFields);

    function loadConfig() {
        return api('/api/config').then(function (cfg) {
            if (cfg && cfg.success === false) { toast(cfg.error || '配置读取失败', true); return; }
            fillConfig(cfg);
        });
    }

    $('jxBtnReloadCfg').addEventListener('click', function () {
        loadConfig().then(function () { toast('已重新载入已保存的配置'); });
    });

    // 恢复默认：丢弃 instance 下的持久化配置，回到代码内置 DEFAULTS
    $('jxBtnResetCfg').addEventListener('click', function () {
        if (!window.confirm('恢复默认将丢弃已保存的配置（目标地址、下载目录、扩展名等），确定继续？')) {
            return;
        }
        api('/api/config/reset', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: '{}'
        }).then(function (r) {
            if (r.success) {
                fillConfig(r.config);
                toast('已恢复默认配置');
            } else {
                toast(r.error || '恢复默认失败', true);
            }
        }).catch(function () { toast('恢复默认请求失败', true); });
    });

    $('jxBtnSaveCfg').addEventListener('click', function () {
        var payload = {};
        document.querySelectorAll('[data-key]').forEach(function (el) {
            var k = el.getAttribute('data-key');
            payload[k] = el.type === 'checkbox' ? el.checked : el.value;
        });
        api('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        }).then(function (r) {
            if (r.success) {
                fillConfig(r.config);
                var h = $('jxSaveHint');
                h.classList.add('show');
                setTimeout(function () { h.classList.remove('show'); }, 1800);
                toast('配置已保存');
            } else {
                toast(r.error || '保存失败', true);
            }
        }).catch(function () { toast('保存请求失败', true); });
    });

    // ---------- 初始化 ----------
    loadConfig().catch(function () {}).finally(startPolling);
})();
