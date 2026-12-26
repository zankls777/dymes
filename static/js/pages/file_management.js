/* 从 file_management.html 拆分的页面脚本（自动外移的纯 JS 块） */
    (function(){
        const form = document.getElementById('uploadForm');
        if (!form) return;
        const fileInput = document.getElementById('uploadFilesInput');
        const btn = document.getElementById('uploadSubmitBtn');
        const progressWrap = document.getElementById('upload-progress');
        const bar = document.getElementById('upload-progress-bar');
        const txt = document.getElementById('upload-progress-text');
        const csrf = form.querySelector('input[name="csrf_token"]').value;

        const DB_IS_MYSQL = !!(window.FM_CONFIG && window.FM_CONFIG.dbIsMysql);
        let BATCH_SIZE = 40; // 每批 40 个文件（配合后端每批一次事务提交，减少 fsync 次数）
        let MAX_CONCURRENCY = DB_IS_MYSQL ? 10 : 1; // 提升并发，追求更快（SQLite 单写者保持串行）

        form.addEventListener('submit', async function(e){
            // 所有文件上传都使用AJAX逻辑，以便显示重复文件提示
            const files = fileInput && fileInput.files ? Array.from(fileInput.files) : [];
            if (!files.length) return;
            e.preventDefault();

            btn.disabled = true;
            if (progressWrap) progressWrap.classList.remove('d-none');
            let done = 0;

            const total = files.length;
            const chunks = [];
            for (let i=0; i<files.length; i+=BATCH_SIZE) {
                chunks.push(files.slice(i, i+BATCH_SIZE));
            }

            // 生成本次上传批次ID，并在前端聚合所有文件名，最后统一上报以生成一条日志
            const batchId = `up-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
            const allFilenames = [];

            // 收集所有批次的结果
            let totalSuccess = 0;
            let totalDuplicates = 0;
            let totalFailed = 0;
            let allSuccessFiles = [];
            let allDuplicateFiles = [];
            let allFailedFiles = [];

            async function uploadChunk(chunk, attempt=1){
                const fd = new FormData();
                fd.append('csrf_token', csrf);
                chunk.forEach(f => fd.append('files', f));
                // 聚合本批文件名
                try { chunk.forEach(f => { if (f && f.name) allFilenames.push(f.name); }); } catch (_) {}
                try {
                    const controller = new AbortController();
                    const timeout = setTimeout(() => controller.abort(), 600000); // 600s
                    const response = await fetch(window.location.pathname, { 
                        method: 'POST', 
                        body: fd, 
                        credentials: 'same-origin', 
                        signal: controller.signal, 
                        headers: { 'X-Requested-With': 'XMLHttpRequest' } 
                    });
                    clearTimeout(timeout);
                    
                    // 处理响应结果
                    if (response.ok) {
                        try {
                            const result = await response.json();
                            
                            
                            if (result.success) {
                                totalSuccess += result.success_count || 0;
                                totalDuplicates += result.duplicate_count || 0;
                                totalFailed += result.failed_count || 0;
                                
                                // 收集成功文件信息
                                if (result.success_files && result.success_files.length > 0) {
                                    allSuccessFiles = allSuccessFiles.concat(result.success_files);
                                }
                                
                                // 收集重复文件信息
                                if (result.duplicates && result.duplicates.length > 0) {
                                    allDuplicateFiles = allDuplicateFiles.concat(result.duplicates);
                                }
                                
                                // 收集失败文件信息
                                if (result.failed && result.failed.length > 0) {
                                    allFailedFiles = allFailedFiles.concat(result.failed);
                                }
                            }
                        } catch (e) {
                            // JSON解析失败，忽略
                        }
                    } else {
                        // HTTP 错误响应：计入失败，避免静默丢包
                        totalFailed += chunk.length;
                        try { chunk.forEach(f => { if (f && f.name) allFailedFiles.push(f.name); }); } catch (_) {}
                    }
                } catch (err) { 
                    // 请求异常（超时/网络中断）：计入失败并提示；
                    // 服务器可能仍在处理，页面刷新后可确认最终结果
                    totalFailed += chunk.length;
                    try { chunk.forEach(f => { if (f && f.name) allFailedFiles.push(f.name); }); } catch (_) {}
                    if (txt) txt.textContent = `${done} / ${total}（批次失败，服务器可能仍在处理，请稍后刷新页面确认）`;
                }
                done += chunk.length;
                if (bar) {
                    const pct = Math.round(done*100/total);
                    bar.style.width = pct + '%';
                    bar.setAttribute('aria-valuenow', String(pct));
                }
                if (txt) txt.textContent = `${done} / ${total}`;
            }

            // 并发执行上传，限制最大并发数
            const running = new Set();
            let idx = 0;
            await new Promise(resolve => {
                function launchNext(){
                    while (idx < chunks.length && running.size < MAX_CONCURRENCY){
                        const c = chunks[idx++];
                        const p = uploadChunk(c).finally(() => {
                            running.delete(p);
                            launchNext();
                            if (idx >= chunks.length && running.size === 0) resolve();
                        });
                        running.add(p);
                    }
                }
                launchNext();
            });

            // 全部完成后，调用后端统一生成一条批量上传日志和flash消息
            try {
                const finalizeResp = await fetch(((window.FM_URLS && window.FM_URLS.fileManagement) || '').replace('/file_management','') + '/api/upload_logs/finalize', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': csrf,
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin',
                    body: JSON.stringify({ 
                        batch_id: batchId, 
                        filenames: Array.from(new Set(allFilenames)), 
                        total: total,
                        success_count: totalSuccess,
                        duplicate_count: totalDuplicates,
                        failed_count: totalFailed,
                        success_files: allSuccessFiles,
                        duplicate_files: allDuplicateFiles,
                        failed_files: allFailedFiles
                    })
                });
                // 忽略失败，不阻塞页面刷新
                await finalizeResp.text().catch(()=>{});
            } catch (_) {}

            // 显示上传结果统计
            let resultMessage = '';
            if (totalSuccess > 0) {
                resultMessage += `成功上传 ${totalSuccess} 个文件`;
            }
            if (totalDuplicates > 0) {
                if (resultMessage) resultMessage += '；';
                if (totalDuplicates === 1) {
                    resultMessage += `跳过重复文件：${allDuplicateFiles[0] || '未知文件'}`;
                } else {
                    resultMessage += `跳过重复文件：${allDuplicateFiles[0] || '未知文件'} 等${totalDuplicates}个文件`;
                }
            }
            if (totalFailed > 0) {
                if (resultMessage) resultMessage += '；';
                resultMessage += `上传失败 ${totalFailed} 个文件`;
            }
            
            // 立即刷新页面，让后端处理flash消息在顶部横幅显示
            appRefreshPage();
        });
    })();
        // 显示消息提示函数
        function showMessage(message, type = 'info') {
            // 创建消息元素
            const alertDiv = document.createElement('div');
            alertDiv.className = `alert alert-${type} alert-dismissible fade show position-fixed`;
            alertDiv.style.cssText = 'position: fixed; top: 20px; right: 20px; z-index: 99999; min-width: 300px; max-width: 500px; background-color: #fff; border: 2px solid #ccc; box-shadow: 0 4px 8px rgba(0,0,0,0.3);';
            alertDiv.innerHTML = `
                <strong>${message}</strong>
                <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>
            `;
            
            // 添加到页面
            document.body.appendChild(alertDiv);
            
            // 5秒后自动移除
            setTimeout(() => {
                if (alertDiv.parentNode) {
                    alertDiv.parentNode.removeChild(alertDiv);
                }
            }, 5000);
        }

        // 每页数量变更
        function changePerPage(perPage) {
            const url = new URL(window.location.href);
            url.searchParams.set('per_page', perPage);
            url.searchParams.set('page', 1); // 切换页数后重置到第一页
            // 保持搜索参数
            const searchFilename = document.getElementById('search_filename')?.value?.trim() || '';
            const searchVehicleType = document.getElementById('search_vehicle_type')?.value?.trim() || '';
            const searchEo = document.getElementById('search_eo')?.value?.trim() || '';
            if (searchFilename) url.searchParams.set('search_filename', searchFilename);
            if (searchVehicleType) url.searchParams.set('search_vehicle_type', searchVehicleType);
            if (searchEo) url.searchParams.set('search_eo', searchEo);
            loadSearchResults(url.toString());
        }

        // 加载指定页面
        function loadPage(page) {
            const url = new URL(window.location.href);
            url.searchParams.set('page', page);
            // 保持搜索参数
            const searchFilename = document.getElementById('search_filename')?.value?.trim() || '';
            const searchVehicleType = document.getElementById('search_vehicle_type')?.value?.trim() || '';
            const searchEo = document.getElementById('search_eo')?.value?.trim() || '';
            if (searchFilename) url.searchParams.set('search_filename', searchFilename);
            if (searchVehicleType) url.searchParams.set('search_vehicle_type', searchVehicleType);
            if (searchEo) url.searchParams.set('search_eo', searchEo);
            loadSearchResults(url.toString());
        }

        // 页码跳转
        function jumpToPage() {
            const pageInput = document.getElementById('jump-page');
            const page = parseInt(pageInput.value);
            // 总页数取最新分页信息（AJAX 切换每页条数后同步更新），兜底用模板初始值
            const totalPages = window.currentTotalPages || (window.FM_CONFIG && window.FM_CONFIG.totalPages);

            // 验证输入的页码是否有效
            if (isNaN(page) || page < 1 || page > totalPages) {
                alert(`请输入有效的页码 (1-${totalPages})`);
                pageInput.focus();
                return;
            }

            loadPage(page);
        }

        // 格式化文件大小
        function formatBytes(bytes, decimals = 2) {
            if (bytes === 0) return '0 Bytes';

            const k = 1024;
            const dm = decimals < 0 ? 0 : decimals;
            const sizes = ['Bytes', 'KB', 'MB', 'GB', 'TB'];

            const i = Math.floor(Math.log(bytes) / Math.log(k));

            return parseFloat((bytes / Math.pow(k, i)).toFixed(dm)) + ' ' + sizes[i];
        }

        // 格式化时间
        function formatTime(seconds) {
            const minutes = Math.floor(seconds / 60);
            const remainingSeconds = Math.floor(seconds % 60);
            return `${minutes.toString().padStart(2, '0')}:${remainingSeconds.toString().padStart(2, '0')}`;
        }

        // 清空单个搜索字段
        function clearSearchField(fieldId) {
            const field = document.getElementById(fieldId);
            if (field) {
                field.value = '';
                field.focus(); // 清空后聚焦到该字段
                // 立即执行搜索，更新URL参数
                performSearch();
            }
        }

        // 清空所有搜索字段
        function clearAllSearchFields() {
            // 清空所有字段的值
            document.getElementById('search_filename').value = '';
            document.getElementById('search_vehicle_type').value = '';
            document.getElementById('search_eo').value = '';
            
            // 立即执行搜索，更新URL参数
            performSearch();
        }

        // 执行搜索并更新URL（不刷新页面）
        function performSearch() {
            const searchFilename = document.getElementById('search_filename')?.value?.trim() || '';
            const searchVehicleType = document.getElementById('search_vehicle_type')?.value?.trim() || '';
            const searchEo = document.getElementById('search_eo')?.value?.trim() || '';
            
            // 构建新的URL
            const url = new URL(window.location.href);
            url.pathname = (window.FM_URLS && window.FM_URLS.fileManagement) || '/file_management';
            
            // 清除所有搜索参数
            url.searchParams.delete('search_filename');
            url.searchParams.delete('search_vehicle_type');
            url.searchParams.delete('search_eo');
            url.searchParams.delete('page'); // 重置到第一页
            
            // 只添加非空的搜索参数
            if (searchFilename) {
                url.searchParams.set('search_filename', searchFilename);
            }
            if (searchVehicleType) {
                url.searchParams.set('search_vehicle_type', searchVehicleType);
            }
            if (searchEo) {
                url.searchParams.set('search_eo', searchEo);
            }

            // 筛选条件变化后，之前基于旧筛选结果的选择必须清空，
            // 否则「全选 → 改筛选 → 批量删除」会误删超出当前筛选范围的数据。
            resetCheckboxSelection();
            window.allFilesData = null;
            if (window.isBatchDeleteMode) {
                exitBatchDeleteMode();
            }

            // 使用AJAX加载搜索结果，不刷新页面
            loadSearchResults(url.toString());
        }

        // 使用AJAX加载搜索结果
        function loadSearchResults(url) {
            // 显示加载状态
            showLoadingState();
            
            fetch(url, {
                method: 'GET',
                headers: {
                    'X-Requested-With': 'XMLHttpRequest'
                }
            })
            .then(response => response.text())
            .then(html => {
                // 解析返回的HTML
                const parser = new DOMParser();
                const doc = parser.parseFromString(html, 'text/html');
                
                // 更新文件列表
                const newTableBody = doc.querySelector('tbody');
                const currentTableBody = document.querySelector('tbody');
                if (newTableBody && currentTableBody) {
                    currentTableBody.innerHTML = newTableBody.innerHTML;
                }
                
                // 更新分页信息
                const newPagination = doc.querySelector('.pagination');
                const currentPagination = document.querySelector('.pagination');
                if (newPagination && currentPagination) {
                    currentPagination.innerHTML = newPagination.innerHTML;
                }

                // 更新文件总数与分页记录信息（按 id 精确定位，避免误更新其他 .text-muted 元素）
                const newTotalFiles = doc.getElementById('totalFilesText');
                const currentTotalFiles = document.getElementById('totalFilesText');
                if (newTotalFiles && currentTotalFiles) {
                    currentTotalFiles.textContent = newTotalFiles.textContent;
                }
                const newPageInfo = doc.getElementById('pageInfoText');
                const currentPageInfo = document.getElementById('pageInfoText');
                if (newPageInfo && currentPageInfo) {
                    currentPageInfo.textContent = newPageInfo.textContent;
                    // 同步页码跳转框的上限与当前页（切换每页条数后总页数会变化）
                    const m = newPageInfo.textContent.match(/共\s*(\d+)\s*页/);
                    const cur = newPageInfo.textContent.match(/当前第\s*(\d+)\s*页/);
                    window.currentTotalPages = m ? parseInt(m[1], 10) : 0;
                    window.currentPageNum = cur ? parseInt(cur[1], 10) : 1;
                    const jumpInput = document.getElementById('jump-page');
                    if (jumpInput) {
                        if (window.currentTotalPages) jumpInput.max = window.currentTotalPages;
                        jumpInput.value = window.currentPageNum;
                    }
                }
                
                // 更新URL（不刷新页面）
                window.history.pushState({}, '', url);
                
                // 隐藏加载状态
                hideLoadingState();
                
                // 重新绑定事件
                bindTableEvents();

                // 如果当前处于批量选择状态，恢复复选框列、全选状态与工具条
                if (window.isBatchDeleteMode) {
                    document.querySelectorAll('.checkbox-column').forEach(col => {
                        col.style.display = 'table-cell';
                    });
                    updateSelectAllCheckbox && updateSelectAllCheckbox();
                    updateSelectedCount && updateSelectedCount();
                    updateBatchDeleteButton && updateBatchDeleteButton();
                    updateBatchToolbar && updateBatchToolbar();
                }
            })
            .catch(error => {
                console.error('搜索失败:', error);
                hideLoadingState();
                alert('搜索失败，请重试');
            });
        }

        // 显示加载状态
        function showLoadingState() {
            const tbody = document.querySelector('tbody');
            if (tbody) {
                tbody.innerHTML = `
                    <tr>
                        <td colspan="6" class="text-center py-5">
                            <div class="spinner-border text-primary" role="status">
                                <span class="visually-hidden">搜索中...</span>
                            </div>
                            <p class="mt-2 mb-0">正在搜索...</p>
                        </td>
                    </tr>
                `;
            }
        }

        // 隐藏加载状态
        function hideLoadingState() {
            // 加载状态会在loadSearchResults中自动替换
        }

        // 重新绑定表格事件
        function bindTableEvents() {
            // 重新绑定下载按钮事件
            document.querySelectorAll('.download-btn').forEach(btn => {
                btn.addEventListener('click', function() {
                    const filename = this.getAttribute('data-filename');
                    const filesize = this.getAttribute('data-filesize');

                    // 更新模态框内容
                    document.getElementById('download-filename').textContent = filename;
                    document.getElementById('download-filesize').textContent =
                        formatBytes(parseInt(filesize));

                    // 重置下载进度
                    document.getElementById('download-progress-container').classList.add('d-none');
                    document.getElementById('download-progress-bar').style.width = '0%';
                    document.getElementById('download-progress-bar').setAttribute('aria-valuenow', '0');
                    document.getElementById('download-progress-text').textContent = '准备下载...';
                    document.getElementById('download-speed-text').textContent = '0 KB/s';
                    document.getElementById('download-eta-text').textContent = '--:--';
                });
            });

            // 重新绑定删除按钮事件
            document.querySelectorAll('.delete-btn').forEach(btn => {
                btn.addEventListener('click', function() {
                    const fileid = this.getAttribute('data-fileid');
                    const filename = this.getAttribute('data-filename');
                    const filetype = this.getAttribute('data-filetype');

                    // 更新模态框内容
                    document.getElementById('delete-filename').textContent = filename;
                    document.getElementById('delete-filetype').textContent = filetype;

                    // 设置删除按钮的data-fileid属性
                    document.getElementById('confirm-delete').setAttribute('data-fileid', fileid);
                });
            });

            // 重新绑定冻结按钮事件
            document.querySelectorAll('.freeze-btn').forEach(btn => {
                btn.addEventListener('click', function() {
                    const fileid = this.getAttribute('data-fileid');
                    const filename = this.getAttribute('data-filename');
                    
                    document.getElementById('freeze-filename').textContent = filename;
                    document.getElementById('confirm-freeze').setAttribute('data-fileid', fileid);
                    document.getElementById('freeze-reason').value = '';
                });
            });

            // 重新绑定解冻按钮事件
            document.querySelectorAll('.thaw-btn').forEach(btn => {
                btn.addEventListener('click', function() {
                    const fileid = this.getAttribute('data-fileid');
                    const filename = this.getAttribute('data-filename');
                    
                    document.getElementById('thaw-filename').textContent = filename;
                    document.getElementById('confirm-thaw').setAttribute('data-fileid', fileid);
                    document.getElementById('thaw-file-info').classList.add('d-none');
                    document.getElementById('thaw-reason').textContent = '';
                    document.getElementById('thaw-time').textContent = '';
                });
            });

        }



        // 页面加载时初始化
        document.addEventListener('DOMContentLoaded', function() {
            console.log('DOMContentLoaded 事件触发');
            
            // 为Flash消息添加自动关闭功能
            const flashMessages = document.querySelectorAll('[id^="flash-message-"]');
            flashMessages.forEach(message => {
                setTimeout(() => {
                    if (message.parentNode) {
                        message.parentNode.removeChild(message);
                    }
                }, 3000); // 3秒后自动关闭
            });
            
            // 初始化批量删除模式标志
            window.isBatchDeleteMode = false;
            
            // 初始化批量删除按钮模式
            const batchDeleteBtn = document.getElementById('batchDeleteBtn');
            console.log('初始化批量删除按钮:', batchDeleteBtn);
            if (batchDeleteBtn) {
                batchDeleteBtn.setAttribute('data-mode', 'enter');
                console.log('批量删除按钮模式设置为: enter');
            } else {
                console.error('批量删除按钮未找到！');
            }
            
            // 批量删除按钮事件
            if (batchDeleteBtn) {
                console.log('批量删除按钮已找到，绑定事件');
                batchDeleteBtn.addEventListener('click', function() {
                    console.log('批量删除按钮被点击');
                    const mode = this.getAttribute('data-mode');
                    console.log('当前模式:', mode);
                    if (mode === 'execute') {
                        executeBatchDelete();
                    } else {
                        enterBatchDeleteMode();
                    }
                });
            } else {
                console.error('批量删除按钮未找到');
            }

            // 全选按钮事件：作为唯一入口，点击后进入选择状态并选中所有文件
            const selectAllBtn = document.getElementById('selectAllBtn');
            if (selectAllBtn) {
                selectAllBtn.addEventListener('click', function() {
                    const hasGlobalSelection = window.globalSelectionIds &&
                                             Array.isArray(window.globalSelectionIds) &&
                                             window.globalSelectionIds.length > 0;

                    if (hasGlobalSelection) {
                        // 已全选时点击则取消全选并退出选择状态
                        exitBatchDeleteMode();
                    } else {
                        // 首次点击显示复选框并加载所有文件ID，完成全局全选
                        enterBatchDeleteMode();
                        selectAllData();
                    }
                });
            }

            // 注意：全选复选框的主要事件监听器已在下面定义，这里不需要重复定义

            // 取消批量删除按钮事件
            const cancelBatchDeleteBtn = document.getElementById('cancelBatchDeleteBtn');
            if (cancelBatchDeleteBtn) {
                cancelBatchDeleteBtn.addEventListener('click', function() {
                    exitBatchDeleteMode();
                });
            }

            // 单个复选框事件
            document.addEventListener('change', function(e) {
                if (e.target.classList.contains('file-checkbox')) {
                    const checkbox = e.target;
                    const isChecked = checkbox.checked;
                    const fileId = checkbox.value;
                    
                    // 确保全局选择数组存在
                    if (!window.globalSelectionIds || !Array.isArray(window.globalSelectionIds)) {
                        window.globalSelectionIds = [];
                    }
                    
                    if (isChecked) {
                        // 如果复选框被选中，确保该ID在全局选择中
                        if (!window.globalSelectionIds.includes(fileId)) {
                            window.globalSelectionIds.push(fileId);
                        }
                    } else {
                        // 如果复选框被取消，从全局选择中移除该ID
                        const index = window.globalSelectionIds.indexOf(fileId);
                        if (index > -1) {
                            window.globalSelectionIds.splice(index, 1);
                        }
                    }
                    
                    // 如果全局选择为空，重置为空数组
                    if (window.globalSelectionIds.length === 0) {
                        window.globalSelectionIds = [];
                    }
                    
                    updateSelectedCount();
                    updateBatchDeleteButton();
                    updateSelectAllCheckbox();
                    updateBatchToolbar();
                }
            });

            // 为所有搜索输入框添加实时监听
            const searchFields = ['search_filename', 'search_vehicle_type', 'search_eo'];
            let searchTimeout;
            
            searchFields.forEach(fieldId => {
                const field = document.getElementById(fieldId);
                if (field) {
                    // 监听输入变化
                    field.addEventListener('input', function() {
                        // 清除之前的定时器
                        clearTimeout(searchTimeout);
                        
                        // 设置新的定时器，延迟500ms执行搜索（防抖）
                        searchTimeout = setTimeout(() => {
                            performSearch();
                        }, 500);
                    });
                    
                    // 监听回车键
                    field.addEventListener('keypress', function(e) {
                        if (e.key === 'Enter') {
                            clearTimeout(searchTimeout);
                            performSearch();
                        }
                    });
                }
            });

            // 下载按钮事件处理
            document.querySelectorAll('.download-btn').forEach(btn => {
                btn.addEventListener('click', function() {
                    const filename = this.getAttribute('data-filename');
                    const filesize = this.getAttribute('data-filesize');

                    // 更新模态框内容
                    document.getElementById('download-filename').textContent = filename;
                    document.getElementById('download-filesize').textContent =
                        formatBytes(parseInt(filesize));

                    // 重置下载进度
                    document.getElementById('download-progress-container').classList.add('d-none');
                    document.getElementById('download-progress-bar').style.width = '0%';
                    document.getElementById('download-progress-bar').setAttribute('aria-valuenow', '0');
                    document.getElementById('download-progress-text').textContent = '准备下载...';
                    document.getElementById('download-speed-text').textContent = '0 KB/s';
                    document.getElementById('download-eta-text').textContent = '--:--';
                });
            });

            // 删除按钮事件处理
            document.querySelectorAll('.delete-btn').forEach(btn => {
                btn.addEventListener('click', function() {
                    const fileid = this.getAttribute('data-fileid');
                    const filename = this.getAttribute('data-filename');
                    const filetype = this.getAttribute('data-filetype');

                    // 更新模态框内容
                    document.getElementById('delete-filename').textContent = filename;
                    document.getElementById('delete-filetype').textContent = filetype;

                    // 设置删除按钮的data-fileid属性
                    document.getElementById('confirm-delete').setAttribute('data-fileid', fileid);
                });
            });

// 确认下载 - 使用Fetch API实现真实进度
document.getElementById('confirm-download').addEventListener('click', async function() {
    const filename = document.getElementById('download-filename').textContent;
    const filesize = document.getElementById('download-filesize').textContent;

    // 显示下载进度
    document.getElementById('download-progress-container').classList.remove('d-none');
    document.getElementById('download-progress-text').textContent = '正在连接服务器...';

    // 禁用确认按钮
    this.disabled = true;
    this.innerHTML = '<i class="fa fa-spinner fa-spin me-1"></i> 下载中...';

    try {
        // 发送请求
        const response = await fetch(`${(window.FM_URLS && window.FM_URLS.downloadFile) || ''}${filename}`);

        if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
        }

        // 获取文件大小
        const contentLength = response.headers.get('Content-Length');
        const total = parseInt(contentLength, 10);
        let loaded = 0;

        // 创建读取器
        const reader = response.body.getReader();
        const decoder = new TextDecoder('utf-8');
        let chunks = [];

        // 记录开始时间，用于计算下载速度
        const startTime = performance.now();

        // 读取数据
        while (true) {
            const { done, value } = await reader.read();

            if (done) {
                break;
            }

            // 累加已下载大小
            loaded += value.byteLength;
            chunks.push(value);

            // 计算下载进度
            const percentComplete = Math.round((loaded / total) * 100);

            // 计算下载速度 (KB/s)
            const elapsedTime = (performance.now() - startTime) / 1000; // 秒
            const speed = elapsedTime > 0 ? (loaded / 1024) / elapsedTime : 0;

            // 计算预计剩余时间
            const remainingBytes = total - loaded;
            const eta = speed > 0 ? remainingBytes / (speed * 1024) : 0;

            // 更新进度UI
            document.getElementById('download-progress-bar').style.width = `${percentComplete}%`;
            document.getElementById('download-progress-bar').setAttribute('aria-valuenow', percentComplete);
            document.getElementById('download-progress-text').textContent = `下载中: ${percentComplete}%`;
            document.getElementById('download-speed-text').textContent = `${speed.toFixed(1)} KB/s`;
            document.getElementById('download-eta-text').textContent = formatTime(eta);
        }

        // 合并所有块
        const blob = new Blob(chunks);

        // 创建下载链接
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();

        // 更新进度UI为完成状态
        document.getElementById('download-progress-text').textContent = '下载完成！';
        document.getElementById('download-speed-text').textContent = '完成';
        document.getElementById('download-eta-text').textContent = '00:00';

        // 清理并关闭模态框
        setTimeout(() => {
            document.body.removeChild(a);
            URL.revokeObjectURL(url);

            // 使用更可靠的方式关闭模态框
            const modalElement = document.getElementById('downloadModal');
            const modalInstance = bootstrap.Modal.getInstance(modalElement);

            if (modalInstance) {
                modalInstance.hide();
            } else {
                // 如果实例不存在，则直接操作DOM
                modalElement.classList.remove('show');
                modalElement.setAttribute('aria-hidden', 'true');
                modalElement.setAttribute('style', 'display: none');
                document.body.classList.remove('modal-open');
                const modalBackdrop = document.querySelector('.modal-backdrop');
                if (modalBackdrop) {
                    document.body.removeChild(modalBackdrop);
                }
            }

            // 恢复按钮状态
            this.disabled = false;
            this.innerHTML = '<i class="fa fa-download me-1"></i> 确认下载';

            // 重置进度条
            setTimeout(() => {
                document.getElementById('download-progress-container').classList.add('d-none');
                document.getElementById('download-progress-bar').style.width = '0%';
                document.getElementById('download-progress-bar').setAttribute('aria-valuenow', '0');
            }, 500);

        }, 1000); // 延长时间确保用户能看到完成状态

    } catch (error) {
        console.error('下载错误:', error);
        document.getElementById('download-progress-text').textContent = '下载失败';
        alert(`下载失败: ${error.message}`);

        // 恢复按钮状态
        this.disabled = false;
        this.innerHTML = '<i class="fa fa-download me-1"></i> 确认下载';
    }
});

            // 确认删除单个文件
            document.getElementById('confirm-delete').addEventListener('click', function() {
                const fileid = this.getAttribute('data-fileid');

                // 禁用删除按钮
                this.disabled = true;
                this.innerHTML = '<i class="fa fa-spinner fa-spin me-1"></i> 删除中...';

                // 保持模态打开，显示删除中状态并禁用取消
                const singleModalEl = document.getElementById('deleteModal');
                const singleModalInstance = bootstrap.Modal.getInstance(singleModalEl);
                const singleCancelBtn = singleModalEl.querySelector('.modal-footer .btn-secondary');
                if (singleCancelBtn) {
                    singleCancelBtn.disabled = true;
                    singleCancelBtn.style.display = 'none';
                }
                let singleStatusEl = singleModalEl.querySelector('#single-delete-status');
                if (!singleStatusEl) {
                    singleStatusEl = document.createElement('div');
                    singleStatusEl.id = 'single-delete-status';
                    singleStatusEl.className = 'mt-2 text-danger d-flex align-items-center';
                    singleStatusEl.innerHTML = '<span class="loader" style="display:inline-block"></span><span class="ms-2">正在删除，请稍候...</span>';
                    singleModalEl.querySelector('.modal-body').appendChild(singleStatusEl);
                } else {
                    singleStatusEl.style.display = 'block';
                    singleStatusEl.innerHTML = '<span class="loader" style="display:inline-block"></span><span class="ms-2">正在删除，请稍候...</span>';
                }

                // 发送删除请求（使用 POST，并携带会话凭证）
                fetch(((window.FM_URLS && window.FM_URLS.deleteFile) || '').replace('0', fileid), {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-Requested-With': 'XMLHttpRequest',
                        'X-CSRFToken': window.FM_CSRF
                    },
                    credentials: 'same-origin',
                    body: JSON.stringify({})
                })
                .then(response => {
                    if (response.ok) {
                        // 删除成功，显示成功消息
                        showMessage('文件删除成功', 'success');
                        if (singleStatusEl) {
                            singleStatusEl.style.display = 'block';
                            singleStatusEl.innerHTML = '<span class="text-success"><i class="fa fa-check me-1"></i> 删除完成</span>';
                        }
                        // 成功后保持隐藏取消按钮
                        if (singleCancelBtn) {
                            singleCancelBtn.disabled = false;
                            singleCancelBtn.style.display = 'none';
                        }
                        // 将按钮改为“完成”，点击后关闭并刷新
                        this.disabled = false;
                        this.innerHTML = '<i class="fa fa-check me-1"></i> 完成';
                        const selfBtn = this;
                        selfBtn.onclick = function() {
                            if (singleModalInstance) singleModalInstance.hide();
                            appRefreshPage();
                        };
                    } else {
                        return response.json().catch(() => null).then(errData => {
                            let msg = '删除失败';
                            if (errData && errData.message) {
                                msg = errData.message;
                                if (errData.code === 'FROZEN_FILE' && errData.frozen_files && errData.frozen_files.length) {
                                    msg += '：' + errData.frozen_files.join('、');
                                }
                            }
                            throw new Error(msg);
                        });
                    }
                })
                .catch(error => {
                    alert(`删除失败: ${error.message}`);
                    // 重新启用删除按钮...
                    if (singleStatusEl) {
                        singleStatusEl.style.display = 'block';
                        singleStatusEl.innerHTML = `<span class=\"text-danger\"><i class=\"fa fa-exclamation-circle me-1\"></i> 删除失败：${error.message}</span>`;
                    }
                    if (singleCancelBtn) {
                        singleCancelBtn.disabled = false;
                        singleCancelBtn.style.display = '';
                    }
                    this.disabled = false;
                    this.innerHTML = '<i class="fa fa-trash me-1"></i> 确认删除';
                });
            });

            // 文件选择逻辑
            const selectAllCheckbox = document.getElementById('selectAllCheckbox');
            const selectedCount = document.getElementById('selected-count');
            const batchDeleteInfo = document.getElementById('batch-delete-info');
            const cancelBatchBtn = document.getElementById('cancel-batch');
            const batchDeleteModal = new bootstrap.Modal(document.getElementById('batchDeleteModal'));

            // 更新选择状态
            function updateSelectionState() {
                const checkedCount = document.querySelectorAll('.file-checkbox:checked').length;
                if (selectedCount) selectedCount.textContent = checkedCount;

                // 更新批量删除按钮状态
                batchDeleteBtn.disabled = checkedCount === 0;

                // 更新全选复选框状态
                const allBoxes = document.querySelectorAll('.file-checkbox');
                if (allBoxes.length > 0 && selectAllCheckbox) {
                    selectAllCheckbox.checked = checkedCount === allBoxes.length;
                    selectAllCheckbox.indeterminate = checkedCount > 0 && checkedCount < allBoxes.length;
                }

                // 显示/隐藏批量删除信息
                if (checkedCount > 0) {
                    batchDeleteInfo.style.display = 'block';
                } else {
                    batchDeleteInfo.style.display = 'none';
                }
                updateBatchToolbar();
            }

            // 全选复选框事件
            if (selectAllCheckbox) selectAllCheckbox.addEventListener('change', function() {
                const isChecked = this.checked;
                
                // 清除全局选择状态，因为用户手动操作本页全选复选框
                window.globalSelectionIds = [];
                
                // 更新当前页面的所有复选框
                document.querySelectorAll('.file-checkbox').forEach(checkbox => {
                    checkbox.checked = isChecked;
                    const row = checkbox.closest('tr');
                    if (isChecked) {
                        row.classList.add('selected-row');
                    } else {
                        row.classList.remove('selected-row');
                    }
                });
                
                updateSelectionState();
                updateSelectedCount();
                updateBatchDeleteButton();
                updateBatchToolbar();
            });

            // 取消批量选择
            if (cancelBatchBtn) cancelBatchBtn.addEventListener('click', function() {
                document.querySelectorAll('.file-checkbox').forEach(checkbox => {
                    checkbox.checked = false;
                    checkbox.closest('tr').classList.remove('selected-row');
                });
                clearAllSelection();
                exitBatchDeleteMode();
            });

            // 注意：批量删除按钮的主要事件监听器已在上面定义，这里不需要重复定义

            // 确认批量删除 - 优化错误处理和CSRF获取
            document.getElementById('confirm-batch-delete').addEventListener('click', function() {
                const fileIdsAttr = this.getAttribute('data-fileids');

                // 验证文件ID是否存在
                if (!fileIdsAttr || fileIdsAttr.trim() === '') {
                    alert('没有选择要删除的文件');
                    this.disabled = false;
                    this.innerHTML = '<i class="fa fa-trash me-1"></i> 确认删除';
                    return;
                }

                const fileIds = fileIdsAttr.split(',');

                // 保持模态框打开并显示“删除中”状态
                const modalElement = document.getElementById('batchDeleteModal');
                const modalInstance = bootstrap.Modal.getInstance(modalElement);
                // 禁用取消按钮，防止中途关闭
                const cancelBtn = modalElement.querySelector('.modal-footer .btn-secondary');
                if (cancelBtn) {
                    cancelBtn.disabled = true;
                    cancelBtn.style.display = 'none';
                }

                // 禁用删除按钮
                this.disabled = true;
                this.innerHTML = '<i class="fa fa-spinner fa-spin me-1"></i> 删除中...';
                // 在模态框内显示进度提示
                let statusEl = modalElement.querySelector('#batch-delete-status');
                if (!statusEl) {
                    statusEl = document.createElement('div');
                    statusEl.id = 'batch-delete-status';
                    statusEl.className = 'mt-2 text-danger d-flex align-items-center';
                    statusEl.innerHTML = '<span class="loader" style="display:inline-block"></span><span class="ms-2">正在删除，请稍候...</span>';
                    modalElement.querySelector('.modal-body').appendChild(statusEl);
                } else {
                    statusEl.style.display = 'block';
                    statusEl.innerHTML = '<span class="loader" style="display:inline-block"></span><span class="ms-2">正在删除，请稍候...</span>';
                }
                
                // 显示删除进度提示（页面右上角）
                showMessage(`正在删除 ${fileIds.length} 个文件，请稍候...`, 'info');

                // 获取CSRF令牌 - 优化获取逻辑
                const csrfToken = document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') ||
                                  document.querySelector('input[name="csrf_token"]')?.value ||
                                  document.cookie.split('; ').find(row => row.startsWith('csrf_token='))?.split('=')[1] ||
                                  '';

                // 检查CSRF令牌是否存在
                if (!csrfToken) {
                    alert('无法获取CSRF令牌，请刷新页面后重试');
                    this.disabled = false;
                    this.innerHTML = '<i class="fa fa-trash me-1"></i> 确认删除';
                    return;
                }

                // 发送批量删除请求
                fetch((window.FM_URLS && window.FM_URLS.batchDeleteFiles) || '', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': csrfToken
                    },
                    credentials: 'same-origin',
                    body: JSON.stringify({
                        file_ids: fileIds
                    })
                })
                .then(async response => {
                    if (!response.ok) {
                        let msg = `服务器返回错误: ${response.status}`;
                        try {
                            const errData = await response.json();
                            if (errData && errData.message) {
                                msg = errData.message;
                                if (errData.code === 'FROZEN_FILE' && errData.frozen_files && errData.frozen_files.length) {
                                    const names = errData.frozen_files.slice(0, 5).join('、');
                                    msg += '：' + names + (errData.frozen_files.length > 5 ? ` 等 ${errData.frozen_files.length} 个文件` : '');
                                }
                            }
                        } catch (e) {}
                        throw new Error(msg);
                    }
                    return response.json();
                })
                .then(data => {
                    console.log('响应数据:', data);
                    const info = (data && typeof data === 'object')
                        ? `删除成功：${data.deleted_count || 0} 个文件`
                        : '删除完成';
                    // 立即更新页面：移除被删除的行
                    try {
                        (fileIds || []).forEach(id => {
                            const row = document.querySelector(`tr[data-fileid="${id}"]`);
                            if (row && row.parentNode) {
                                row.parentNode.removeChild(row);
                            }
                        });
                        // 隐藏顶部批量删除提示区域
                        const batchDeleteInfo = document.getElementById('batch-delete-info');
                        if (batchDeleteInfo) batchDeleteInfo.style.display = 'none';
                        const selectAllCheckboxReset = document.getElementById('selectAllCheckbox');
                        if (selectAllCheckboxReset) selectAllCheckboxReset.checked = false;
                        // 显示成功消息
                        showMessage(info, 'success');
                        // 在模态内显示完成状态，不自动关闭
                        if (statusEl) {
                            statusEl.style.display = 'block';
                            statusEl.innerHTML = '<span class="text-success"><i class="fa fa-check me-1"></i> 批量删除完成</span>';
                        }
                        // 成功后保持隐藏取消按钮
                        if (cancelBtn) {
                            cancelBtn.disabled = false;
                            cancelBtn.style.display = 'none';
                        }
                        
                        // 清除之前的进度提示
                        const progressMessages = document.querySelectorAll('.alert-info');
                        progressMessages.forEach(msg => {
                            if (msg.textContent.includes('正在删除') && msg.parentNode) {
                                msg.parentNode.removeChild(msg);
                            }
                        });
                        
                        // 将按钮改为“完成”，点击后关闭并刷新
                        this.disabled = false;
                        this.innerHTML = '<i class="fa fa-check me-1"></i> 完成';
                        const selfBtn = this;
                        selfBtn.onclick = function() {
                            if (modalInstance) modalInstance.hide();
                            appRefreshPage();
                        };
                        

                    } catch (e) {
                        console.warn('更新页面显示失败：', e);
                        // 出现异常也尽量恢复按钮状态
                        this.disabled = false;
                        this.innerHTML = '<i class="fa fa-trash me-1"></i> 确认删除';
                    }
                })
                .catch(error => {
                    console.error('删除过程中发生错误:', error);
                    
                    // 清除进度提示
                    const progressMessages = document.querySelectorAll('.alert-info');
                    progressMessages.forEach(msg => {
                        if (msg.textContent.includes('正在删除') && msg.parentNode) {
                            msg.parentNode.removeChild(msg);
                        }
                    });
                    
                    // 显示错误消息
                    showMessage(`批量删除失败: ${error.message}`, 'danger');
                    // 恢复模态内状态
                    if (statusEl) {
                        statusEl.style.display = 'block';
                        statusEl.innerHTML = `<span class="text-danger"><i class="fa fa-exclamation-circle me-1"></i> 删除失败：${error.message}</span>`;
                    }
                    if (cancelBtn) {
                        cancelBtn.disabled = false;
                        cancelBtn.style.display = '';
                    }
                    
                    this.disabled = false;
                    this.innerHTML = '<i class="fa fa-trash me-1"></i> 确认删除';
                });
            });


            // 下载文件清单明细
            const downloadFileListBtn = document.getElementById('download-file-list');
            if (downloadFileListBtn) {
                downloadFileListBtn.addEventListener('click', async function() {
                    try {
                        // 防抖并给出loading态
                        downloadFileListBtn.disabled = true;
                        downloadFileListBtn.innerHTML = '<i class="fa fa-spinner fa-spin me-1"></i> 生成中...';

                        const resp = await fetch((window.FM_URLS && window.FM_URLS.fileListDownload) || '', {
                            method: 'POST',
                            headers: {
                                'X-CSRFToken': window.FM_CSRF,
                                'Content-Type': 'application/json'
                            },
                            body: JSON.stringify({})
                        });

                        if (!resp.ok) {
                            const err = await resp.json().catch(() => ({}));
                            throw new Error(err.error || `HTTP ${resp.status}`);
                        }

                        const blob = await resp.blob();
                        const url = window.URL.createObjectURL(blob);
                        const a = document.createElement('a');
                        a.href = url;
                        a.download = `file_list_${new Date().toISOString().slice(0,19).replace(/[:T]/g,'-')}.xlsx`;
                        document.body.appendChild(a);
                        a.click();
                        document.body.removeChild(a);
                        window.URL.revokeObjectURL(url);
                    } catch (e) {
                        alert('下载文件清单失败：' + e.message);
                    } finally {
                        downloadFileListBtn.disabled = false;
                        downloadFileListBtn.innerHTML = '<i class="fa fa-list me-1"></i> 下载文件清单明细';
                    }
                });
            }

            // 权限检查 - 在页面加载时隐藏没有权限的按钮
            // 检查用户是否有批量删除权限
            fetch((window.FM_URLS && window.FM_URLS.getUserPermissions) || '', { credentials: 'same-origin' })
                .then(response => response.json())
                .then(data => {
                    const permissions = data.permissions || [];
                    // 如果是管理员，默认有所有权限；否则检查具体权限
                    const isAdmin = !!(window.FM_CONFIG && window.FM_CONFIG.isAdmin);
                    const hasBatchDeletePermission = isAdmin || permissions.includes('can_batch_delete');
                    const hasDeletePermission = isAdmin || permissions.includes('can_file_management_delete');

                    // 显示/隐藏批量操作按钮（由工具条控制整体显隐，按钮自身控制权限）
                    if (batchDeleteBtn) {
                        batchDeleteBtn.style.display = hasBatchDeletePermission ? 'inline-block' : 'none';
                    }
                    const batchFreezeBtn = document.getElementById('batchFreezeBtn');
                    const batchThawBtn = document.getElementById('batchThawBtn');
                    const hasFreezePermission = isAdmin || permissions.includes('can_file_management_freeze');
                    if (batchFreezeBtn) batchFreezeBtn.style.display = hasFreezePermission ? 'inline-block' : 'none';
                    if (batchThawBtn) batchThawBtn.style.display = hasFreezePermission ? 'inline-block' : 'none';
                    // 显示/隐藏按文件名批量删除按钮
                    const batchDeleteByFilenameBtn = document.getElementById('batchDeleteByFilenameBtn');
                    if (batchDeleteByFilenameBtn) {
                        batchDeleteByFilenameBtn.style.display = (hasBatchDeletePermission || hasDeletePermission) ? 'inline-block' : 'none';
                    }
                    // 显示/隐藏全选按钮
                    const selectAllBtn = document.getElementById('selectAllBtn');
                    if (selectAllBtn) {
                        selectAllBtn.style.display = hasBatchDeletePermission ? 'inline-block' : 'none';
                    }
                    // 取消按钮、批量删除/冻结/解冻按钮均由批量操作工具条统一控制显隐
                    
                    // 批量冻结/解冻权限仅用于单个文件按钮
                    
                    // 显示/隐藏单个删除按钮（如果有删除权限）
                    document.querySelectorAll('.delete-btn').forEach(btn => {
                        btn.style.display = hasDeletePermission ? 'inline-block' : 'none';
                    });
                    
                    // 显示/隐藏单个冻结按钮（如果有冻结权限）
                    if (hasFreezePermission) {
                        document.querySelectorAll('.freeze-btn').forEach(btn => {
                            btn.style.display = 'inline-block';
                        });
                        document.querySelectorAll('.thaw-btn').forEach(btn => {
                            btn.style.display = 'inline-block';
                        });
                    }
                })
                .catch(error => {
                    console.error('获取用户权限失败:', error);
                    // 如果获取权限失败，对于管理员用户，默认显示所有按钮
                    const isAdmin = !!(window.FM_CONFIG && window.FM_CONFIG.isAdmin);
                    if (isAdmin) {
                        if (batchDeleteBtn) batchDeleteBtn.style.display = 'inline-block';
                        const batchDeleteByFilenameBtn = document.getElementById('batchDeleteByFilenameBtn');
                        if (batchDeleteByFilenameBtn) batchDeleteByFilenameBtn.style.display = 'inline-block';
                        const selectAllBtn = document.getElementById('selectAllBtn');
                        if (selectAllBtn) selectAllBtn.style.display = 'inline-block';
                    }
                });
            
            // 按文件名批量删除功能
            const confirmBatchDeleteByFilename = document.getElementById('confirm-batch-delete-by-filename');
            if (confirmBatchDeleteByFilename) {
                confirmBatchDeleteByFilename.addEventListener('click', function() {
                    const filenamesTextarea = document.getElementById('batch-filenames');
                    const filenamesInput = filenamesTextarea.value.trim();
                    
                    if (!filenamesInput) {
                        alert('请输入要删除的文件名');
                        return;
                    }
                    
                    // 解析输入的文件名
                    const filenames = filenamesInput.split('\n')
                        .map(filename => filename.trim())
                        .filter(filename => filename !== '');
                    
                    if (filenames.length === 0) {
                        alert('请输入有效的文件名');
                        return;
                    }
                    
                    // 禁用删除按钮
                    this.disabled = true;
                    this.innerHTML = '<i class="fa fa-spinner fa-spin me-1"></i> 删除中...';
                    
                    // 保持模态打开，显示删除中状态并禁用取消
                    const modalEl = document.getElementById('batchDeleteByFilenameModal');
                    const modalInstance = bootstrap.Modal.getInstance(modalEl);
                    const cancelBtn = modalEl.querySelector('.modal-footer .btn-secondary');
                    if (cancelBtn) {
                        cancelBtn.disabled = true;
                        cancelBtn.style.display = 'none';
                    }
                    
                    let statusEl = modalEl.querySelector('#batch-delete-by-filename-status');
                    if (!statusEl) {
                        statusEl = document.createElement('div');
                        statusEl.id = 'batch-delete-by-filename-status';
                        statusEl.className = 'mt-2 text-danger d-flex align-items-center';
                        statusEl.innerHTML = '<span class="loader" style="display:inline-block"></span><span class="ms-2">正在删除，请稍候...</span>';
                        modalEl.querySelector('.modal-body').appendChild(statusEl);
                    } else {
                        statusEl.style.display = 'block';
                        statusEl.innerHTML = '<span class="loader" style="display:inline-block"></span><span class="ms-2">正在删除，请稍候...</span>';
                    }
                    
                    // 获取CSRF令牌
                    const csrfToken = document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') ||
                                      document.querySelector('input[name="csrf_token"]')?.value ||
                                      document.cookie.split('; ').find(row => row.startsWith('csrf_token='))?.split('=')[1] ||
                                      '';
                    
                    // 检查CSRF令牌是否存在
                    if (!csrfToken) {
                        alert('无法获取CSRF令牌，请刷新页面后重试');
                        this.disabled = false;
                        this.innerHTML = '<i class="fa fa-trash me-1"></i> 确认删除';
                        return;
                    }
                    
                    // 发送批量删除请求
                    fetch((window.FM_URLS && window.FM_URLS.batchDeleteFilesByFilename) || '', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'X-CSRFToken': csrfToken
                        },
                        credentials: 'same-origin',
                        body: JSON.stringify({
                            filenames: filenames
                        })
                    })
                    .then(async response => {
                        if (!response.ok) {
                            let msg = `服务器返回错误: ${response.status}`;
                            try {
                                const errData = await response.json();
                                if (errData && errData.message) {
                                    msg = errData.message;
                                    if (errData.code === 'FROZEN_FILE' && errData.frozen_files && errData.frozen_files.length) {
                                        const names = errData.frozen_files.slice(0, 5).join('、');
                                        msg += '：' + names + (errData.frozen_files.length > 5 ? ` 等 ${errData.frozen_files.length} 个文件` : '');
                                    }
                                }
                            } catch (e) {}
                            throw new Error(msg);
                        }
                        return response.json();
                    })
                    .then(data => {
                        console.log('响应数据:', data);
                        const info = (data && typeof data === 'object')
                            ? `删除成功：${data.deleted_count || 0} 个文件`
                            : '删除完成';
                        
                        // 显示成功消息
                        showMessage(info, 'success');
                        
                        // 在模态内显示完成状态，不自动关闭
                        if (statusEl) {
                            statusEl.style.display = 'block';
                            statusEl.innerHTML = '<span class="text-success"><i class="fa fa-check me-1"></i> 批量删除完成</span>';
                        }
                        
                        // 将按钮改为“完成”，点击后关闭并刷新
                        this.disabled = false;
                        this.innerHTML = '<i class="fa fa-check me-1"></i> 完成';
                        const selfBtn = this;
                        selfBtn.onclick = function() {
                            if (modalInstance) modalInstance.hide();
                            appRefreshPage();
                        };
                    })
                    .catch(error => {
                        console.error('删除过程中发生错误:', error);
                        
                        // 显示错误消息
                        showMessage(`批量删除失败: ${error.message}`, 'danger');
                        
                        // 恢复模态内状态
                        if (statusEl) {
                            statusEl.style.display = 'block';
                            statusEl.innerHTML = `<span class="text-danger"><i class="fa fa-exclamation-circle me-1"></i> 删除失败：${error.message}</span>`;
                        }
                        if (cancelBtn) {
                            cancelBtn.disabled = false;
                            cancelBtn.style.display = '';
                        }
                        
                        this.disabled = false;
                        this.innerHTML = '<i class="fa fa-trash me-1"></i> 确认删除';
                    });
                });
            }
        });

        // 批量操作按钮组 DOM 引用（脚本在 body 末尾加载，此时 DOM 已就绪）
        const batchToolbar = document.getElementById('batch-action-toolbar');
        const toolbarSelectedCount = document.getElementById('toolbar-selected-count');

        // 更新批量操作工具条状态
        function updateBatchToolbar() {
            if (!batchToolbar) return;

            // 有选中文件即展示批量操作按钮，包括点击“全选”入口触发的全局选择
            const selectedCount = window.globalSelectionIds && window.globalSelectionIds.length > 0
                ? window.globalSelectionIds.length
                : document.querySelectorAll('.file-checkbox:checked').length;

            batchToolbar.classList.toggle('is-active', selectedCount > 0);
            if (toolbarSelectedCount) toolbarSelectedCount.textContent = selectedCount;
        }

        // 进入批量删除模式
        function enterBatchDeleteMode() {
            console.log('进入批量删除模式');
            
            // 显示复选框列
            const checkboxColumns = document.querySelectorAll('.checkbox-column');
            console.log('找到复选框列数量:', checkboxColumns.length);
            checkboxColumns.forEach(col => {
                col.style.display = 'table-cell';
            });
            
            // 批量操作按钮在选中文件后再显示，此处仅显示取消按钮供退出
            const cancelBtn = document.getElementById('cancelBatchDeleteBtn');
            console.log('取消按钮:', cancelBtn);
            if (cancelBtn) cancelBtn.style.display = 'inline-block';
            
            // 更新批量删除按钮
            const batchDeleteBtn = document.getElementById('batchDeleteBtn');
            console.log('批量删除按钮:', batchDeleteBtn);
            if (batchDeleteBtn) {
                batchDeleteBtn.innerHTML = '<i class="fa fa-trash me-1"></i>批量删除';
                batchDeleteBtn.className = 'btn btn-outline-danger btn-sm';
                batchDeleteBtn.setAttribute('data-mode', 'execute');
                batchDeleteBtn.disabled = true; // 初始状态禁用
            }
            
            window.isBatchDeleteMode = true;
            
            // 初始化全选按钮文本
            updateSelectAllButtonText();
            updateBatchToolbar();
            
            console.log('批量删除模式已激活');
        }

        // 退出批量删除模式
        function exitBatchDeleteMode() {
            // 隐藏复选框列
            const checkboxColumns = document.querySelectorAll('.checkbox-column');
            checkboxColumns.forEach(col => {
                col.style.display = 'none';
            });
            
            // 隐藏取消按钮
            document.getElementById('cancelBatchDeleteBtn').style.display = 'none';
            
            // 恢复批量删除按钮
            const batchDeleteBtn = document.getElementById('batchDeleteBtn');
            batchDeleteBtn.innerHTML = '<i class="fa fa-trash me-1"></i>批量删除';
            batchDeleteBtn.className = 'btn btn-outline-danger btn-sm';
            batchDeleteBtn.setAttribute('data-mode', 'enter');
            batchDeleteBtn.disabled = false; // 重新启用按钮
            
            // 隐藏批量删除信息
            document.getElementById('batch-delete-info').style.display = 'none';
            
            // 清除所有选择状态（包括全局选择）
            clearAllSelection();
            window.isBatchDeleteMode = false;
            updateBatchToolbar();
        }

        // 重置复选框选择状态
        function resetCheckboxSelection() {
            const checkboxes = document.querySelectorAll('.file-checkbox');
            checkboxes.forEach(checkbox => {
                checkbox.checked = false;
            });
            const selectAllCheckbox = document.getElementById('selectAllCheckbox');
            if (selectAllCheckbox) {
                selectAllCheckbox.checked = false;
                selectAllCheckbox.indeterminate = false;
            }
            // 清除全局选择状态
            window.globalSelectionIds = [];
            updateSelectedCount();
        }

        // 选择所有数据（包括所有页面）
        function selectAllData() {
            // 获取当前筛选条件下的全部文件ID（仅限筛选范围内的数据）
            getAllFileIds().then(allIds => {
                const idSet = new Set(allIds.map(id => String(id)));

                // 设置全局选择状态
                window.globalSelectionIds = [...allIds];

                // 只勾选确实落在筛选范围内的当前页复选框，避免选中越界数据
                document.querySelectorAll('.file-checkbox').forEach(checkbox => {
                    checkbox.checked = idSet.has(String(checkbox.value));
                });

                // 设置全选复选框状态
                const selectAllCheckbox = document.getElementById('selectAllCheckbox');
                if (selectAllCheckbox) {
                    selectAllCheckbox.checked = allIds.length > 0;
                    selectAllCheckbox.indeterminate = false;
                }

                // 更新状态
                updateSelectedCount();
                updateBatchDeleteButton();
                updateSelectAllButtonText();
                updateBatchToolbar();

                // 显示选择提示
                showSelectionInfo(allIds.length);
            }).catch(error => {
                console.error('获取文件ID失败:', error);
                // 如果获取失败，至少选择当前页
                selectCurrentPageOnly();
            });
        }

        // 取消选择所有数据
        function clearAllSelection() {
            // 清除全局选择状态
            window.globalSelectionIds = [];
            
            // 取消选择当前页面的所有复选框
            const checkboxes = document.querySelectorAll('.file-checkbox');
            checkboxes.forEach(checkbox => {
                checkbox.checked = false;
            });
            
            // 设置全选复选框状态
            const selectAllCheckbox = document.getElementById('selectAllCheckbox');
            if (selectAllCheckbox) {
                selectAllCheckbox.checked = false;
                selectAllCheckbox.indeterminate = false;
            }
            
            // 恢复批量删除信息的原始HTML结构
            const batchDeleteInfo = document.getElementById('batch-delete-info');
            if (batchDeleteInfo) {
                batchDeleteInfo.innerHTML = `
                    <div class="d-flex justify-content-between align-items-center">
                        <div>
                            <span id="selected-count">0</span> 个文件已选择
                        </div>
                        <button type="button" id="cancel-batch" class="btn btn-sm btn-outline-secondary">
                            <i class="fa fa-times"></i> 取消选择
                        </button>
                    </div>
                `;
                
                // 重新绑定取消选择按钮事件
                const cancelBatchBtn = document.getElementById('cancel-batch');
                if (cancelBatchBtn) {
                    cancelBatchBtn.addEventListener('click', function() {
                        clearAllSelection();
                    });
                }
            }
            
            // 更新状态
            updateSelectedCount();
            updateBatchDeleteButton();
            updateBatchToolbar();
            
            // 更新全选按钮文本
            updateSelectAllButtonText();
        }

        // 只选择当前页面的数据
        function selectCurrentPageOnly() {
            const checkboxes = document.querySelectorAll('.file-checkbox');
            checkboxes.forEach(checkbox => {
                checkbox.checked = true;
            });
            
            // 设置全选复选框状态
            document.getElementById('selectAllCheckbox').checked = true;
            document.getElementById('selectAllCheckbox').indeterminate = false;
            
            // 更新状态
            updateSelectedCount();
            updateBatchDeleteButton();
            updateBatchToolbar();
        }

        // 获取所有页面的文件信息
        // 收集当前页面的全部筛选条件（与列表页口径一致）
        // 关键：show_frozen 与 search_date 不在表单里，只能从当前 URL 读取，
        // 否则 file_management?show_frozen=true&search_eo=b2 这类组合下全选会越界。
        function buildFilterParams() {
            const params = new URLSearchParams();
            const current = new URL(window.location.href).searchParams;

            const filename = document.getElementById('search_filename')?.value?.trim() || '';
            const vehicleType = document.getElementById('search_vehicle_type')?.value?.trim() || '';
            const eo = document.getElementById('search_eo')?.value?.trim() || '';

            if (filename) params.append('search_filename', filename);
            if (vehicleType) params.append('search_vehicle_type', vehicleType);
            if (eo) params.append('search_eo', eo);

            // 冻结视图与上传日期不在搜索表单内，直接沿用当前 URL
            const showFrozen = current.get('show_frozen');
            if (showFrozen !== null && showFrozen !== '') params.append('show_frozen', showFrozen);
            const searchDate = current.get('search_date');
            if (searchDate) params.append('search_date', searchDate);

            return params;
        }

        // 获取当前筛选条件下所有页面的文件ID
        function getAllFileIds() {
            const searchParams = buildFilterParams();

            // 先获取筛选范围内的所有文件ID
            return fetch(((window.FM_URLS && window.FM_URLS.getAllFileIds) || '') + '?' + searchParams.toString())
                .then(response => response.json())
                .then(data => {
                    if (data.success && data.file_ids) {
                        const fileIds = data.file_ids.map(id => id.toString());

                        // 如果文件数量不太多（<1000），获取精简文件信息用于显示
                        // 性能优化：改用 all_slim 接口，仅返回 id/filename/file_type/is_frozen，
                        // 避免 per_page=999999 加载完整字段与关联对象。
                        if (fileIds.length < 1000) {
                            return fetch(((window.FM_URLS && window.FM_URLS.getAllFilesSlim) || '') + '?' + searchParams.toString())
                                .then(response => response.json())
                                .then(fullData => {
                                    if (fullData.success && fullData.items) {
                                        window.allFilesData = fullData.items;
                                    }
                                    return fileIds;
                                });
                        } else {
                            // 文件数量太多时，不获取完整信息，批量删除时会显示简化信息
                            window.allFilesData = null;
                            return fileIds;
                        }
                    } else {
                        throw new Error(data.error || '获取文件ID失败');
                    }
                });
        }

        // 显示选择信息（范围限定为当前筛选结果）
        function showSelectionInfo(count) {
            const info = document.getElementById('batch-delete-info');
            info.innerHTML = `
                <div class="d-flex justify-content-between align-items-center">
                    <div>
                        <i class="fa fa-info-circle me-2"></i>已选择 ${count} 个文件（当前筛选范围内的全部结果）
                    </div>
                    <button type="button" id="cancel-batch" class="btn btn-sm btn-outline-secondary">
                        <i class="fa fa-times"></i> 取消选择
                    </button>
                </div>
            `;
            
            // 重新绑定取消选择按钮事件
            const cancelBatchBtn = document.getElementById('cancel-batch');
            if (cancelBatchBtn) {
                cancelBatchBtn.addEventListener('click', function() {
                    clearAllSelection();
                });
            }
        }

        // 更新选中数量显示
        function updateSelectedCount() {
            let selectedCount = 0;
            
            // 如果有全局选择，使用全局选择的数量
            if (window.globalSelectionIds && window.globalSelectionIds.length > 0) {
                selectedCount = window.globalSelectionIds.length;
            } else {
                // 否则使用当前页面选中的数量
                selectedCount = document.querySelectorAll('.file-checkbox:checked').length;
            }
            
            const selectedCountElement = document.getElementById('selected-count');
            if (selectedCountElement) {
                selectedCountElement.textContent = selectedCount;
            }
        }

        // 更新批量删除按钮状态
        function updateBatchDeleteButton() {
            let selectedCount = 0;
            
            // 如果有全局选择，使用全局选择的数量
            if (window.globalSelectionIds && window.globalSelectionIds.length > 0) {
                selectedCount = window.globalSelectionIds.length;
            } else {
                // 否则使用当前页面选中的数量
                selectedCount = document.querySelectorAll('.file-checkbox:checked').length;
            }
            
            const batchDeleteBtn = document.getElementById('batchDeleteBtn');
            
            if (batchDeleteBtn.innerHTML.includes('执行删除')) {
                batchDeleteBtn.disabled = selectedCount === 0;
            }
        }

        // 更新全选按钮文本
        function updateSelectAllButtonText() {
            const selectAllBtnText = document.getElementById('selectAllBtnText');
            if (!selectAllBtnText) return;
            
            // 检查当前是否有全局选择状态
            const hasGlobalSelection = window.globalSelectionIds && 
                                     Array.isArray(window.globalSelectionIds) && 
                                     window.globalSelectionIds.length > 0;
            
            if (hasGlobalSelection) {
                selectAllBtnText.textContent = '取消全选';
            } else {
                selectAllBtnText.textContent = '全选';
            }
        }

        // 更新全选复选框状态
        function updateSelectAllCheckbox() {
            const totalCheckboxes = document.querySelectorAll('.file-checkbox');
            const checkedCheckboxes = document.querySelectorAll('.file-checkbox:checked');
            const selectAllCheckbox = document.getElementById('selectAllCheckbox');
            
            if (!selectAllCheckbox) return;
            
            // 检查是否有有效的全局选择状态
            const hasGlobalSelection = window.globalSelectionIds && 
                                     Array.isArray(window.globalSelectionIds) && 
                                     window.globalSelectionIds.length > 0;
            
            // 如果有全局选择，全选复选框应该是选中状态
            if (hasGlobalSelection) {
                selectAllCheckbox.indeterminate = false;
                selectAllCheckbox.checked = true;
                return;
            }
            
            // 否则按当前页面状态更新
            if (checkedCheckboxes.length === 0) {
                selectAllCheckbox.indeterminate = false;
                selectAllCheckbox.checked = false;
            } else if (checkedCheckboxes.length === totalCheckboxes.length) {
                selectAllCheckbox.indeterminate = false;
                selectAllCheckbox.checked = true;
            } else {
                selectAllCheckbox.indeterminate = true;
                selectAllCheckbox.checked = false;
            }
        }

        // 执行批量删除
        function executeBatchDelete() {
            let selectedFileIds = [];
            
            // 如果有全局选择，使用全局选择的ID
            if (window.globalSelectionIds && window.globalSelectionIds.length > 0) {
                selectedFileIds = window.globalSelectionIds;
            } else {
                // 否则使用当前页面选中的ID
                selectedFileIds = Array.from(document.querySelectorAll('.file-checkbox:checked'))
                    .map(checkbox => checkbox.value);
            }

            if (selectedFileIds.length === 0) {
                alert('请先选择要删除的文件');
                return;
            }

            // 冻结文件禁止删除：收集选中项中的冻结文件并排除
            const frozenIds = new Set();
            if (window.globalSelectionIds && window.globalSelectionIds.length > 0
                && window.allFilesData && Array.isArray(window.allFilesData)) {
                window.allFilesData.forEach(f => {
                    if (f && f.is_frozen) frozenIds.add(String(f.id));
                });
            } else {
                document.querySelectorAll('tr.file-item[data-frozen="true"]').forEach(tr => {
                    const cb = tr.querySelector('.file-checkbox');
                    if (cb && cb.checked) frozenIds.add(String(tr.getAttribute('data-fileid')));
                });
            }
            if (frozenIds.size > 0) {
                const before = selectedFileIds.length;
                selectedFileIds = selectedFileIds.filter(id => !frozenIds.has(String(id)));
                showMessage(`已自动排除 ${before - selectedFileIds.length} 个冻结文件（冻结文件需先解冻才能删除）`, 'warning');
                if (selectedFileIds.length === 0) {
                    alert('选中的文件均为冻结状态，无法删除。请先解冻后再操作。');
                    return;
                }
            }

            // 过滤空ID，避免计数异常
            selectedFileIds = (selectedFileIds || []).map(id => String(id)).filter(id => id && id.trim().length > 0);
            // 先行更新计数（限定在模态内查找目标元素）
            const countElEarly = document.querySelector('#batchDeleteModal #batch-delete-count');
            if (countElEarly) countElEarly.textContent = selectedFileIds.length;

            // 显示选中的文件名
            const batchDeleteFiles = document.getElementById('batch-delete-files');
            batchDeleteFiles.innerHTML = '';

            // 检查是否是全局选择
            const isGlobalSelection = window.globalSelectionIds && 
                                    Array.isArray(window.globalSelectionIds) && 
                                    window.globalSelectionIds.length > 0;

            if (isGlobalSelection) {
                // 全局选择时，使用保存的完整文件信息显示所有文件
                if (window.allFilesData && Array.isArray(window.allFilesData)) {
                    // 创建折叠容器
                    const collapsibleContainer = document.createElement('div');
                    collapsibleContainer.className = 'collapsible-file-list';
                    
                    // 创建折叠按钮
                    const toggleButton = document.createElement('button');
                    toggleButton.type = 'button';
                    toggleButton.className = 'btn btn-link btn-sm p-0 mb-2';
                    toggleButton.innerHTML = `
                        <i class="fa fa-chevron-down me-1"></i>
                        查看选中的 ${selectedFileIds.length} 个文件
                    `;
                    
                    // 创建文件列表容器
                    const fileListContainer = document.createElement('div');
                    fileListContainer.className = 'file-list-content';
                    fileListContainer.style.display = 'none';
                    
                    // 添加文件到列表
                    selectedFileIds.forEach((fileId, index) => {
                        const fileData = window.allFilesData.find(file => file.id.toString() === fileId);
                        
                        if (fileData) {
                            const fileInfo = document.createElement('div');
                            fileInfo.className = 'mb-1';
                            fileInfo.innerHTML = `
                                <span class="text-muted me-2">${index + 1}.</span>
                                <span class="font-weight-bold">${fileData.filename}</span>
                                <span class="text-muted ml-2">(${fileData.file_type})</span>
                            `;
                            fileListContainer.appendChild(fileInfo);
                        } else {
                            const fileInfo = document.createElement('div');
                            fileInfo.className = 'mb-1 text-warning';
                            fileInfo.innerHTML = `
                                <span class="text-muted me-2">${index + 1}.</span>
                                <span class="font-weight-bold">ID:${fileId}</span>
                                <span class="text-muted ml-2">(文件信息获取失败)</span>
                            `;
                            fileListContainer.appendChild(fileInfo);
                        }
                    });
                    
                    // 绑定折叠按钮事件
                    toggleButton.addEventListener('click', function() {
                        const icon = this.querySelector('i');
                        const content = fileListContainer;
                        
                        if (content.style.display === 'none') {
                            content.style.display = 'block';
                            icon.className = 'fa fa-chevron-up me-1';
                        } else {
                            content.style.display = 'none';
                            icon.className = 'fa fa-chevron-down me-1';
                        }
                    });
                    
                    // 组装折叠容器
                    collapsibleContainer.appendChild(toggleButton);
                    collapsibleContainer.appendChild(fileListContainer);
                    batchDeleteFiles.appendChild(collapsibleContainer);
                } else {
                    // 如果没有保存的文件数据，显示简化信息
                    const summaryInfo = document.createElement('div');
                    summaryInfo.className = 'mb-3 p-3 bg-light rounded';
                    summaryInfo.innerHTML = `
                        <div class="d-flex align-items-center">
                            <i class="fa fa-info-circle text-info me-2"></i>
                            <div>
                                <div class="font-weight-bold">已选择 ${selectedFileIds.length} 个文件</div>
                                <div class="text-muted small">文件数量较多，将批量删除所有选中的文件</div>
                            </div>
                        </div>
                    `;
                    batchDeleteFiles.appendChild(summaryInfo);
                }
            } else {
                // 当前页面选择时，根据文件数量决定是否使用折叠
                if (selectedFileIds.length > 5) {
                    // 文件数量较多时，使用折叠显示
                    const collapsibleContainer = document.createElement('div');
                    collapsibleContainer.className = 'collapsible-file-list';
                    
                    // 创建折叠按钮
                    const toggleButton = document.createElement('button');
                    toggleButton.type = 'button';
                    toggleButton.className = 'btn btn-link btn-sm p-0 mb-2';
                    toggleButton.innerHTML = `
                        <i class="fa fa-chevron-down me-1"></i>
                        查看选中的 ${selectedFileIds.length} 个文件
                    `;
                    
                    // 创建文件列表容器
                    const fileListContainer = document.createElement('div');
                    fileListContainer.className = 'file-list-content';
                    fileListContainer.style.display = 'none';
                    
                    // 添加文件到列表
                    selectedFileIds.forEach((fileId, index) => {
                        const row = document.querySelector(`tr[data-fileid="${fileId}"]`);
                        if (row) {
                            const filename = row.querySelector('.font-weight-bold')?.textContent || `ID:${fileId}`;
                            const filetype = row.querySelector('.badge')?.textContent || '未知类型';

                            const fileInfo = document.createElement('div');
                            fileInfo.className = 'mb-1';
                            fileInfo.innerHTML = `
                                <span class="text-muted me-2">${index + 1}.</span>
                                <span class="font-weight-bold">${filename}</span>
                                <span class="text-muted ml-2">(${filetype})</span>
                            `;
                            fileListContainer.appendChild(fileInfo);
                        }
                    });
                    
                    // 绑定折叠按钮事件
                    toggleButton.addEventListener('click', function() {
                        const icon = this.querySelector('i');
                        const content = fileListContainer;
                        
                        if (content.style.display === 'none') {
                            content.style.display = 'block';
                            icon.className = 'fa fa-chevron-up me-1';
                        } else {
                            content.style.display = 'none';
                            icon.className = 'fa fa-chevron-down me-1';
                        }
                    });
                    
                    // 组装折叠容器
                    collapsibleContainer.appendChild(toggleButton);
                    collapsibleContainer.appendChild(fileListContainer);
                    batchDeleteFiles.appendChild(collapsibleContainer);
                } else {
                    // 文件数量较少时，直接显示
                    selectedFileIds.forEach((fileId, index) => {
                        const row = document.querySelector(`tr[data-fileid="${fileId}"]`);
                        if (row) {
                            const filename = row.querySelector('.font-weight-bold')?.textContent || `ID:${fileId}`;
                            const filetype = row.querySelector('.badge')?.textContent || '未知类型';

                            const fileInfo = document.createElement('div');
                            fileInfo.className = 'mb-1';
                            fileInfo.innerHTML = `
                                <span class="text-muted me-2">${index + 1}.</span>
                                <span class="font-weight-bold">${filename}</span>
                                <span class="text-muted ml-2">(${filetype})</span>
                            `;
                            batchDeleteFiles.appendChild(fileInfo);
                        }
                    });
                }
            }

            // 设置确认删除按钮的数据
            document.getElementById('confirm-batch-delete').setAttribute(
                'data-fileids',
                selectedFileIds.join(',')
            );
            // 最后再同步数量显示，确保与传入的ID一致（限定在模态内）
            const countEl = document.querySelector('#batchDeleteModal #batch-delete-count');
            if (countEl) countEl.textContent = selectedFileIds.length;

            // 显示模态框
            const batchDeleteModal = new bootstrap.Modal(document.getElementById('batchDeleteModal'));
            // 再保险：在模态显示时同步数量
            const modalEl = document.getElementById('batchDeleteModal');
            if (modalEl) {
                modalEl.addEventListener('shown.bs.modal', function() {
                    try {
                        const idsAttr = document.getElementById('confirm-batch-delete').getAttribute('data-fileids') || '';
                        const ids = idsAttr ? idsAttr.split(',').filter(x => x && x.trim().length > 0) : [];
                        const countEl2 = document.getElementById('batch-delete-count');
                        if (countEl2) countEl2.textContent = ids.length;
                    } catch (e) {
                        console.warn('更新批量删除数量失败: ', e);
                    }
                }, { once: true });
            }
            batchDeleteModal.show();
        }

        // ============ 冻结/解冻文件功能 ============
        
        // 冻结按钮事件绑定
        document.querySelectorAll('.freeze-btn').forEach(btn => {
            btn.addEventListener('click', function() {
                const fileid = this.getAttribute('data-fileid');
                const filename = this.getAttribute('data-filename');
                
                document.getElementById('freeze-filename').textContent = filename;
                document.getElementById('confirm-freeze').setAttribute('data-fileid', fileid);
                document.getElementById('freeze-reason').value = '';
            });
        });

        // 解冻按钮事件绑定
        document.querySelectorAll('.thaw-btn').forEach(btn => {
            btn.addEventListener('click', function() {
                const fileid = this.getAttribute('data-fileid');
                const filename = this.getAttribute('data-filename');
                
                document.getElementById('thaw-filename').textContent = filename;
                document.getElementById('confirm-thaw').setAttribute('data-fileid', fileid);
                document.getElementById('thaw-file-info').classList.add('d-none');
                document.getElementById('thaw-reason').textContent = '';
                document.getElementById('thaw-time').textContent = '';
                
                // 获取文件详细信息以显示冻结原因和时间
                fetch(`/api/files/${fileid}`, {
                    method: 'GET',
                    credentials: 'same-origin'
                })
                .then(response => response.json())
                .then(data => {
                    if (data.success && data.file) {
                        const file = data.file;
                        if (file.frozen_reason || file.frozen_at) {
                            document.getElementById('thaw-file-info').classList.remove('d-none');
                            document.getElementById('thaw-reason').textContent = file.frozen_reason || '未知';
                            document.getElementById('thaw-time').textContent = file.frozen_at || '未知';
                        }
                    }
                })
                .catch(() => {
                    // 静默失败，不显示详细信息
                });
            });
        });

        // 确认冻结操作
        document.getElementById('confirm-freeze').addEventListener('click', function() {
            const fileid = this.getAttribute('data-fileid');
            const reason = document.getElementById('freeze-reason').value.trim() || '手动冻结';
            
            // 禁用按钮并显示加载状态
            this.disabled = true;
            this.innerHTML = '<i class="fa fa-spinner fa-spin me-1"></i> 冻结中...';
            
            fetch(`/api/files/freeze/${fileid}`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-Requested-With': 'XMLHttpRequest',
                    'X-CSRFToken': window.FM_CSRF
                },
                credentials: 'same-origin',
                body: JSON.stringify({ reason: reason })
            })
            .then(response => response.json())
            .then(data => {
                if (data.success) {
                    showMessage(data.message || '文件已冻结', 'success');
                    // 关闭模态框并刷新页面
                    const modal = bootstrap.Modal.getInstance(document.getElementById('freezeModal'));
                    if (modal) modal.hide();
                    appRefreshPage();
                } else {
                    showMessage(data.error || '冻结失败', 'danger');
                    this.disabled = false;
                    this.innerHTML = '<i class="fa fa-lock me-1"></i> 确认冻结';
                }
            })
            .catch(error => {
                showMessage('冻结请求失败: ' + error.message, 'danger');
                this.disabled = false;
                this.innerHTML = '<i class="fa fa-lock me-1"></i> 确认冻结';
            });
        });

        // 确认解冻操作
        document.getElementById('confirm-thaw').addEventListener('click', function() {
            const fileid = this.getAttribute('data-fileid');
            
            // 禁用按钮并显示加载状态
            this.disabled = true;
            this.innerHTML = '<i class="fa fa-spinner fa-spin me-1"></i> 解冻中...';
            
            fetch(`/api/files/thaw/${fileid}`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-Requested-With': 'XMLHttpRequest',
                    'X-CSRFToken': window.FM_CSRF
                },
                credentials: 'same-origin'
            })
            .then(response => response.json())
            .then(data => {
                if (data.success) {
                    showMessage(data.message || '文件已解冻', 'success');
                    // 关闭模态框并刷新页面
                    const modal = bootstrap.Modal.getInstance(document.getElementById('thawModal'));
                    if (modal) modal.hide();
                    appRefreshPage();
                } else {
                    showMessage(data.error || '解冻失败', 'danger');
                    this.disabled = false;
                    this.innerHTML = '<i class="fa fa-unlock me-1"></i> 确认解冻';
                }
            })
            .catch(error => {
                showMessage('解冻请求失败: ' + error.message, 'danger');
                this.disabled = false;
                this.innerHTML = '<i class="fa fa-unlock me-1"></i> 确认解冻';
            });
        });

        // ============ 批量冻结/解冻功能 ============
        
        // 获取选中的文件ID列表
        function getSelectedFileIds() {
            const checkboxes = document.querySelectorAll('.file-checkbox:checked');
            const ids = [];
            checkboxes.forEach(cb => {
                const fileId = parseInt(cb.value);
                if (fileId) ids.push(fileId);
            });
            return ids;
        }

        // 批量冻结按钮点击
        const batchFreezeBtn = document.getElementById('batchFreezeBtn');
        if (batchFreezeBtn) {
            batchFreezeBtn.addEventListener('click', function() {
                const fileIds = getSelectedFileIds();
                if (fileIds.length === 0) {
                    showMessage('请先选择要冻结的文件', 'warning');
                    return;
                }
                document.getElementById('batch-freeze-count').textContent = fileIds.length;
                document.getElementById('batch-freeze-status').innerHTML = '';
                document.getElementById('batch-freeze-reason').value = '';
                const modal = new bootstrap.Modal(document.getElementById('batchFreezeModal'));
                modal.show();
            });
        }

        // 批量解冻按钮点击
        const batchThawBtn = document.getElementById('batchThawBtn');
        if (batchThawBtn) {
            batchThawBtn.addEventListener('click', function() {
                const fileIds = getSelectedFileIds();
                if (fileIds.length === 0) {
                    showMessage('请先选择要解冻的文件', 'warning');
                    return;
                }
                document.getElementById('batch-thaw-count').textContent = fileIds.length;
                document.getElementById('batch-thaw-status').innerHTML = '';
                const modal = new bootstrap.Modal(document.getElementById('batchThawModal'));
                modal.show();
            });
        }

        // 确认批量冻结
        const confirmBatchFreeze = document.getElementById('confirm-batch-freeze');
        if (confirmBatchFreeze) {
            confirmBatchFreeze.addEventListener('click', function() {
                const fileIds = getSelectedFileIds();
                if (fileIds.length === 0) {
                    showMessage('没有选中的文件', 'warning');
                    return;
                }
                
                const reason = document.getElementById('batch-freeze-reason').value.trim() || '批量冻结';
                const statusEl = document.getElementById('batch-freeze-status');
                
                this.disabled = true;
                this.innerHTML = '<i class="fa fa-spinner fa-spin me-1"></i> 冻结中...';
                statusEl.innerHTML = '<div class="text-muted">正在冻结文件，请稍候...</div>';
                
                fetch('/api/files/batch_freeze', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-Requested-With': 'XMLHttpRequest',
                        'X-CSRFToken': window.FM_CSRF
                    },
                    credentials: 'same-origin',
                    body: JSON.stringify({
                        file_ids: fileIds,
                        reason: reason
                    })
                })
                .then(response => response.json())
                .then(data => {
                    if (data.success) {
                        statusEl.innerHTML = `<div class="text-success"><i class="fa fa-check me-1"></i> 成功冻结 ${data.frozen_count || 0} 个文件</div>`;
                        showMessage(data.message || '批量冻结成功', 'success');
                        setTimeout(() => {
                            const modal = bootstrap.Modal.getInstance(document.getElementById('batchFreezeModal'));
                            if (modal) modal.hide();
                            appRefreshPage();
                        }, 1000);
                    } else {
                        statusEl.innerHTML = `<div class="text-danger"><i class="fa fa-exclamation-circle me-1"></i> ${data.error || '冻结失败'}</div>`;
                        showMessage(data.error || '批量冻结失败', 'danger');
                        this.disabled = false;
                        this.innerHTML = '<i class="fa fa-lock me-1"></i> 确认批量冻结';
                    }
                })
                .catch(error => {
                    statusEl.innerHTML = `<div class="text-danger"><i class="fa fa-exclamation-circle me-1"></i> 请求失败: ${error.message}</div>`;
                    showMessage('批量冻结请求失败: ' + error.message, 'danger');
                    this.disabled = false;
                    this.innerHTML = '<i class="fa fa-lock me-1"></i> 确认批量冻结';
                });
            });
        }

        // 确认批量解冻
        const confirmBatchThaw = document.getElementById('confirm-batch-thaw');
        if (confirmBatchThaw) {
            confirmBatchThaw.addEventListener('click', function() {
                const fileIds = getSelectedFileIds();
                if (fileIds.length === 0) {
                    showMessage('没有选中的文件', 'warning');
                    return;
                }
                
                const statusEl = document.getElementById('batch-thaw-status');
                
                this.disabled = true;
                this.innerHTML = '<i class="fa fa-spinner fa-spin me-1"></i> 解冻中...';
                statusEl.innerHTML = '<div class="text-muted">正在解冻文件，请稍候...</div>';
                
                fetch('/api/files/batch_thaw', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-Requested-With': 'XMLHttpRequest',
                        'X-CSRFToken': window.FM_CSRF
                    },
                    credentials: 'same-origin',
                    body: JSON.stringify({
                        file_ids: fileIds
                    })
                })
                .then(response => response.json())
                .then(data => {
                    if (data.success) {
                        statusEl.innerHTML = `<div class="text-success"><i class="fa fa-check me-1"></i> 成功解冻 ${data.thawed_count || 0} 个文件</div>`;
                        showMessage(data.message || '批量解冻成功', 'success');
                        setTimeout(() => {
                            const modal = bootstrap.Modal.getInstance(document.getElementById('batchThawModal'));
                            if (modal) modal.hide();
                            appRefreshPage();
                        }, 1000);
                    } else {
                        statusEl.innerHTML = `<div class="text-danger"><i class="fa fa-exclamation-circle me-1"></i> ${data.error || '解冻失败'}</div>`;
                        showMessage(data.error || '批量解冻失败', 'danger');
                        this.disabled = false;
                        this.innerHTML = '<i class="fa fa-unlock me-1"></i> 确认批量解冻';
                    }
                })
                .catch(error => {
                    statusEl.innerHTML = `<div class="text-danger"><i class="fa fa-exclamation-circle me-1"></i> 请求失败: ${error.message}</div>`;
                    showMessage('批量解冻请求失败: ' + error.message, 'danger');
                    this.disabled = false;
                    this.innerHTML = '<i class="fa fa-unlock me-1"></i> 确认批量解冻';
                });
            });
        }

        // ============ 冻结历史旧版本功能 ============

        const freezeOldVersionsBtn = document.getElementById('freezeOldVersionsBtn');
        const freezeOldVersionsModal = document.getElementById('freezeOldVersionsModal');
        const freezeOldVersionsPreview = document.getElementById('freeze-old-versions-preview');
        const freezeOldVersionsStatus = document.getElementById('freeze-old-versions-status');
        const confirmFreezeOldVersionsBtn = document.getElementById('confirm-freeze-old-versions');
        const autoFreezeEnabled = document.getElementById('auto-freeze-enabled');
        const autoFreezeInterval = document.getElementById('auto-freeze-interval');
        const saveAutoFreezeConfigBtn = document.getElementById('save-auto-freeze-config');
        const runAutoFreezeNowBtn = document.getElementById('run-auto-freeze-now');
        const autoFreezeNextRun = document.getElementById('auto-freeze-next-run');

        function renderAutoFreezeConfig(config) {
            if (!config) return;
            if (autoFreezeEnabled) autoFreezeEnabled.checked = !!config.enabled;
            if (autoFreezeInterval) autoFreezeInterval.value = config.interval_days || 30;
            if (autoFreezeNextRun) {
                autoFreezeNextRun.textContent = config.enabled
                    ? `下次运行：${config.next_run || '计算中'}；上次运行：${config.last_run || '尚未运行'}`
                    : '自动冻结未启用，当前仅支持手动冻结';
            }
        }

        function loadAutoFreezeConfig() {
            return fetch('/api/files/auto_freeze_config', {
                method: 'GET',
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin'
            })
            .then(response => response.json())
            .then(data => {
                if (data.success) renderAutoFreezeConfig(data.config);
                return data;
            })
            .catch(() => null);
        }

        function postAutoFreezeConfig(payload) {
            return fetch('/api/files/auto_freeze_config', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-Requested-With': 'XMLHttpRequest',
                    'X-CSRFToken': window.FM_CSRF
                },
                credentials: 'same-origin',
                body: JSON.stringify(payload)
            })
            .then(response => response.json())
            .then(data => {
                if (data.success) renderAutoFreezeConfig(data.config);
                return data;
            });
        }

        if (saveAutoFreezeConfigBtn) {
            saveAutoFreezeConfigBtn.addEventListener('click', function() {
                if (!autoFreezeInterval) return;
                const interval = parseInt(autoFreezeInterval.value, 10);
                if (!Number.isInteger(interval) || interval < 1) {
                    showMessage('自动冻结周期必须大于等于 1 天', 'danger');
                    return;
                }
                postAutoFreezeConfig({
                    enabled: !!autoFreezeEnabled.checked,
                    interval_days: interval
                }).then(data => {
                    if (data.success) {
                        showMessage('自动冻结设置已保存', 'success');
                    } else {
                        showMessage(data.error || '保存设置失败', 'danger');
                    }
                }).catch(error => showMessage('保存设置失败: ' + error.message, 'danger'));
            });
        }

        if (runAutoFreezeNowBtn) {
            runAutoFreezeNowBtn.addEventListener('click', function() {
                runAutoFreezeNowBtn.disabled = true;
                runAutoFreezeNowBtn.innerHTML = '<i class="fa fa-spinner fa-spin me-1"></i> 执行中...';
                postAutoFreezeConfig({ run_now: true }).then(data => {
                    if (data.success) {
                        showMessage(`自动冻结完成，共冻结 ${data.frozen_count || 0} 个文件`, 'success');
                    } else {
                        showMessage(data.error || '自动冻结执行失败', 'danger');
                    }
                }).catch(error => showMessage('自动冻结执行失败: ' + error.message, 'danger'))
                  .finally(() => {
                    runAutoFreezeNowBtn.disabled = false;
                    runAutoFreezeNowBtn.innerHTML = '<i class="fa fa-play me-1"></i>立即执行';
                  });
            });
        }

        if (freezeOldVersionsBtn && freezeOldVersionsModal) {
            // 打开模态框时加载预览
            freezeOldVersionsBtn.addEventListener('click', function() {
                loadAutoFreezeConfig();
                // 重置状态
                freezeOldVersionsStatus.style.display = 'none';
                freezeOldVersionsPreview.innerHTML = `
                    <div class="text-center text-muted">
                        <div class="spinner-border spinner-border-sm" role="status">
                            <span class="visually-hidden">加载中...</span>
                        </div>
                        正在分析文件...
                    </div>
                `;
                confirmFreezeOldVersionsBtn.disabled = true;

                const modal = new bootstrap.Modal(freezeOldVersionsModal);
                modal.show();

                // 调用预览API
                fetch('/api/files/freeze_old_versions_preview', {
                    method: 'GET',
                    headers: {
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin'
                })
                .then(response => response.json())
                .then(data => {
                    if (data.success) {
                        renderPreview(data);
                    } else {
                        freezeOldVersionsPreview.innerHTML = `
                            <div class="alert alert-danger">
                                <i class="fa fa-exclamation-circle me-2"></i>
                                ${data.error || '获取预览失败'}
                            </div>
                        `;
                    }
                })
                .catch(error => {
                    freezeOldVersionsPreview.innerHTML = `
                        <div class="alert alert-danger">
                            <i class="fa fa-exclamation-circle me-2"></i>
                            请求失败: ${error.message}
                        </div>
                    `;
                });
            });

            // 确认冻结旧版本
            confirmFreezeOldVersionsBtn.addEventListener('click', function() {
                this.disabled = true;
                this.innerHTML = '<i class="fa fa-spinner fa-spin me-1"></i> 冻结中...';
                freezeOldVersionsStatus.style.display = 'block';
                freezeOldVersionsStatus.innerHTML = '<div class="text-muted">正在冻结旧版本文件，请稍候...</div>';

                fetch('/api/files/freeze_old_versions', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-Requested-With': 'XMLHttpRequest',
                        'X-CSRFToken': window.FM_CSRF
                    },
                    credentials: 'same-origin',
                    body: JSON.stringify({})
                })
                .then(response => response.json())
                .then(data => {
                    if (data.success) {
                        let msg = `成功冻结 ${data.frozen_count} 个文件`;
                        if (data.groups_processed > 0) {
                            msg += `，涉及 ${data.groups_processed} 个品番组`;
                        }
                        freezeOldVersionsStatus.innerHTML = `<div class="text-success"><i class="fa fa-check me-1"></i> ${msg}</div>`;
                        showMessage(msg, 'success');

                        // 显示详情
                        if (data.details && data.details.length > 0) {
                            const detailsHtml = data.details.map(d =>
                                `<div class="small text-muted">• ${d.filename} (EO: ${d.eo} → 最新: ${d.latest_eo}, 品番: ${d.subpno})</div>`
                            ).join('');
                            freezeOldVersionsStatus.innerHTML += `
                                <div class="mt-2" style="max-height: 200px; overflow-y: auto;">
                                    <strong>冻结详情：</strong>
                                    ${detailsHtml}
                                </div>
                            `;
                        }

                        setTimeout(() => {
                            const modal = bootstrap.Modal.getInstance(freezeOldVersionsModal);
                            if (modal) modal.hide();
                            appRefreshPage();
                        }, 2000);
                    } else {
                        freezeOldVersionsStatus.innerHTML = `<div class="text-danger"><i class="fa fa-exclamation-circle me-1"></i> ${data.error || '冻结失败'}</div>`;
                        showMessage(data.error || '冻结失败', 'danger');
                        this.disabled = false;
                        this.innerHTML = '<i class="fa fa-archive me-1"></i> 确认冻结';
                    }
                })
                .catch(error => {
                    freezeOldVersionsStatus.innerHTML = `<div class="text-danger"><i class="fa fa-exclamation-circle me-1"></i> 请求失败: ${error.message}</div>`;
                    showMessage('冻结请求失败: ' + error.message, 'danger');
                    this.disabled = false;
                    this.innerHTML = '<i class="fa fa-archive me-1"></i> 确认冻结';
                });
            });
        }

        // 渲染预览数据
        function renderPreview(data) {
            const totalToFreeze = data.total_to_freeze || 0;
            const groupsAffected = data.groups_affected || 0;
            const preview = data.preview || [];

            if (totalToFreeze === 0) {
                freezeOldVersionsPreview.innerHTML = `
                    <div class="alert alert-success">
                        <i class="fa fa-check-circle me-2"></i>
                        <strong>没有需要冻结的旧版本文件</strong>
                        <div class="small mt-1">所有品番组中，每个品番都只有一个活跃文件，无需冻结。</div>
                    </div>
                `;
                return;
            }

            let html = `
                <div class="alert alert-info">
                    <i class="fa fa-info-circle me-2"></i>
                    <strong>将冻结 ${totalToFreeze} 个旧版本文件</strong>
                    <div class="small mt-1">涉及 ${groupsAffected} 个品番组</div>
                </div>
                <div class="preview-groups" style="max-height: 300px; overflow-y: auto;">
            `;

            preview.forEach(group => {
                html += `
                    <div class="card mb-2">
                        <div class="card-header bg-light">
                            <strong>品番: ${group.subpno}</strong>
                            <span class="badge bg-success ms-2">最新EO: ${group.latest_eo}</span>
                            <span class="badge bg-warning text-dark ms-2">待冻结: ${group.files_to_freeze.length} 个</span>
                        </div>
                        <div class="card-body py-2">
                            ${group.files_to_freeze.map(f => `
                                <div class="d-flex justify-content-between align-items-center py-1">
                                    <span class="small">${f.filename}</span>
                                    <span class="badge bg-secondary">EO: ${f.eo}</span>
                                </div>
                            `).join('')}
                        </div>
                    </div>
                `;
            });

            html += '</div>';
            freezeOldVersionsPreview.innerHTML = html;

            // 启用确认按钮
            confirmFreezeOldVersionsBtn.disabled = false;
        }
