/* ============================================================
 * 页面切换性能埋点（全站通用）
 * 背景：本项目是服务端渲染的多页应用，每次切换页面都是整页导航，
 *       浏览器要重新下载并解析 HTML/CSS/JS，是"切换卡一下"的天然来源。
 * 职责：
 *   1) 点击同源链接 / 提交表单时记录起点，并显示顶部进度条给出即时反馈
 *   2) 新页面加载后用 Navigation Timing 计算「点击 → 首字节 / DCL / load」耗时
 *   3) 超过阈值时控制台告警，并通过 sendBeacon 上报 /api/nav-perf
 *   4) 观测首屏长任务（>50ms），定位主线程阻塞来源
 * 约束：脚本用 defer 加载，不阻塞首屏；所有逻辑包在 try/catch 中，
 *       任何异常都不能影响页面本身的功能。
 * ============================================================ */
(function () {
    'use strict';

    var PENDING_KEY = 'appNavPerfPending';   // sessionStorage：本次切换的起点记录
    var PENDING_TTL = 60000;                 // 起点记录有效期（毫秒），超时视为用户放弃跳转
    var SLOW_MS = 800;                       // 慢切换阈值，与后端 NAV_PERF_SLOW_MS 保持一致
    var REPORT_URL = '/api/nav-perf';

    /* ---------- 顶部进度条：纯视觉反馈，不参与布局计算 ---------- */
    function ensureProgressBar() {
        if (document.getElementById('appNavProgress')) { return; }
        try {
            var style = document.createElement('style');
            style.textContent =
                '#appNavProgress{position:fixed;top:0;left:0;height:2px;width:0;' +
                'z-index:2147483000;background:linear-gradient(90deg,#0d6efd,#66b2ff);' +
                'pointer-events:none;transition:width .25s ease-out,opacity .3s ease-out}' +
                '#appNavProgress.is-done{opacity:0}';
            (document.head || document.documentElement).appendChild(style);
            var bar = document.createElement('div');
            bar.id = 'appNavProgress';
            document.body.appendChild(bar);
        } catch (e) { /* 极老浏览器忽略 */ }
    }

    function showBar() {
        ensureProgressBar();
        var bar = document.getElementById('appNavProgress');
        if (!bar) { return; }
        bar.classList.remove('is-done');
        bar.style.width = '0';
        void bar.offsetWidth;          // 强制读一次布局，保证 0 → 40% 的过渡能生效
        bar.style.width = '40%';
    }

    function finishBar() {
        var bar = document.getElementById('appNavProgress');
        if (!bar) { return; }
        bar.style.width = '100%';
        setTimeout(function () {
            bar.classList.add('is-done');
            setTimeout(function () {
                bar.style.width = '0';
                bar.classList.remove('is-done');
            }, 320);
        }, 160);
    }

    function hideBar() {
        var bar = document.getElementById('appNavProgress');
        if (!bar) { return; }
        bar.classList.add('is-done');
        bar.style.width = '0';
    }

    /* ---------- 起点记录 ---------- */
    /* 记录本次切换的起点时间；targetPage 仅用于日志排查 */
    function markStart(targetPage) {
        try {
            sessionStorage.setItem(PENDING_KEY, JSON.stringify({
                t0: Date.now(),
                from: location.pathname + location.search,
                page: targetPage || ''
            }));
        } catch (e) { /* 隐私模式 / 禁用存储时忽略 */ }
        try { showBar(); } catch (e) { /* 忽略 */ }
        /* 兜底：跳转被 JS 取消或长时间无响应时收起进度条，避免一直挂着 */
        setTimeout(hideBar, 15000);
    }

    /* 读取并清除起点记录；过期记录直接丢弃 */
    function readPending() {
        try {
            var raw = sessionStorage.getItem(PENDING_KEY);
            if (!raw) { return null; }
            sessionStorage.removeItem(PENDING_KEY);
            var obj = JSON.parse(raw);
            if (!obj || typeof obj.t0 !== 'number') { return null; }
            if (Date.now() - obj.t0 > PENDING_TTL) { return null; }
            return obj;
        } catch (e) { return null; }
    }

    /* ---------- Navigation Timing（新旧浏览器兼容） ---------- */
    function nowMs() {
        try {
            if (window.performance && typeof performance.now === 'function') { return performance.now(); }
        } catch (e) { /* 继续兜底 */ }
        return 0;
    }

    function navMetrics() {
        var m = { ttfb: 0, dcl: 0, load: 0, server: 0 };
        try {
            var nav = performance.getEntriesByType && performance.getEntriesByType('navigation')[0];
            if (nav && typeof nav.responseStart === 'number' && nav.responseStart > 0) {
                m.ttfb = nav.responseStart;
                m.dcl = nav.domContentLoadedEventEnd || nav.domContentLoadedEventStart || 0;
                /* loadEventEnd 在 load 事件回调内可能还是 0，此时用当前时刻兜底 */
                m.load = nav.loadEventEnd || nowMs() || nav.responseEnd || 0;
                m.server = Math.max(0, (nav.responseStart || 0) - (nav.requestStart || 0));
                return m;
            }
        } catch (e) { /* 走旧 API */ }
        try {
            var t = performance.timing;   // 旧版浏览器（Win7 老 Chrome / IE11）
            if (t && t.navigationStart) {
                m.ttfb = Math.max(0, t.responseStart - t.navigationStart);
                m.dcl = Math.max(0, t.domContentLoadedEventEnd - t.navigationStart);
                m.load = t.loadEventEnd ? (t.loadEventEnd - t.navigationStart) : (Date.now() - t.navigationStart);
                m.server = Math.max(0, t.responseStart - t.requestStart);
            }
        } catch (e) { /* 无法测量则保持 0 */ }
        return m;
    }

    /* 组装上报数据：把「点击」与「本次导航」两条时间线拼起来 */
    function buildReport(pending) {
        var m = navMetrics();
        var elapsed = nowMs();
        /* performance.now() 以「本次导航开始」为零点，反推导航开始的墙钟时间 */
        var navStartWall = elapsed ? (Date.now() - elapsed) : Date.now();
        var preNav = Math.max(0, navStartWall - pending.t0);   // 点击 → 导航开始（卸载旧页 + 排队）
        var total = m.load ? (preNav + m.load) : (Date.now() - pending.t0);
        return {
            page: location.pathname + location.search,
            from: pending.from || '',
            total_ms: Math.round(total),
            ttfb_ms: m.ttfb ? Math.round(preNav + m.ttfb) : 0,
            dcl_ms: m.dcl ? Math.round(preNav + m.dcl) : 0,
            server_ms: Math.round(m.server)
        };
    }

    /* ---------- 上报 ---------- */
    function report(data) {
        if (data.total_ms >= SLOW_MS) {
            try {
                console.warn('[nav-perf] 页面切换偏慢 ' + data.total_ms + 'ms：' +
                    data.from + ' → ' + data.page +
                    '（TTFB ' + data.ttfb_ms + 'ms / DCL ' + data.dcl_ms +
                    'ms / 服务端 ' + data.server_ms + 'ms）');
            } catch (e) { /* 忽略 */ }
        }
        var body = JSON.stringify(data);
        try {
            if (navigator.sendBeacon) {
                navigator.sendBeacon(REPORT_URL, new Blob([body], { type: 'application/json' }));
                return;
            }
        } catch (e) { /* Blob 不可用则走 XHR */ }
        try {
            var xhr = new XMLHttpRequest();
            xhr.open('POST', REPORT_URL, true);
            xhr.setRequestHeader('Content-Type', 'application/json');
            xhr.send(body);
        } catch (e) { /* 上报失败不影响页面 */ }
    }

    /* ---------- 首屏长任务观测 ---------- */
    /* 长任务（>50ms）会阻塞主线程，是渲染层卡顿的直接度量；
       不支持的浏览器（IE11 等无 PerformanceObserver）静默跳过 */
    try {
        if (window.PerformanceObserver) {
            new PerformanceObserver(function (list) {
                list.getEntries().forEach(function (e) {
                    if (e.duration > 50) {
                        console.warn('[nav-perf] 长任务 ' + Math.round(e.duration) + 'ms');
                    }
                });
            }).observe({ entryTypes: ['longtask'] });
        }
    } catch (e) { /* 老浏览器不支持 longtask 则忽略 */ }

    /* ---------- 事件拦截 ---------- */
    /* IE11 无 Element.closest，手写向上查找最近的可跳转链接 */
    function closestAnchor(node) {
        while (node && node.nodeType) {
            if (node.nodeType === 1 && node.tagName === 'A' && node.getAttribute('href')) { return node; }
            node = node.parentNode;
        }
        return null;
    }

    /* 用 anchor 解析同源，避免依赖 URL 构造函数（IE11 不支持） */
    function parseHref(href) {
        try {
            var a = document.createElement('a');
            a.href = href;
            return a;
        } catch (e) { return null; }
    }

    function isSameOrigin(a) {
        return a && a.protocol === location.protocol && a.host === location.host;
    }

    /* 捕获阶段监听：早于 tabbar.js / sidebar.js 的冒泡处理器，
     * 因此能记录到所有「点击后触发整页导航」的起点。 */
    document.addEventListener('click', function (e) {
        if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) { return; }
        var a = closestAnchor(e.target);
        if (!a) { return; }
        if (a.target && a.target !== '_self') { return; }
        if (a.hasAttribute('download')) { return; }
        var href = a.getAttribute('href') || '';
        if (!href || href.charAt(0) === '#' || /^(javascript|mailto|tel):/i.test(href)) { return; }
        var parsed = parseHref(href);
        if (!isSameOrigin(parsed)) { return; }
        /* 同页锚点不触发整页导航，不计入 */
        if (parsed.hash && parsed.pathname === location.pathname && parsed.search === location.search) { return; }
        markStart(parsed.pathname + parsed.search);
    }, true);

    /* 表单提交同样会触发整页导航（GET 筛选、POST 上传后重定向） */
    document.addEventListener('submit', function (e) {
        var form = e.target;
        if (!form || form.tagName !== 'FORM') { return; }
        var method = (form.getAttribute('method') || 'get').toLowerCase();
        if (method !== 'get' && method !== 'post') { return; }
        if (form.target && form.target !== '_self') { return; }
        var action = form.getAttribute('action') || location.pathname;
        if (!isSameOrigin(parseHref(action))) { return; }
        markStart('');
    }, true);

    /* ---------- 新页面收尾：计算并上报 ---------- */
    function onLoaded() {
        var pending = readPending();
        if (!pending) { return; }
        try {
            var data = buildReport(pending);
            finishBar();
            report(data);
        } catch (e) { /* 埋点异常不影响页面 */ }
    }

    if (document.readyState === 'complete') {
        setTimeout(onLoaded, 0);
    } else {
        window.addEventListener('load', function () { setTimeout(onLoaded, 0); }, false);
    }
})();
