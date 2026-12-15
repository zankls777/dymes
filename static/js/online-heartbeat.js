/* 全站在线设备心跳：所有页面经 _navbar.html 引入。
 * 设备 ID 存 sessionStorage，同一标签页内稳定；关闭标签页后不再心跳，
 * 服务端超时（60s）自动剔除。心跳失败不影响页面功能。 */
(function () {
    'use strict';
    var KEY = 'bom3_device_id';
    var INTERVAL_MS = 20000;   // 心跳间隔，需小于服务端超时（60s）

    function deviceId() {
        var id = null;
        try { id = sessionStorage.getItem(KEY); } catch (e) {}
        if (!id) {
            id = 'dev-' + Date.now().toString(36) + '-' +
                 Math.random().toString(36).slice(2, 10);
            try { sessionStorage.setItem(KEY, id); } catch (e) {}
        }
        return id;
    }

    function beat() {
        if (document.hidden) return;  // 后台标签页不占位
        var payload = {
            device_id: deviceId(),
            page: location.pathname
        };
        try {
            fetch('/api/online/heartbeat', {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            }).catch(function () {});
        } catch (e) {}
    }

    beat();  // 进入页面立即上报一次
    setInterval(beat, INTERVAL_MS);
    // 从后台切回前台时补报，避免被误判离线
    document.addEventListener('visibilitychange', function () {
        if (!document.hidden) beat();
    });
})();
