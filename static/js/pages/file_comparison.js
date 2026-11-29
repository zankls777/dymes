/* 从 file_comparison.html 拆分的页面脚本（自动外移的纯 JS 块） */
        // 按需加载 FileSaver
        let fileSaverPromise = null;
        function loadFileSaver() {
            if (window.saveAs) return Promise.resolve();
            if (fileSaverPromise) return fileSaverPromise;
            fileSaverPromise = new Promise((resolve, reject) => {
                const script = document.createElement('script');
                script.src = '../static/js/FileSaver.min.js';
                script.onload = () => { resolve(); };
                script.onerror = () => {
                    fileSaverPromise = null;
                    reject(new Error('FileSaver 加载失败'));
                };
                document.head.appendChild(script);
            });
            return fileSaverPromise;
        }

        // 按需加载 ExcelJS
        let exceljsLoaded = false;
        let exceljsPromise = null;
        
        function loadExcelJS() {
            if (exceljsLoaded) return Promise.resolve();
            if (exceljsPromise) return exceljsPromise;
            
            exceljsPromise = new Promise((resolve, reject) => {
                const script = document.createElement('script');
                script.src = '../static/js/exceljs.min.js';
                script.onload = () => {
                    exceljsLoaded = true;
                    console.log('ExcelJS 加载完成');
                    resolve();
                };
                script.onerror = () => {
                    console.error('ExcelJS 加载失败');
                    reject(new Error('ExcelJS 加载失败'));
                };
                document.head.appendChild(script);
            });
            
            return exceljsPromise;
        }
        
        // 预加载提示
        function showLoadingMessage() {
            const loadingDiv = document.createElement('div');
            loadingDiv.id = 'exceljs-loading';
            loadingDiv.innerHTML = '<div class="alert alert-info"><i class="fa fa-spinner fa-spin"></i> 正在加载 Excel 处理库，请稍候...</div>';
            document.querySelector('.container').insertBefore(loadingDiv, document.querySelector('.container').firstChild);
        }
        
        function hideLoadingMessage() {
            const loadingDiv = document.getElementById('exceljs-loading');
            if (loadingDiv) {
                loadingDiv.remove();
            }
        }
        let fileQueue = [];
        const MAX_FILES = 2; // 最大允许上传的文件数量
        let df1Data = [];
        let df2Data = [];
        let headers = [];
        let keyColumn = '';
        let selectedColumns = [];
        let isDragging = false;
        let lastX = 0;
        let subPno1 = '';
        let subPno2 = '';
        let pickedFileIds = [];
        let pickedFiles = [];
        let lastFileNames = [];
        let lastAddedCount = 0;
        let lastDeletedCount = 0;
        
        // UsageList多文件对比相关变量 - 确保在全局作用域中可用
        window.multiUsageFilesTotal = 0;
        window.multiUsageCurrentPage = 1;
        window.multiUsageSelectedFiles = [];
        window.multiUsageBaselineFileId = null;
        window.lastUsagePayload = null;
        
        // 选择本地文件（仅在真正选择文件后再确定来源）
        function selectLocalFiles() {
            try {
                if (pickedFiles.length > 0 || pickedFileIds.length > 0) {
                    const ok = confirm('当前已选择"已上传文件"的文件，切换为本地文件将清空已选。是否继续？');
                    if (!ok) return;
                    clearSelections();
                }
                const fileInput = document.getElementById('fileUpload');
                if (fileInput) fileInput.click();
            } catch (e) {
                console.error(e);
            }
        }
        let activeSource = null; // 'local' | 'server' | 'multi' | null

        function hasAnySelection() {
            return (fileQueue && fileQueue.length > 0) || (pickedFiles && pickedFiles.length > 0);
        }

        function updateSourceUI() {
            const btnLocal = document.getElementById('btnChooseLocal');
            const btnServer = document.getElementById('btnPickFromServer');
            const btnMulti = document.getElementById('btnOpenMulti');
            const hint = document.getElementById('sourceHint');
            const btnClear = document.getElementById('btnClearSelection');

            if (activeSource === 'local') {
                if (btnLocal) btnLocal.disabled = false;
                if (btnServer) btnServer.disabled = true;
                if (btnMulti) btnMulti.disabled = true;
                if (hint) hint.textContent = '当前来源：本地文件';
                if (btnClear) btnClear.style.display = hasAnySelection() ? 'inline-block' : 'none';
            } else if (activeSource === 'server') {
                if (btnLocal) btnLocal.disabled = true;
                if (btnServer) btnServer.disabled = false;
                if (btnMulti) btnMulti.disabled = true;
                if (hint) hint.textContent = '当前来源：已上传文件';
                if (btnClear) btnClear.style.display = hasAnySelection() ? 'inline-block' : 'none';
            } else if (activeSource === 'multi') {
                if (btnLocal) btnLocal.disabled = true;
                if (btnServer) btnServer.disabled = true;
                if (btnMulti) btnMulti.disabled = false;
                if (hint) hint.textContent = '当前来源：SubList多文件对比';
                if (btnClear) btnClear.style.display = 'inline-block';
            } else {
                if (btnLocal) btnLocal.disabled = false;
                if (btnServer) btnServer.disabled = false;
                if (btnMulti) btnMulti.disabled = false;
                if (hint) hint.textContent = '两种方式二选一';
                if (btnClear) btnClear.style.display = 'none';
            }
        }

        function clearSelections() {
            if (!confirm('确定要清空选择并重置数据吗？当前显示结果将被清除。')) return;
            // 清空本地文件
            fileQueue = [];
            const fileInput = document.getElementById('fileUpload');
            if (fileInput) fileInput.value = '';
            // 清空服务器选择
            pickedFileIds = [];
            pickedFiles = [];
            const tbody = document.getElementById('filePickerTableBody');
            if (tbody) {
                tbody.querySelectorAll('input.form-check-input').forEach(cb => cb.checked = false);
            }
            // 重置界面
            resetToUploadState();
            displaySelectedFiles();
            displayPickedFiles();
            updateFileCount();
            // 同步清空“SubList多文件对比”结果区域
            try {
                if (typeof clearMultiCompareUI === 'function') clearMultiCompareUI();
                lastPayload = null;
                const resultBox = document.getElementById('multiCompareResult');
                if (resultBox) resultBox.style.display = 'none';
            } catch (e) {}
            activeSource = null;
            updateSourceUI();
        }

        // 删除重复定义的 selectLocalFiles（保留前面版本）

        // 获取元素的计算样式
        function getComputedStyleValue(element, property, pseudoElement = null) {
            if (!element || !element.style) {
                // console.log('警告: 尝试获取空元素的样式');
                return null;
            }

            try {
                return window.getComputedStyle(element, pseudoElement).getPropertyValue(property);
            } catch (e) {
                console.error('获取计算样式时出错:', e);
                return null;
            }
        }

        // 选择文件
        function selectFile() {
            const fileInput = document.getElementById('fileUpload');
            fileInput.click();
        }

        // 兼容内联调用（确保按钮 onclick 可用）
        window.selectLocalFiles = selectLocalFiles;

        // 处理文件选择
        function handleFileSelection() {
            try {
                const fileInput = document.getElementById('fileUpload');
                const files = Array.from(fileInput.files);

                // console.log('选择的文件数量:', files.length); // 调试日志

                if (files.length === 0) {
                    // console.log('未选择文件');
                    updateFileCount();
                    return;
                }

                // 检查文件数量是否超过限制
                if (fileQueue.length + files.length > MAX_FILES) {
                    alert(`最多只能选择 ${MAX_FILES} 个文件，当前已选择 ${fileQueue.length} 个`);
                    return;
                }

                // 添加所有选择的文件到队列
                files.forEach(file => {
                    fileQueue.push(file);
                    // console.log('添加文件:', file.name);
                });

                // 更新文件数量显示
                updateFileCount();

                // 显示已选择的文件
                displaySelectedFiles();

                // 清空文件输入，允许再次选择相同文件
                fileInput.value = '';

                // console.log('当前文件队列长度:', fileQueue.length);

                // 当本地选择的文件数达到2个时，自动获取表头并显示关键列选择
                if (fileQueue.length === 2) {
                    uploadFiles();
                }

                if (fileQueue.length > 0) {
                    activeSource = 'local';
                } else if (pickedFiles.length === 0) {
                    activeSource = null;
                }
                updateSourceUI();

            } catch (error) {
                console.error('处理文件选择时出错:', error);
                alert('处理文件选择时出错: ' + error.message);
            }
        }

        // 更新文件数量显示
        function updateFileCount() {
            const selectedCount = (pickedFiles?.length || 0) + (fileQueue?.length || 0);
            const fileNamesDiv = document.getElementById('fileNames');
            const countElement = document.getElementById('fileCount');

            if (selectedCount > 0) {
                // 显示文件名
                const fileNames = [];
                if (pickedFiles && pickedFiles.length > 0) {
                    fileNames.push(...pickedFiles.map(f => f.filename));
                }
                if (fileQueue && fileQueue.length > 0) {
                    fileNames.push(...fileQueue.map(f => f.name));
                }
                fileNamesDiv.innerHTML = fileNames.map(name => `<span class="badge bg-primary me-1">${name}</span>`).join('');
                fileNamesDiv.style.display = 'block';

                if (countElement) {
                    countElement.textContent = `已选择 ${Math.min(selectedCount,2)} 个文件`;
                    countElement.className = 'file-count text-success';
                }

                // 选择了两个文件后，显示对比方式区域
                const modeSec = document.getElementById('compareModeSection');
                if (modeSec) {
                    const shouldShow = (selectedCount === 2);
                    modeSec.style.display = shouldShow ? 'block' : 'none';
                    // 当对比方式区显示出来时，根据当前模式刷新按钮显隐
                    if (shouldShow && typeof updateCompareModeUI === 'function') {
                        updateCompareModeUI();
                    }
                }

                // 当选择了两个文件且当前为“合并单元列对比”模式时，立即显示操作按钮并启用“开始对比”
                const mode = (document.querySelector('input[name="compare_mode"]:checked')?.value || 'key').trim();
                const actions = document.getElementById('actionButtons');
                const startBtn = document.getElementById('startCompareBtn');
                if (mode === 'merged_sublist') {
                    if (actions && selectedCount === 2) actions.style.display = 'block';
                    if (startBtn) {
                        startBtn.style.display = 'inline-block';
                        startBtn.disabled = (selectedCount !== 2);
                    }
                }
            } else {
                fileNamesDiv.style.display = 'none';
                if (countElement) {
                    countElement.textContent = '未选择文件';
                    countElement.className = 'file-count text-muted';
                }
                const modeSec = document.getElementById('compareModeSection');
                if (modeSec) modeSec.style.display = 'none';
                const actions = document.getElementById('actionButtons');
                if (actions) actions.style.display = 'none';
                
                // 隐藏结果摘要
                const resultSummary = document.getElementById('resultSummary');
                if (resultSummary) resultSummary.style.display = 'none';
            }
        }

        // 显示已选择的文件
        function displaySelectedFiles() {
            const fileNamesDiv = document.getElementById('fileNames');

            if (fileQueue.length > 0) {
                let fileNamesHtml = '<div><strong>已选择的文件：</strong></div><div class="selected-file-list">';
                fileQueue.forEach((file, index) => {
                    const cls = index === 0 ? 'file-1' : 'file-2';
                    const badgeCls = index === 0 ? 'bg-primary text-white' : 'bg-success text-white';
                    const label = `文件${index + 1}`;
                    fileNamesHtml += `
                        <div class="selected-file-item ${cls}">
                            <span class="badge ${badgeCls} source-badge">${label}</span>
                            ${file.name} (${formatFileSize(file.size)})
                            <button class="btn btn-sm btn-outline-secondary ms-2" title="取消选择" onclick="removeFile(${index})">×</button>
                        </div>`;
                });
                fileNamesHtml += '</div>';
                fileNamesDiv.innerHTML = fileNamesHtml;
                fileNamesDiv.style.display = 'block';
            } else {
                fileNamesDiv.style.display = 'none';
            }
        }

        // 移除文件
        function removeFile(index) {
            // 从队列中移除指定文件
            fileQueue.splice(index, 1);

            // 更新文件数量显示与列表
            updateFileCount();
            displaySelectedFiles();

            // 若没有文件则完全重置
            if (fileQueue.length === 0) {
                resetToUploadState();
                if (pickedFiles.length === 0) {
                    activeSource = null;
                }
                updateSourceUI();
                return;
            }

            // 仅剩一个文件：清理后续步骤，但保留已选文件展示
            document.getElementById('keyColumnSelect').style.display = 'none';
            document.getElementById('columnSelection').style.display = 'none';
            document.getElementById('result').style.display = 'none';
            document.getElementById('downloadButton').style.display = 'none';
            document.getElementById('uploadStatus').style.display = 'none';
            
            // 隐藏结果摘要
            const resultSummary = document.getElementById('resultSummary');
            if (resultSummary) resultSummary.style.display = 'none';

            headers = [];
            keyColumn = '';
            selectedColumns = [];
            updateSourceUI();
        }

        // 重置到上传文件状态
        function resetToUploadState() {
            // 隐藏后续步骤的UI元素
            document.getElementById('keyColumnSelect').style.display = 'none';
            document.getElementById('columnSelection').style.display = 'none';
            document.getElementById('result').style.display = 'none';
            document.getElementById('downloadButton').style.display = 'none';
            document.getElementById('uploadStatus').style.display = 'none';
            
            // 隐藏结果摘要
            const resultSummary = document.getElementById('resultSummary');
            if (resultSummary) resultSummary.style.display = 'none';

            // 重置变量
            headers = [];
            keyColumn = '';
            selectedColumns = [];
            pickedFileIds = [];
            pickedFiles = [];

            // 清空已渲染的表格
            document.getElementById('addedTable').querySelector('tbody').innerHTML = '';
            document.getElementById('deletedTable').querySelector('tbody').innerHTML = '';

            // 更新文件数量显示
            updateFileCount();
            const fileNamesDiv = document.getElementById('fileNames');
            if (fileNamesDiv) fileNamesDiv.style.display = 'none';
        }

        // 格式化文件大小
        function formatFileSize(bytes) {
            if (bytes === 0) return '0 Bytes';

            const k = 1024;
            const sizes = ['Bytes', 'KB', 'MB', 'GB'];
            const i = Math.floor(Math.log(bytes) / Math.log(k));

            return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
        }

        //页面刷新
        function refreshPage() {
            if (confirm('确定要重置数据吗？当前操作可能会丢失。')) {
                appRefreshPage();
            }
        }

        // 将CSS颜色转换为Excel RGB格式
        function cssColorToExcelRGB(cssColor) {
            // console.log('处理颜色:', cssColor); // 调试日志

            // 处理空值
            if (!cssColor || typeof cssColor !== 'string') {
                // console.log('无效颜色值，返回默认值: FF000000');
                return "FF000000"; // Excel默认黑色
            }

            // 处理rgb()和rgba()格式
            if (cssColor.startsWith('rgb')) {
                const match = cssColor.match(/\d+/g);
                if (match && match.length >= 3) {
                    const r = parseInt(match[0]).toString(16).padStart(2, '0');
                    const g = parseInt(match[1]).toString(16).padStart(2, '0');
                    const b = parseInt(match[2]).toString(16).padStart(2, '0');
                    // Excel颜色格式: AARRGGBB，AA是透明度
                    const argb = "FF" + r + g + b;
                    // console.log('转换结果:', argb);
                    return argb;
                }
            }

            // 处理#RRGGBB格式
            if (cssColor.startsWith('#')) {
                // 处理#RGB格式
                if (cssColor.length === 4) {
                    const r = cssColor[1] + cssColor[1];
                    const g = cssColor[2] + cssColor[2];
                    const b = cssColor[3] + cssColor[3];
                    const argb = "FF" + r + g + b;
                    // console.log('转换结果:', argb);
                    return argb;
                }

                // 处理#RRGGBB格式
                if (cssColor.length === 7) {
                    const rgb = cssColor.substring(1);
                    const argb = "FF" + rgb;
                    // console.log('转换结果:', argb);
                    return argb;
                }
            }

            // 处理颜色名称 - 扩展颜色映射表
            const colorMap = {
                'black': 'FF000000',
                'white': 'FFFFFFFF',
                'red': 'FFFF0000',
                'green': 'FF008000',
                'blue': 'FF0000FF',
                'yellow': 'FFFFFF00',
                'purple': 'FF800080',
                'gray': 'FF808080',
                'lightgray': 'FFD3D3D3',
                'grey': 'FF808080',
                'lightgrey': 'FFD3D3D3',
                'darkgray': 'FFA9A9A9',
                'darkgrey': 'FFA9A9A9',
                'orange': 'FFFFA500',
                'brown': 'FFA52A2A',
                'pink': 'FFFFC0CB',
                'cyan': 'FF00FFFF',
                'magenta': 'FFFF00FF',
                'lime': 'FF00FF00',
                'maroon': 'FF800000',
                'navy': 'FF000080',
                'olive': 'FF808000',
                'teal': 'FF008080',
                'silver': 'FFC0C0C0',
                'gold': 'FFFFD700',
                'indigo': 'FF4B0082',
                'violet': 'FFEE82EE',
                'aqua': 'FF00FFFF',
                'fuchsia': 'FFFF00FF',
                'darkblue': 'FF00008B',
                'darkgreen': 'FF006400',
                'darkred': 'FF8B0000'
            };

            if (colorMap[cssColor]) {
                // console.log('转换结果:', colorMap[cssColor]);
                return colorMap[cssColor];
            }

            // 默认返回黑色
            // console.log('未知颜色，返回默认值: FF000000');
            return "FF000000";
        }

        // 读取 CSRF Token（优先从 meta 标签）
        function getCsrfToken() {
            const meta = document.querySelector('meta[name="csrf-token"]');
            if (meta && meta.content) return meta.content;
            return '';
        }

        // 读取 Cookie（备用）
        function getCookie(name) {
            const value = `; ${document.cookie}`;
            const parts = value.split(`; ${name}=`);
            if (parts.length === 2) return parts.pop().split(';').shift();
            return '';
        }

        // 上传文件
        function uploadFiles() {
            if (fileQueue.length !== 2) {
                alert('请上传2个文件');
                return;
            }

            const formData = new FormData();
            fileQueue.forEach(file => {
                formData.append('files', file);
            });

            fetch('/get_headers', { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': getCsrfToken() || '' }, body: formData })
                .then(res => res.json())
                .then(data => {
                    if (data.success) {
                        // 检查两个文件的表头是否一致
                        if (!headersAreConsistent(data.headers_list)) {
                            alert('警告：两个文件的表头不一致！这可能导致对比结果不准确。');
                        }

                        headers = data.headers;
                        renderKeyColumnSelect(headers);
                        document.getElementById('uploadStatus').innerText = '文件上传成功';
                        document.getElementById('btnUpload').disabled = false; // 启用上传按钮
                    } else {
                        alert(data.error);
                    }
                })
                .catch(error => {
                    console.error('Error:', error);
                    alert('上传文件失败，请重试');
                });
        }

        // 检查两个文件的表头是否一致
        function headersAreConsistent(headersList) {
            if (headersList.length < 2) return true; // 如果不足两个文件，认为一致

            const firstHeaders = headersList[0];
            for (let i = 1; i < headersList.length; i++) {
                const currentHeaders = headersList[i];

                // 检查长度是否一致
                if (firstHeaders.length !== currentHeaders.length) {
                    // console.log('表头长度不一致', firstHeaders, currentHeaders);
                    return false;
                }

                // 检查每个表头项是否一致（顺序敏感）
                for (let j = 0; j < firstHeaders.length; j++) {
                    if (firstHeaders[j] !== currentHeaders[j]) {
                        // console.log('表头内容不一致', firstHeaders[j], currentHeaders[j]);
                        return false;
                    }
                }
            }

            return true;
        }

        // 渲染关键列下拉框
        function renderKeyColumnSelect(headers) {
            const select = document.getElementById('keyColumn');
            select.innerHTML = headers.map(h => `<option value="${h}">${h}</option>`).join('');
            document.getElementById('keyColumnSelect').style.display = 'block';
            // 关键列模式下，在未进入"下一步"前隐藏开始对比按钮
            const mode = (document.querySelector('input[name="compare_mode"]:checked')?.value || 'key').trim();
            if (mode === 'key') {
                const startBtn = document.getElementById('startCompareBtn');
                if (startBtn) {
                    startBtn.style.display = 'none';
                    startBtn.disabled = true;
                }
            }
        }

        // 显示列选择界面
        function showColumnSelection() {
            keyColumn = document.getElementById('keyColumn').value;
            if (!keyColumn) {
                alert('请选择关键列');
                return;
            }

            selectedColumns = [...headers];
            renderColumnSelection();
            document.getElementById('keyColumnSelect').style.display = 'none';
            document.getElementById('columnSelection').style.display = 'block';
            // 进入列选择后显示操作按钮容器，并启用开始对比
            const actions = document.getElementById('actionButtons');
            if (actions) actions.style.display = 'block';
            const startBtn = document.getElementById('startCompareBtn');
            if (startBtn) {
                startBtn.style.display = 'inline-block';
                startBtn.disabled = selectedColumns.length === 0;
            }
        }

        // 渲染列选择界面
        function renderColumnSelection() {
            const container = document.getElementById('columnCheckboxes');
            container.innerHTML = headers.map(header => `
                <label>
                    <input type="checkbox" name="column" value="${header}"
                           ${selectedColumns.includes(header) ? 'checked' : ''}
                           onchange="updateSelectedColumns()">
                    ${header}
                </label>
            `).join('');

            updateSelectAllCheckbox();
            // 更新开始对比按钮可用状态
            const startBtn = document.getElementById('startCompareBtn');
            if (startBtn) startBtn.disabled = selectedColumns.length === 0;
        }

        // 对比方式切换
        function updateCompareModeUI() {
            const mode = (document.querySelector('input[name="compare_mode"]:checked')?.value || 'key').trim();
            const selectedCount = (pickedFiles?.length || 0) + (fileQueue?.length || 0);
            
            if (mode === 'merged_sublist') {
                // 合并单元列模式：隐藏关键列与列选择
                document.getElementById('keyColumnSelect').style.display = 'none';
                document.getElementById('columnSelection').style.display = 'none';
                const actions = document.getElementById('actionButtons');
                if (actions && selectedCount === 2) {
                    actions.style.display = 'flex';
                    // 确保结果摘要被隐藏，直到用户点击开始对比
                    const resultSummary = document.getElementById('resultSummary');
                    if (resultSummary) resultSummary.style.display = 'none';
                }
                const startBtn = document.getElementById('startCompareBtn');
                if (startBtn) {
                    startBtn.style.display = 'inline-block';
                    startBtn.disabled = selectedCount !== 2;
                }
            } else {
                // 关键列模式：清理合并模式的数据，重新获取原始表头
                if (headers && headers.length > 0) {
                    // 如果headers中包含"回路合并"，说明之前使用了合并模式，需要重新获取原始表头
                    if (headers.includes('回路合并')) {
                        // 重新获取原始表头
                        if (pickedFileIds.length === 2) {
                            fetch('/api/file_headers', {
                                method: 'POST', 
                                credentials: 'same-origin', 
                                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() || '' },
                                body: JSON.stringify({ file_id_1: pickedFileIds[0], file_id_2: pickedFileIds[1] })
                            }).then(r => r.json()).then(data => {
                                if (data.success) {
                                    headers = data.headers || [];
                                    renderKeyColumnSelect(headers);
                                }
                            }).catch(err => console.error('重新获取表头失败:', err));
                        }
                    } else {
                        // 直接使用现有表头
                        renderKeyColumnSelect(headers);
                    }
                }
                // 关键列模式下，按钮显示由后续步骤控制（showColumnSelection函数）
                const actions = document.getElementById('actionButtons');
                if (actions) actions.style.display = 'none';
            }
        }
        // 绑定模式切换事件
        document.addEventListener('DOMContentLoaded', function(){
            document.querySelectorAll('input[name="compare_mode"]').forEach(r => {
                r.addEventListener('change', function(){
                    // 切换对比方式时，清空多文件对比的结果，避免叠加显示
                    if (typeof clearMultiCompareUI === 'function') clearMultiCompareUI();
                    updateCompareModeUI();
                });
            });
        });

        // 绑定"从文件管理选择"按钮，避免依赖全局函数名
        document.addEventListener('DOMContentLoaded', function(){
            const pickBtn = document.getElementById('btnPickFromServer');
            if (pickBtn) pickBtn.addEventListener('click', function(){
                if (typeof clearMultiCompareUI === 'function') clearMultiCompareUI();
                if (typeof openFilePickerModal === 'function') {
                    openFilePickerModal();
                } else {
                    alert('功能脚本尚未加载完成，请稍后重试或刷新页面');
                }
            });
            
            // 绑定本地文件选择按钮
            const localBtn = document.getElementById('btnChooseLocal');
            if (localBtn) localBtn.addEventListener('click', function(){
                if (typeof clearMultiCompareUI === 'function') clearMultiCompareUI();
                if (typeof selectLocalFiles === 'function') {
                    selectLocalFiles();
                } else {
                    alert('功能脚本尚未加载完成，请稍后重试或刷新页面');
                }
            });
        });

        // 更新选中的列
        function updateSelectedColumns() {
            selectedColumns = Array.from(
                document.querySelectorAll('input[name="column"]:checked')
            ).map(checkbox => checkbox.value);

            updateSelectAllCheckbox();
        }

        // 更新全选复选框状态
        function updateSelectAllCheckbox() {
            const allColumns = document.querySelectorAll('input[name="column"]');
            const checkedColumns = document.querySelectorAll('input[name="column"]:checked');
            document.getElementById('selectAllColumns').checked =
                allColumns.length > 0 && allColumns.length === checkedColumns.length;
        }

        // 切换全选/取消全选
        function toggleSelectAllColumns() {
            const isChecked = document.getElementById('selectAllColumns').checked;
            document.querySelectorAll('input[name="column"]').forEach(checkbox => {
                checkbox.checked = isChecked;
            });

            updateSelectedColumns();
        }

        // 开始对比
        function startCompare() {
            let mode = (document.querySelector('input[name="compare_mode"]:checked')?.value || 'key').trim();
            // 兜底：直接检查合并模式的单选是否被选中，避免因DOM状态不同步导致误判
            const mergedRadio = document.querySelector('input[name="compare_mode"][value="merged_sublist"]');
            if (mergedRadio && mergedRadio.checked) {
                mode = 'merged_sublist';
            }
            if (mode === 'key' && selectedColumns.length === 0) {
                alert('请至少选择一列进行对比');
                return;
            }

            const usePicked = pickedFileIds.length === 2 && fileQueue.length === 0;

            const comparePromise = usePicked
                ? fetch('/api/file_compare', {
                      method: 'POST',
                      credentials: 'same-origin',
                      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() || '' },
                      body: JSON.stringify({
                          file_id_1: pickedFileIds[0],
                          file_id_2: pickedFileIds[1],
                          compare_mode: mode,
                          key_column: mode === 'key' ? keyColumn : undefined,
                          compare_columns: mode === 'key' ? selectedColumns : undefined
                      })
                  }).then(r => r.json())
                : (function(){
                      const formData = new FormData();
                      fileQueue.forEach(file => formData.append('files', file));
                      formData.append('compare_mode', mode);
                      if (mode === 'key') {
                        formData.append('key_column', keyColumn);
                        selectedColumns.forEach(c => formData.append('compare_columns', c));
                      }
                      return fetch('/batch_compare', { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': getCsrfToken() || '' }, body: formData }).then(r => r.json());
                  })();

            comparePromise
                .then(data => {
                    if (data.success) {
                        // 获取SubPno值用于文件名（从已选文件时使用文件名）
                        const n1 = data.result.file_names?.[0] || (fileQueue[0]?.name || '文件1');
                        const n2 = data.result.file_names?.[1] || (fileQueue[1]?.name || '文件2');
                        lastFileNames = [n1, n2];
                        getFirstSubPno(n1, n2)
                            .then(subPnoData => {
                                if (subPnoData.success) {
                                    subPno1 = subPnoData.subPno1 || '';
                                    subPno2 = subPnoData.subPno2 || '';
                                }

                                renderResult(data.result);
                                document.getElementById('result').style.display = 'block';
                                // 显示下载按钮和结果摘要
                                const actionButtons = document.getElementById('actionButtons');
                                const downloadButton = document.getElementById('downloadButton');
                                if (actionButtons) {
                                    actionButtons.style.display = 'flex';
                                }
                                if (downloadButton) {
                                    downloadButton.style.display = 'inline-block';
                                }
                                // 延迟更新结果摘要，确保表格已渲染
                                setTimeout(() => updateResultSummary(data.result), 150);
                                // 初始化滚动同步
                                initScrollSync();
                            })
                            .catch(error => {
                                // console.error('获取SubPno失败:', error);
                                renderResult(data.result);
                                document.getElementById('result').style.display = 'block';
                                // 显示下载按钮和结果摘要
                                const actionButtons = document.getElementById('actionButtons');
                                const downloadButton = document.getElementById('downloadButton');
                                if (actionButtons) {
                                    actionButtons.style.display = 'flex';
                                }
                                if (downloadButton) {
                                    downloadButton.style.display = 'inline-block';
                                }
                                // 延迟更新结果摘要，确保表格已渲染
                                setTimeout(() => updateResultSummary(data.result), 150);
                                // 初始化滚动同步
                                initScrollSync();
                            });
                    } else {
                        alert(data.error);
                    }
                })
                .catch(error => {
                    console.error('Error:', error);
                    alert('对比失败，请重试');
                });
        }
        // 打开文件选择模态
        function openFilePickerModal() {
            if (fileQueue.length > 0) {
                const ok = confirm('当前已选择"本地文件"的文件，切换为已上传文件将清空已选。是否继续？');
                if (!ok) return;
                clearSelections();
            }
            pickedFileIds = [];
            pickedFiles = [];
            document.getElementById('fileSearchInput').value = '';
            const typeSel = document.getElementById('fileTypeSelect');
            if (typeSel) typeSel.value = '';
            const perSel = document.getElementById('filePickerPerPage');
            if (perSel) perSel.value = '10';
            searchFiles(1);
            const m = new bootstrap.Modal(document.getElementById('filePickerModal'));
            m.show();
            updateFilePickerSelectedSummary();
            const inp = document.getElementById('fileSearchInput');
            if (inp) {
                inp.onkeydown = function(e) {
                    if (e.key === 'Enter') {
                        e.preventDefault();
                        searchFiles(1);
                    }
                };
                inp.focus();
            }
        }
        // 兼容内联调用
        window.openFilePickerModal = openFilePickerModal;

        // 清空搜索框并刷新列表
        function clearSearch() {
            const inp = document.getElementById('fileSearchInput');
            inp.value = '';
            inp.focus();
            // 立即刷新为未过滤结果
            searchFiles(1);
        }

        // 重置搜索（清空关键字、类型，恢复每页数量）
        function resetSearch() {
            document.getElementById('fileSearchInput').value = '';
            const typeSel = document.getElementById('fileTypeSelect');
            if (typeSel) typeSel.value = '';
            const perSel = document.getElementById('filePickerPerPage');
            if (perSel) perSel.value = '10';
            searchFiles(1);
        }

        // 搜索并分页加载文件
        function searchFiles(page) {
            const q = document.getElementById('fileSearchInput').value.trim();
            const per = parseInt(document.getElementById('filePickerPerPage').value || '10');
            const ftype = (document.getElementById('fileTypeSelect')?.value || '').trim();
            const url = new URL('/api/files', window.location.origin);
            url.searchParams.set('page', page);
            url.searchParams.set('per_page', per);
            if (q) url.searchParams.set('search', q);
            if (ftype) url.searchParams.set('type', ftype);

            fetch(url.toString(), { credentials: 'same-origin' })
                .then(r => r.json())
                .then(data => {
                    if (!data.success) { alert(data.error || '获取文件失败'); return; }
                    renderFilePickerTable(data.items || []);
                    renderFilePickerPagination(data.pagination || {});
                })
                .catch(err => alert('获取文件失败: ' + err.message));
        }

        function renderFilePickerTable(items) {
            const tbody = document.getElementById('filePickerTableBody');
            tbody.innerHTML = (items || []).map(f => `
                <tr class="${f.is_frozen ? 'table-warning' : ''}">
                    <td><input type="checkbox" class="form-check-input" value="${f.id}"
                        data-filename="${f.filename}"
                        data-filesize="${f.filesize || 0}"
                        data-upload-time="${f.upload_time || ''}"
                        onchange="togglePick(this)"></td>
                    <td>${f.filename}${f.is_frozen ? ' <span class="badge bg-warning text-dark" title="已冻结归档（只读，仅用于对比查看）"><i class="fa fa-lock"></i> 冻结</span>' : ''}</td>
                    <td>${formatFileSize(f.filesize || 0)}</td>
                    <td>${f.upload_time || ''}</td>
                </tr>
            `).join('');
            updateFilePickerSelectedSummary();
        }

        function renderFilePickerPagination(p) {
            const ul = document.getElementById('filePickerPagination');
            const page = p.page || 1;
            const pages = p.total_pages || 1;
            const html = [];
            const mk = (num, dis, act, lab) => `<li class="page-item ${dis? 'disabled':''} ${act? 'active':''}"><a class="page-link" href="#" onclick="event.preventDefault(); searchFiles(${num});">${lab ?? num}</a></li>`;
            html.push(mk(Math.max(1, page-1), page<=1, false, '&laquo;'));
            for (let i=Math.max(1,page-2); i<=Math.min(pages,page+2); i++) html.push(mk(i,false,i===page));
            html.push(mk(Math.min(pages, page+1), page>=pages, false, '&raquo;'));
            ul.innerHTML = html.join('');
        }

        function togglePick(cb){
            const id = parseInt(cb.value);
            const meta = {
                id: id,
                filename: cb.getAttribute('data-filename') || '',
                filesize: parseInt(cb.getAttribute('data-filesize') || '0'),
                upload_time: cb.getAttribute('data-upload-time') || ''
            };
            if (cb.checked) {
                if (pickedFileIds.length >= 2) { cb.checked = false; alert('最多选择两个文件'); return; }
                if (!pickedFileIds.includes(id)) pickedFileIds.push(id);
                if (!pickedFiles.find(x => x.id === id)) pickedFiles.push(meta);
            } else {
                pickedFileIds = pickedFileIds.filter(x => x !== id);
                pickedFiles = pickedFiles.filter(x => x.id !== id);
            }
            updateFilePickerSelectedSummary();
        }

        function updateFilePickerSelectedSummary() {
            const el = document.getElementById('filePickerSelected');
            if (!el) return;
            if (pickedFiles.length === 0) {
                el.textContent = '未选择文件';
                return;
            }
            let html = '<div><strong>已选择：</strong></div><div class="selected-file-list">';
            pickedFiles.forEach((f, idx) => {
                const cls = idx === 0 ? 'file-1' : 'file-2';
                const badgeCls = idx === 0 ? 'bg-primary text-white' : 'bg-success text-white';
                const label = `文件${idx + 1}`;
                html += `<div class="selected-file-item ${cls}"><span class="badge ${badgeCls} source-badge">${label}</span>${f.filename} (${formatFileSize(f.filesize)}) <button class="btn btn-sm btn-outline-secondary ms-2" title="取消选择" onclick="cancelPickedFile(${idx})">×</button></div>`;
            });
            html += '</div>';
            el.innerHTML = html;
        }

        function displayPickedFiles(){
            const fileNamesDiv = document.getElementById('fileNames');
            const countElement = document.getElementById('fileCount');
            // 兼容两种来源：已上传文件(pickedFiles) 与 本地选择(fileQueue)
            const selectedCount = (pickedFiles?.length || 0) + (fileQueue?.length || 0);
            if (selectedCount > 0) {
                let html = '<div><strong>已选择的文件：</strong></div><div class="selected-file-list">';
                // 先渲染 pickedFiles
                pickedFiles.forEach((f, idx) => {
                    const cls = idx === 0 ? 'file-1' : 'file-2';
                    const badgeCls = idx === 0 ? 'bg-primary text-white' : 'bg-success text-white';
                    const label = `文件${idx + 1}`;
                    html += `<div class="selected-file-item ${cls}"><span class="badge ${badgeCls} source-badge">${label}</span>${f.filename} (${formatFileSize(f.filesize)}) <button class="btn btn-sm btn-outline-secondary ms-2" title="取消选择" onclick="cancelPickedFile(${idx})">×</button></div>`;
                });
                // 再渲染本地上传队列（仅展示名称和大小）
                if (fileQueue && fileQueue.length > 0) {
                    fileQueue.forEach((f, idx) => {
                        const labelIdx = pickedFiles.length + idx;
                        const cls = labelIdx === 0 ? 'file-1' : 'file-2';
                        const badgeCls = labelIdx === 0 ? 'bg-primary text-white' : 'bg-success text-white';
                        const label = `文件${labelIdx + 1}`;
                        html += `<div class="selected-file-item ${cls}"><span class="badge ${badgeCls} source-badge">${label}</span>${(f.name||'未命名')} (${formatFileSize(f.size||0)})</div>`;
                    });
                }
                html += '</div>';
                fileNamesDiv.innerHTML = html;
                fileNamesDiv.style.display = 'block';
                if (countElement) {
                    countElement.textContent = `已选择 ${Math.min(selectedCount,2)} 个文件`;
                    countElement.className = 'file-count text-success';
                }

                // 选择了两个文件后，启用"开始对比"按钮，并显示对比方式区域
                const startBtn = document.getElementById('startCompareBtn');
                if (startBtn) startBtn.disabled = (selectedCount !== 2);
                const modeSec = document.getElementById('compareModeSection');
                if (modeSec) {
                    const shouldShow = (selectedCount === 2);
                    const before = modeSec.style.display;
                    modeSec.style.display = shouldShow ? 'block' : 'none';
                    // 当对比方式区新显示出来时，立刻根据当前模式刷新按钮显隐
                    if (shouldShow && before !== 'block' && typeof updateCompareModeUI === 'function') {
                        updateCompareModeUI();
                    }
                }
                // 兜底：只要已选满两份，强制显示操作按钮容器；并设置"开始对比"可用状态
                const actions = document.getElementById('actionButtons');
                if (actions) actions.style.display = (selectedCount === 2 ? 'block' : 'none');
                // 注意：这里不需要重复声明startBtn，使用上面已经声明的变量
                if (startBtn) startBtn.disabled = (selectedCount !== 2);
                // 合并单元列对比模式：本地文件选择完成后也应立即显示操作按钮
                const mode = (document.querySelector('input[name="compare_mode"]:checked')?.value || 'key').trim();
                if (actions && selectedCount === 2 && mode === 'merged_sublist') actions.style.display = 'block';
            } else {
                fileNamesDiv.style.display = 'none';
                if (countElement) {
                    countElement.textContent = '未选择文件';
                    countElement.className = 'file-count text-muted';
                }
                const startBtn = document.getElementById('startCompareBtn');
                if (startBtn) startBtn.disabled = true;
                const modeSec = document.getElementById('compareModeSection');
                if (modeSec) modeSec.style.display = 'none';
                const actions = document.getElementById('actionButtons');
                if (actions) actions.style.display = 'none';
            }
        }

        function cancelPickedFile(index) {
            if (index < 0 || index >= pickedFiles.length) return;
            const removed = pickedFiles.splice(index, 1)[0];
            if (removed && removed.id != null) {
                pickedFileIds = pickedFileIds.filter(id => id !== removed.id);
                const cb = document.querySelector(`#filePickerTableBody input.form-check-input[value="${removed.id}"]`);
                if (cb) cb.checked = false;
            }
            if (pickedFiles.length === 0) {
                // 清空上方展示与计数
                const fileNamesDiv = document.getElementById('fileNames');
                const countElement = document.getElementById('fileCount');
                if (fileNamesDiv) fileNamesDiv.style.display = 'none';
                if (countElement) { countElement.textContent = '未选择文件'; countElement.className = 'file-count text-muted'; }
                // 完全回到初始状态
                resetToUploadState();
                activeSource = null;
                updateSourceUI();
                document.getElementById('btnUpload').disabled = true; // 禁用上传按钮
            }
            updateFilePickerSelectedSummary();
            displayPickedFiles();
        }

        function confirmPickedFiles(){
            if (pickedFileIds.length !== 2) { alert('请先选择两份文件'); return; }
            // 取表头
            fetch('/api/file_headers', {
                method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() || '' },
                body: JSON.stringify({ file_id_1: pickedFileIds[0], file_id_2: pickedFileIds[1] })
            }).then(r => r.json()).then(data => {
                if (!data.success) { alert(data.error || '获取表头失败'); return; }
                headers = data.headers || [];
                renderKeyColumnSelect(headers);
                document.getElementById('uploadStatus').innerText = '已选择文件';
                const mEl = document.getElementById('filePickerModal');
                const modal = bootstrap.Modal.getInstance(mEl);
                modal && modal.hide();
                // 清理本地上传队列，使用 picked 路径
                fileQueue = [];
                displayPickedFiles();
                document.getElementById('btnUpload').disabled = false; // 启用上传按钮
                // 仅当真正确认并拿到表头后才标记来源
                activeSource = 'server';
                updateSourceUI();
                // 启用开始对比按钮，并根据模式刷新UI
                const startBtn = document.getElementById('startCompareBtn');
                if (startBtn) startBtn.disabled = (pickedFiles.length !== 2);
                if (typeof updateCompareModeUI === 'function') updateCompareModeUI();
            }).catch(err => alert('获取表头失败: ' + err.message));
        }

        // 获取第一个SubPno值
        function getFirstSubPno(file1Name, file2Name) {
            const formData = new FormData();
            formData.append('file1Name', file1Name);
            formData.append('file2Name', file2Name);

            return fetch('/get_first_subpno', {
                method: 'POST',
                body: formData // 注意：不要设置 Content-Type，让浏览器自动处理
            })
            .then(res => res.json())
            .catch(error => {
                // console.error('获取SubPno时出错:', error);
                throw error;
            });
        }

        // 更新结果摘要
        function updateResultSummary(result) {
            // 从表格中获取实际的行数
            const addedTable = document.getElementById('addedTable');
            const deletedTable = document.getElementById('deletedTable');
            const addedRows = addedTable ? Array.from(addedTable.querySelectorAll('tbody tr')) : [];
            const deletedRows = deletedTable ? Array.from(deletedTable.querySelectorAll('tbody tr')) : [];
            
            const addedCount = addedRows.length;
            const deletedCount = deletedRows.length;
            
            // 获取文件名
            const label1Raw = (result && result.file_names && result.file_names[0]) ? result.file_names[0] : (fileQueue[0]?.name || '文件1');
            const label2Raw = (result && result.file_names && result.file_names[1]) ? result.file_names[1] : (fileQueue[1]?.name || '文件2');
            const label1 = formatHeaderFilename(label1Raw);
            const label2 = formatHeaderFilename(label2Raw);
            
            const resultSummary = document.getElementById('resultSummary');
            const addedCountEl = document.querySelector('.added-count');
            const deletedCountEl = document.querySelector('.deleted-count');
            
            if (resultSummary && addedCountEl && deletedCountEl) {
                addedCountEl.textContent = addedCount;
                deletedCountEl.textContent = deletedCount;
                
                // 更新文件名显示
                const resultSummaryText = document.querySelector('.result-summary-text');
                if (resultSummaryText) {
                    resultSummaryText.textContent = `对比结果（${label2} vs ${label1}）：`;
                }
                
                resultSummary.style.display = 'block';
            }
        }

        // 渲染结果
        function renderResult(result) {
            // 如果是合并单元列对比，先把合并串解析为行对象
            if (result && result.mode === 'merged_sublist') {
                // 为合并模式创建临时的headers副本，避免影响全局headers
                const mergedHeaders = Array.isArray(result.headers) ? result.headers.slice() : [];
                // 仅以"回路合并"作为比较与高亮的关键列，其他列仅展示不参与比较
                const mergedHeader = '回路合并';
                const mergedKeyColumn = mergedHeaders.includes(mergedHeader) ? mergedHeader : (mergedHeaders[0] || mergedHeader);
                // 后端直接返回了行对象数组
                result.added = Array.isArray(result.added_rows) ? result.added_rows : [];
                result.deleted = Array.isArray(result.deleted_rows) ? result.deleted_rows : [];
                // 仅选择回路合并一列用于高亮，避免对其他列做逐格对比
                const mergedSelectedColumns = [mergedKeyColumn];
                
                // 使用临时变量进行渲染
                const originalHeaders = headers;
                const originalKeyColumn = keyColumn;
                const originalSelectedColumns = selectedColumns;
                
                headers = mergedHeaders;
                keyColumn = mergedKeyColumn;
                selectedColumns = mergedSelectedColumns;
                
                // 渲染完成后恢复原始值
                setTimeout(() => {
                    headers = originalHeaders;
                    keyColumn = originalKeyColumn;
                    selectedColumns = originalSelectedColumns;
                }, 100);
            }
            const modeNow = (document.querySelector('input[name="compare_mode"]:checked')?.value || 'key').trim();
            const addedKeyValues = result.added.map(row => row[keyColumn]);
            const deletedKeyValues = result.deleted.map(row => row[keyColumn]);
            const commonKeyValues = addedKeyValues.filter(value => deletedKeyValues.includes(value));
            // 用于着色显示的“公共值”，合并模式下按 Circuit 来决定紫色/蓝色
            let commonDisplayValues = commonKeyValues;
            if (modeNow === 'merged_sublist') {
                const addedCircuits = result.added.map(row => row['Circuit']);
                const deletedCircuits = result.deleted.map(row => row['Circuit']);
                commonDisplayValues = addedCircuits.filter(v => deletedCircuits.includes(v));
            }
            // 记录最近一次数量供导出使用
            try {
                lastAddedCount = Array.isArray(result.added) ? result.added.length : 0;
                lastDeletedCount = Array.isArray(result.deleted) ? result.deleted.length : 0;
            } catch (_) { lastAddedCount = 0; lastDeletedCount = 0; }

            // 动态更新"增加/删除"标题，标注相对关系和数量
            try {
                const label1Raw = (result.file_names && result.file_names[0]) ? result.file_names[0] : (fileQueue[0]?.name || '文件1');
                const label2Raw = (result.file_names && result.file_names[1]) ? result.file_names[1] : (fileQueue[1]?.name || '文件2');
                const label1 = formatHeaderFilename(label1Raw);
                const label2 = formatHeaderFilename(label2Raw);
                const addedCount = Array.isArray(result.added) ? result.added.length : 0;
                const deletedCount = Array.isArray(result.deleted) ? result.deleted.length : 0;
                const addedLabelEl = document.getElementById('addedHeaderLabel');
                const deletedLabelEl = document.getElementById('deletedHeaderLabel');
                if (addedLabelEl) addedLabelEl.innerHTML = `增加（<span class="badge bg-success me-1">文件2</span><span class="file-label" title="${escapeHtml(label2Raw)}">${escapeHtml(label2)}</span> 相对于 <span class="badge bg-primary ms-2 me-1">文件1</span><span class="file-label" title="${escapeHtml(label1Raw)}">${escapeHtml(label1)}</span>）<span class="count-badge added">${addedCount} 条</span>`;
                if (deletedLabelEl) deletedLabelEl.innerHTML = `减少（<span class="badge bg-success me-1">文件2</span><span class="file-label" title="${escapeHtml(label2Raw)}">${escapeHtml(label2)}</span> 相对于 <span class="badge bg-primary ms-2 me-1">文件1</span><span class="file-label" title="${escapeHtml(label1Raw)}">${escapeHtml(label1)}</span>）<span class="count-badge deleted">${deletedCount} 条</span>`;
            } catch (e) { /* 忽略标题更新错误 */ }

            // 渲染参考表格（包含所有数据，用于计算列宽）
            renderReferenceTable(result.added.concat(result.deleted), commonDisplayValues);

            // 渲染增加表格
            renderTable('addedTable', result.added, 'added', commonDisplayValues, result.deleted);

            // 渲染删除表格
            renderTable('deletedTable', result.deleted, 'deleted', commonDisplayValues, result.added);

            // 同步列宽
            setTimeout(() => {
                syncTableColumnWidths();
                // 在表格渲染完成后更新结果摘要
                updateResultSummary(result);
            }, 100); // 延迟执行以确保表格已完全渲染
        }

        function escapeHtml(str) {
            if (str == null) return '';
            return String(str)
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#39;');
        }

        function formatHeaderFilename(name) {
            if (!name) return '';
            // 去掉扩展名
            const dot = name.lastIndexOf('.');
            const base = dot > 0 ? name.slice(0, dot) : name;
            return base;
        }

        // 渲染参考表格（用于计算列宽）
        function renderReferenceTable(data, commonKeyValues) {
            const table = document.getElementById('referenceTable');
            const thead = table.querySelector('thead');
            const tbody = table.querySelector('tbody');

            // 表头
            thead.innerHTML = `<tr>${headers.map(h => `<th>${h}</th>`).join('')}</tr>`;

            // 内容
            tbody.innerHTML = data.map(row => {
                const mode = (document.querySelector('input[name="compare_mode"]:checked')?.value || 'key').trim();
                const displayKey = (mode === 'merged_sublist') ? 'Circuit' : keyColumn;
                const keyColumnValue = row[displayKey];
                const isCommonKey = commonKeyValues.includes(keyColumnValue);

                return `
                    <tr>
                        ${headers.map(h => {
                            if (h === displayKey) {
                                return isCommonKey
                                    ? `<td>${row[h] ?? ''}</td>`
                                    : `<td>${row[h] ?? ''}</td>`;
                            } else {
                                return `<td>${row[h] ?? ''}</td>`;
                            }
                        }).join('')}
                    </tr>
                `;
            }).join('');
        }

        // 渲染单个表格
        function renderTable(tableId, data, tableClass, commonKeyValues, otherTableData) {
            const table = document.getElementById(tableId);
            const thead = table.querySelector('thead');
            const tbody = table.querySelector('tbody');

            // 表头
            thead.innerHTML = `<tr>${headers.map(h => `<th>${h}</th>`).join('')}</tr>`;

            // 内容
            tbody.innerHTML = data.map(row => {
                const mode = (document.querySelector('input[name="compare_mode"]:checked')?.value || 'key').trim();
                const displayKey = (mode === 'merged_sublist') ? 'Circuit' : keyColumn;
                const keyColumnValue = row[displayKey];
                const isCommonKey = commonKeyValues.includes(keyColumnValue);

                return `
                    <tr class="${tableClass}">
                        ${headers.map(h => {
                            if (h === displayKey) {
                                return isCommonKey
                                    ? `<td class="key-column-purple">${row[h] ?? ''}</td>`
                                    : `<td class="key-column">${row[h] ?? ''}</td>`;
                            } else {
                                return `<td title="${row[h] ?? ''}">${row[h] ?? ''}</td>`;
                            }
                        }).join('')}
                    </tr>
                `;
            }).join('');

            highlightDiffCells(tableId, data, otherTableData);
        }

        // 高亮差异单元格
        function highlightDiffCells(tableId, currentTableData, otherTableData) {
            const table = document.getElementById(tableId);
            const rows = table.querySelectorAll('tbody tr');
            const otherTableMap = {};

            const mode = (document.querySelector('input[name="compare_mode"]:checked')?.value || 'key').trim();
            const compareAll = (mode === 'merged_sublist');
            const displayKey = (compareAll ? 'Circuit' : keyColumn);

            otherTableData.forEach(row => {
                const mapKey = (row && row[displayKey] != null) ? row[displayKey] : row[keyColumn];
                otherTableMap[mapKey] = row;
            });

            // 合并单元列模式需要比较所有列；关键列模式只比较被选中的列
            // mode/compareAll/displayKey 已在上方定义

            rows.forEach(row => {
                const keyColIndex = headers.indexOf(displayKey);
                const keyColumnValue = (keyColIndex >= 0 && row.cells[keyColIndex]) ? row.cells[keyColIndex].textContent : '';
                const otherRow = otherTableMap[keyColumnValue];

                if (otherRow) {
                    for (let i = 0; i < headers.length; i++) {
                        const header = headers[i];
                        if (header === keyColumn) continue;
                        if (!compareAll && !selectedColumns.includes(header)) continue;

                        const currentCell = row.cells[i];
                        const currentValue = currentCell.textContent;
                        const otherValue = otherRow[header] ?? '';

                        if (currentValue !== otherValue) {
                            currentCell.classList.add('diff-cell');
                        }
                    }
                }
            });
        }

        // 同步表格列宽
        function syncTableColumnWidths() {
            const referenceTable = document.getElementById('referenceTable');
            const addedTable = document.getElementById('addedTable');
            const deletedTable = document.getElementById('deletedTable');

            // 获取参考表格的列宽
            const referenceThs = referenceTable.querySelectorAll('th');
            const columnWidths = Array.from(referenceThs).map(th => {
                // 确保列宽至少为100px，同时考虑内容宽度
                return Math.max(th.offsetWidth, 100);
            });

            // 应用到两个表格
            [addedTable, deletedTable].forEach(table => {
                const ths = table.querySelectorAll('th');
                columnWidths.forEach((width, index) => {
                    if (ths[index]) {
                        ths[index].style.minWidth = `${width}px`;
                        ths[index].style.maxWidth = `${Math.min(width * 2, 300)}px`;

                        // 应用到所有单元格
                        table.querySelectorAll(`tbody td:nth-child(${index + 1})`).forEach(td => {
                            td.style.minWidth = `${width}px`;
                            td.style.maxWidth = `${Math.min(width * 2, 300)}px`;
                        });
                    }
                });
            });

            // 显示下载按钮
            const actionButtons = document.getElementById('actionButtons');
            const downloadButton = document.getElementById('downloadButton');
            if (actionButtons) {
                actionButtons.style.display = 'flex';
            }
            if (downloadButton) {
                downloadButton.style.display = 'inline-block';
            }
        }

        // 下载结果
        async function downloadResult() {
            try {
                // 显示加载提示
                showLoadingMessage();
                
                // 确保 ExcelJS 已加载
                await loadExcelJS();
                // 确保 FileSaver 已加载
                await loadFileSaver();
                
                // 隐藏加载提示
                hideLoadingMessage();
                
                // 创建工作簿
                const workbook = new ExcelJS.Workbook();
                workbook.creator = 'Excel差异对比工具';
                workbook.lastModifiedBy = '用户';
                workbook.created = new Date();
                workbook.modified = new Date();

                // 1. 创建增加和删除回路合并工作表
                createCombinedSheet(workbook);

                // 2. 创建修改回路工作表
                createModifiedSheet(workbook);

                // 3. 创建修改详情工作表
                createDetailsSheet(workbook);

                // 生成文件名
                const headerLabels = getExcelHeaderLabels();
                const filename = `数据对比结果_${headerLabels[0]}_对_${headerLabels[1]}_${new Date().getTime()}.xlsx`;

                // 生成Excel文件并下载
                workbook.xlsx.writeBuffer()
                    .then(buffer => {
                        const blob = new Blob([buffer], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
                        saveAs(blob, filename);
                    })
                    .catch(error => {
                        console.error('生成Excel文件时出错:', error);
                        alert('生成Excel文件时出错: ' + error.message);
                    });

            } catch (error) {
                console.error('下载过程中发生错误:', error);
                alert('下载过程中发生错误: ' + error.message);
            }
        }

        // 多文件对比逻辑
        (function(){
            const modalEl = document.getElementById('multiCompareModal');
            const btnCompare = document.getElementById('btnDoMultiCompare');
            const resultBox = document.getElementById('multiCompareResult');
            const baselineText = document.getElementById('multiBaseline');
            const sumBox = document.getElementById('multiSummary');
            const addBox = document.getElementById('multiAdded');
            const remBox = document.getElementById('multiRemoved');
            const modBox = document.getElementById('multiModified');
            let lastPayload = null;
            let multiSelectedFiles = [];
            // 记录左侧文件总数，避免因DOM尚未渲染导致“共 N 个文件”显示为0
            let multiFilesTotal = 0;
            let multiCurrentPage = 1;
            
            // 检查模态框是否完全准备好
            function isModalReady() {
                const modal = document.getElementById('multiCompareModal');
                const baselineList = document.getElementById('multiBaselineList');
                const multiBaselineSearch = document.getElementById('multiBaselineSearch');
                const multiBaselineMenu = document.getElementById('multiBaselineMenu');
                const multiSelectedFilesDiv = document.getElementById('multiSelectedFiles');
                
                // 检查模态框是否存在（不一定需要show类）
                const modalExists = modal !== null;
                // 检查必要的DOM元素是否存在
                const elementsExist = baselineList && multiBaselineSearch && multiBaselineMenu && multiSelectedFilesDiv;
                
                console.log('Modal ready check:', {
                    modalExists,
                    modalShow: modal ? modal.classList.contains('show') : false,
                    elementsExist,
                    baselineList: !!baselineList,
                    multiBaselineSearch: !!multiBaselineSearch,
                    multiBaselineMenu: !!multiBaselineMenu,
                    multiSelectedFilesDiv: !!multiSelectedFilesDiv,
                    baselineListParent: baselineList ? baselineList.parentElement : null,
                    baselineListParentId: baselineList && baselineList.parentElement ? baselineList.parentElement.id : null
                });
                
                // 只要模态框存在且必要的DOM元素存在即可，不一定需要show类
                return modalExists && elementsExist;
            }
            
            // 等待DOM元素准备好
            function waitForElement(elementId, maxWaitTime = 2000) {
                return new Promise((resolve, reject) => {
                    const startTime = Date.now();
                    
                    function checkElement() {
                        const element = document.getElementById(elementId);
                        if (element) {
                            resolve(element);
                            return;
                        }
                        
                        if (Date.now() - startTime > maxWaitTime) {
                            reject(new Error(`Element ${elementId} not found after ${maxWaitTime}ms`));
                            return;
                        }
                        
                        setTimeout(checkElement, 50);
                    }
                    
                    checkElement();
                });
            }
            
            // 备用方案：尝试更新已选文件显示
            function tryUpdateSelectedFilesDisplay() {
                console.log('Trying fallback update for selected files display...');
                const selectedDiv = document.getElementById('multiSelectedFiles');
                
                if (!selectedDiv) {
                    console.error('multiSelectedFiles div not found for fallback update');
                    return;
                }
                
                if (multiSelectedFiles.length === 0) {
                    selectedDiv.innerHTML = '<div class="text-muted">请从左侧选择SubList文件</div>';
                } else {
                    selectedDiv.innerHTML = multiSelectedFiles.map(file => 
                        `<div class="d-flex justify-content-between align-items-center mb-1">
                            <span>${file.filename}</span>
                            <button class="btn btn-sm btn-outline-danger" onclick="removeMultiFile(${file.id})">×</button>
                        </div>`
                    ).join('');
                }
                
                console.log('Fallback update completed');
                
                // 延迟更新基准文件菜单，确保模态框已显示
                setTimeout(() => {
                    tryUpdateBaselineMenu();
                }, 300);
            }
            
            // 备用方案：尝试更新基准文件菜单
            function tryUpdateBaselineMenu() {
                console.log('Trying fallback update for baseline menu...');
                console.log('Current multiSelectedFiles:', multiSelectedFiles);
                
                // 首先尝试直接获取元素
                const baselineList = document.getElementById('multiBaselineList');
                if (baselineList) {
                    console.log('multiBaselineList element found directly, updating immediately...');
                    updateBaselineMenuContent(baselineList);
                    return;
                }
                
                console.log('multiBaselineList not found directly, using wait mechanism...');
                
                // 使用等待机制确保元素存在
                waitForElement('multiBaselineList', 1000)
                    .then(baselineList => {
                        console.log('multiBaselineList element found via wait, updating menu...');
                        updateBaselineMenuContent(baselineList);
                    })
                    .catch(error => {
                        console.error('Failed to wait for multiBaselineList element:', error);
                        // 如果等待失败，使用传统重试机制
                        if (typeof tryUpdateBaselineMenu.retryCount === 'undefined') {
                            tryUpdateBaselineMenu.retryCount = 0;
                        }
                        if (tryUpdateBaselineMenu.retryCount < 5) {
                            tryUpdateBaselineMenu.retryCount++;
                            console.log(`Retry ${tryUpdateBaselineMenu.retryCount}/5 for tryUpdateBaselineMenu`);
                            setTimeout(tryUpdateBaselineMenu, 100);
                        } else {
                            console.error('tryUpdateBaselineMenu failed after 5 retries');
                            tryUpdateBaselineMenu.retryCount = 0;
                        }
                    });
            }
            
            // 更新基准文件菜单内容的辅助函数
            function updateBaselineMenuContent(baselineList) {
                // 确保元素仍然存在且有效
                if (!baselineList || !baselineList.parentElement) {
                    console.error('updateBaselineMenuContent: baselineList element is invalid or has no parent');
                    return;
                }
                
                if (multiSelectedFiles.length === 0) {
                    baselineList.innerHTML = '<span class="dropdown-item-text text-muted">请先选择文件</span>';
                    console.log('Set placeholder: 请先选择文件');
                } else {
                    const menuHtml = multiSelectedFiles.map(file => 
                        `<a class="dropdown-item" href="#" onclick="selectBaselineFile(${file.id}, '${file.filename}'); return false;">${file.filename}</a>`
                    ).join('');
                    console.log('Setting menu HTML:', menuHtml);
                    baselineList.innerHTML = menuHtml;
                }
                
                console.log('Baseline menu content updated successfully');
            }

            // 搜索多文件
            function searchMultiFiles(page) {
                const multiFileSearchInput = document.getElementById('multiFileSearchInput');
                const multiEoSearchInput = document.getElementById('multiEoSearchInput');
                
                // 检查必要的DOM元素是否存在
                if (!multiFileSearchInput || !multiEoSearchInput) {
                    console.error('Required DOM elements not found in searchMultiFiles:', {
                        multiFileSearchInput: !!multiFileSearchInput,
                        multiEoSearchInput: !!multiEoSearchInput
                    });
                    return;
                }
                
                const q = multiFileSearchInput.value.trim();
                const eo = multiEoSearchInput.value.trim();
                const url = new URL('/api/files', window.location.origin);
                url.searchParams.set('page', 1);
                url.searchParams.set('per_page', 1000); // 一次取足够多，避免只显示10条
                url.searchParams.set('type', 'SubList'); // 只显示SubList
                if (q) url.searchParams.set('search', q);
                if (eo) url.searchParams.set('eo', eo);

                fetch(url.toString(), { credentials: 'same-origin' })
                    .then(r => r.json())
                    .then(data => {
                        if (!data.success) { alert(data.error || '获取文件失败'); return; }
                        renderMultiFileTable(data.items || []);
                        // 显示总数
                        try {
                            const counts = document.getElementById('multiFileCounts');
                            const total = (data.pagination && (data.pagination.total || data.pagination.items_total)) || (data.items ? data.items.length : 0);
                            multiFilesTotal = total;
                            const checkedCount = document.querySelectorAll('.multi-file-checkbox:checked').length;
                            const selectedCount = Math.max(checkedCount, Array.isArray(multiSelectedFiles) ? multiSelectedFiles.length : 0);
                            if (counts) counts.textContent = `共 ${total} 个文件，已选 ${selectedCount} 个`;
                        } catch(e) {}
                        // 不再分页
                        renderMultiFilePagination({ pages: 1, page: 1 });
                        multiCurrentPage = 1;
                    })
                    .catch(err => alert('获取文件失败: ' + err.message));
            }

            // 渲染多文件表格
            function renderMultiFileTable(items) {
                const tbody = document.getElementById('multiFileTableBody');
                const selectAllCheckbox = document.getElementById('multiSelectAll');
                const counts = document.getElementById('multiFileCounts');
                
                // 检查必要的DOM元素是否存在
                if (!tbody || !selectAllCheckbox) {
                    console.error('Required DOM elements not found in renderMultiFileTable:', {
                        tbody: !!tbody,
                        selectAllCheckbox: !!selectAllCheckbox
                    });
                    return;
                }
                
                tbody.innerHTML = '';
                
                items.forEach(file => {
                    const isSelected = multiSelectedFiles.some(f => f.id === file.id);
                    const row = document.createElement('tr');
                    if (file.is_frozen) row.className = 'table-warning';
                    const nameNoExt = (file.filename || '').replace(/_SubList\.xls?$/i, '').replace(/\.(xlsx?|xlsm)$/i, '');
                    // EO: 取文件名最后一个下划线后的片段（去掉尾部的 _SubList 和扩展名）
                    let eo = '';
                    if (file.eo) {
                        eo = String(file.eo);
                    } else {
                        const base = (file.filename || '')
                            .replace(/\.(xlsx?|xlsm)$/i, '')
                            .replace(/_SubList$/i, '');
                        const parts = base.split('_');
                        eo = parts.length ? parts[parts.length - 1] : '';
                    }
                    const frozenBadge = file.is_frozen ? ' <span class="badge bg-warning text-dark" title="已冻结归档（只读，仅用于对比查看）"><i class="fa fa-lock"></i> 冻结</span>' : '';
                    row.innerHTML = `
                        <td><input type="checkbox" class="multi-file-checkbox" ${isSelected ? 'checked' : ''} onchange="toggleMultiFile(${file.id}, '${file.filename}', ${file.filesize}, '${file.upload_time}')"></td>
                        <td title="${file.filename}">${nameNoExt}${frozenBadge}</td>
                        <td>${eo}</td>
                    `;
                    tbody.appendChild(row);
                });
                
                // 绑定变更事件，任何勾选变化都即时刷新计数
                try {
                    tbody.removeEventListener('change', handleBodyChange);
                } catch(e) {}
                function handleBodyChange(e){
                    if (e.target && e.target.classList && e.target.classList.contains('multi-file-checkbox')) {
                        refreshSelectedCounts();
                    }
                }
                tbody.addEventListener('change', handleBodyChange);

                // 允许点击文件名单元格切换选中状态
                try { tbody.removeEventListener('click', handleNameClick); } catch(e) {}
                function handleNameClick(e){
                    const td = e.target && e.target.closest && e.target.closest('td');
                    if (!td) return;
                    // 第二列是文件名列（索引从0开始）
                    if (td.cellIndex === 1) {
                        const tr = td.parentElement;
                        const cb = tr && tr.querySelector && tr.querySelector('input.multi-file-checkbox');
                        if (!cb) return;
                        // 切换勾选
                        cb.checked = !cb.checked;
                        // 解析参数并调用已有逻辑，保持数据与UI一致
                        const onchangeAttr = cb.getAttribute('onchange');
                        if (onchangeAttr) {
                            const match = onchangeAttr.match(/toggleMultiFile\((\d+), '([^']+)', (\d+), '([^']+)'\)/);
                            if (match) {
                                const [, id, filename, filesize, uploadTime] = match;
                                window.toggleMultiFile(parseInt(id), filename, parseInt(filesize), uploadTime);
                            }
                        }
                        // 阻止选中文本
                        e.preventDefault();
                    }
                }
                tbody.addEventListener('click', handleNameClick);

                // 更新总数与已选数量
                try {
                    multiFilesTotal = typeof items.length === 'number' ? items.length : multiFilesTotal;
                    refreshSelectedCounts(items.length);
                } catch(e) {}

                // 延迟更新全选状态，确保DOM已准备好，并且模态框已完全显示
                setTimeout(() => {
                    if (isModalReady()) {
                        updateSelectAllState();
                    }
                }, 200);
            }

            // 渲染多文件分页
            function renderMultiFilePagination(pagination) {
                const container = document.getElementById('multiFilePagination');
                
                // 检查必要的DOM元素是否存在
                if (!container) {
                    console.error('Required DOM element not found in renderMultiFilePagination:', {
                        container: !!container
                    });
                    return;
                }
                
                if (!pagination || pagination.pages <= 1) {
                    container.innerHTML = '';
                    return;
                }
                let html = '<nav><ul class="pagination pagination-sm">';
                for (let i = 1; i <= pagination.pages; i++) {
                    html += `<li class="page-item ${i === pagination.page ? 'active' : ''}">
                        <a class="page-link" href="#" onclick="searchMultiFiles(${i}); return false;">${i}</a>
                    </li>`;
                }
                html += '</ul></nav>';
                container.innerHTML = html;
            }

            // 切换文件选择
            window.toggleMultiFile = function(id, filename, filesize, uploadTime) {
                const existingIndex = multiSelectedFiles.findIndex(f => f.id === id);
                if (existingIndex >= 0) {
                    multiSelectedFiles.splice(existingIndex, 1);
                    console.log('Removed file:', id, 'remaining:', multiSelectedFiles.length);
                } else {
                    multiSelectedFiles.push({ id, filename, filesize, uploadTime });
                    console.log('Added file:', id, 'total:', multiSelectedFiles.length);
                }
                
                console.log('toggleMultiFile called, multiSelectedFiles:', multiSelectedFiles);
                // 即时刷新计数
                refreshSelectedCounts();
                
                // 立即尝试更新已选文件显示
                tryUpdateSelectedFilesDisplay();
                
                // 延迟尝试更新基准文件菜单，确保模态框已显示
                setTimeout(() => {
                    console.log('Delayed update of baseline menu...');
                    tryUpdateBaselineMenu();
                }, 300);
                
                // 延迟执行，确保DOM已准备好
            setTimeout(() => {
                console.log('Executing updateMultiSelection after delay');
                updateMultiSelection();
                updateSelectAllState();
                refreshSelectedCounts();
            }, 400);
        };

        // 统一刷新左侧“共N/已选M”的计数
        function refreshSelectedCounts(totalOverride) {
            const counts = document.getElementById('multiFileCounts');
            if (!counts) return;
            const domCount = document.querySelectorAll('#multiFileTableBody tr').length;
            const total = typeof totalOverride === 'number' ? totalOverride : (multiFilesTotal || domCount);
            const checkedCount = document.querySelectorAll('.multi-file-checkbox:checked').length;
            const selectedCount = Math.max(checkedCount, Array.isArray(multiSelectedFiles) ? multiSelectedFiles.length : 0);
            counts.textContent = `共 ${total} 个文件，已选 ${selectedCount} 个`;
        }

        // UsageList多文件对比相关函数
        function searchMultiUsageFiles(page) {
            const multiUsageFileSearchInput = document.getElementById('multiUsageFileSearchInput');
            const multiUsageEoSearchInput = document.getElementById('multiUsageEoSearchInput');
            
            if (!multiUsageFileSearchInput || !multiUsageEoSearchInput) {
                console.error('Required DOM elements not found in searchMultiUsageFiles');
                return;
            }
            
            const q = multiUsageFileSearchInput.value.trim();
            const eo = multiUsageEoSearchInput.value.trim();
            const url = new URL('/api/files', window.location.origin);
            url.searchParams.set('page', 1);
            url.searchParams.set('per_page', 1000); // 一次取足够多
            url.searchParams.set('type', 'UsageList'); // 只显示UsageList
            if (q) url.searchParams.set('search', q);
            if (eo) url.searchParams.set('eo', eo);

            fetch(url.toString(), { credentials: 'same-origin' })
                .then(r => r.json())
                .then(data => {
                    if (!data.success) { alert(data.error || '获取文件失败'); return; }
                    renderMultiUsageFileTable(data.items || []);
                    // 显示总数
                    try {
                        const counts = document.getElementById('multiUsageFileCounts');
                        const total = (data.pagination && (data.pagination.total || data.pagination.items_total)) || (data.items ? data.items.length : 0);
                        multiUsageFilesTotal = total;
                        const checkedCount = document.querySelectorAll('.multi-usage-file-checkbox:checked').length;
                        const selectedCount = Math.max(checkedCount, Array.isArray(multiUsageSelectedFiles) ? multiUsageSelectedFiles.length : 0);
                        if (counts) counts.textContent = `共 ${total} 个文件，已选 ${selectedCount} 个`;
                    } catch(e) {}
                    // 不再分页
                    renderMultiUsageFilePagination({ pages: 1, page: 1 });
                    multiUsageCurrentPage = 1;
                })
                .catch(err => alert('获取文件失败: ' + err.message));
        }

        // 渲染UsageList多文件表格
        function renderMultiUsageFileTable(items) {
            const tbody = document.getElementById('multiUsageFileTableBody');
            const selectAllCheckbox = document.getElementById('multiUsageSelectAll');
            const counts = document.getElementById('multiUsageFileCounts');
            
            if (!tbody || !selectAllCheckbox) {
                console.error('Required DOM elements not found in renderMultiUsageFileTable');
                return;
            }
            
            tbody.innerHTML = '';
            
            items.forEach(file => {
                const isSelected = multiUsageSelectedFiles.some(f => f.id === file.id);
                const row = document.createElement('tr');
                if (file.is_frozen) row.className = 'table-warning';
                const nameNoExt = (file.filename || '').replace(/_UsageList\.xls?$/i, '').replace(/\.(xlsx?|xlsm)$/i, '');
                // EO: 取文件名最后一个下划线后的片段
                let eo = '';
                if (file.eo) {
                    eo = String(file.eo);
                } else {
                    const base = (file.filename || '')
                        .replace(/\.(xlsx?|xlsm)$/i, '')
                        .replace(/_UsageList$/i, '');
                    const parts = base.split('_');
                    eo = parts.length ? parts[parts.length - 1] : '';
                }
                const frozenBadge = file.is_frozen ? ' <span class="badge bg-warning text-dark" title="已冻结归档（只读，仅用于对比查看）"><i class="fa fa-lock"></i> 冻结</span>' : '';
                row.innerHTML = `
                    <td><input type="checkbox" class="multi-usage-file-checkbox" ${isSelected ? 'checked' : ''} onchange="toggleMultiUsageFile(${file.id}, '${file.filename}', ${file.filesize}, '${file.upload_time}')"></td>
                    <td title="${file.filename}">${nameNoExt}${frozenBadge}</td>
                    <td>${eo}</td>
                `;
                tbody.appendChild(row);
            });
            
            // 绑定变更事件
            try {
                tbody.removeEventListener('change', handleUsageBodyChange);
            } catch(e) {}
            function handleUsageBodyChange(e){
                if (e.target && e.target.classList && e.target.classList.contains('multi-usage-file-checkbox')) {
                    refreshMultiUsageSelectedCounts();
                }
            }
            tbody.addEventListener('change', handleUsageBodyChange);

            // 允许点击文件名单元格切换选中状态
            try { tbody.removeEventListener('click', handleUsageNameClick); } catch(e) {}
            function handleUsageNameClick(e){
                const td = e.target && e.target.closest && e.target.closest('td');
                if (!td) return;
                // 第二列是文件名列（索引从0开始）
                if (td.cellIndex === 1) {
                    const tr = td.parentElement;
                    const cb = tr && tr.querySelector && tr.querySelector('input.multi-usage-file-checkbox');
                    if (!cb) return;
                    // 切换勾选
                    cb.checked = !cb.checked;
                    // 解析参数并调用已有逻辑
                    const onchangeAttr = cb.getAttribute('onchange');
                    if (onchangeAttr) {
                        const match = onchangeAttr.match(/toggleMultiUsageFile\((\d+), '([^']+)', (\d+), '([^']+)'\)/);
                        if (match) {
                            const [, id, filename, filesize, uploadTime] = match;
                            window.toggleMultiUsageFile(parseInt(id), filename, parseInt(filesize), uploadTime);
                        }
                    }
                    // 阻止选中文本
                    e.preventDefault();
                }
            }
            tbody.addEventListener('click', handleUsageNameClick);

            // 更新总数与已选数量
            try {
                multiUsageFilesTotal = typeof items.length === 'number' ? items.length : multiUsageFilesTotal;
                refreshMultiUsageSelectedCounts(items.length);
            } catch(e) {}

            // 延迟更新全选状态
            setTimeout(() => {
                updateMultiUsageSelectAllState();
            }, 200);
        }

        // 渲染UsageList多文件分页
        function renderMultiUsageFilePagination(pagination) {
            const container = document.getElementById('multiUsageFilePagination');
            
            if (!container) {
                console.error('Required DOM element not found in renderMultiUsageFilePagination');
                return;
            }
            
            if (!pagination || pagination.pages <= 1) {
                container.innerHTML = '';
                return;
            }
            let html = '<nav><ul class="pagination pagination-sm">';
            for (let i = 1; i <= pagination.pages; i++) {
                html += `<li class="page-item ${i === pagination.page ? 'active' : ''}">
                    <a class="page-link" href="#" onclick="searchMultiUsageFiles(${i}); return false;">${i}</a>
                </li>`;
            }
            html += '</ul></nav>';
            container.innerHTML = html;
        }

        // 切换UsageList文件选择
        window.toggleMultiUsageFile = function(id, filename, filesize, uploadTime) {
            const existingIndex = window.multiUsageSelectedFiles.findIndex(f => f.id === id);
            if (existingIndex >= 0) {
                window.multiUsageSelectedFiles.splice(existingIndex, 1);
            } else {
                window.multiUsageSelectedFiles.push({ id, filename, filesize, uploadTime });
            }
            
            // 即时刷新计数
            refreshMultiUsageSelectedCounts();
            
            // 立即尝试更新已选文件显示
            tryUpdateMultiUsageSelectedFilesDisplay();
            
            // 延迟尝试更新基准文件菜单
            setTimeout(() => {
                tryUpdateMultiUsageBaselineMenu();
            }, 300);
            
            // 延迟执行，确保DOM已准备好
            setTimeout(() => {
                updateMultiUsageSelection();
                updateMultiUsageSelectAllState();
                refreshMultiUsageSelectedCounts();
            }, 400);
        };

        // 统一刷新UsageList左侧“共N/已选M”的计数
        function refreshMultiUsageSelectedCounts(totalOverride) {
            const counts = document.getElementById('multiUsageFileCounts');
            if (!counts) return;
            const domCount = document.querySelectorAll('#multiUsageFileTableBody tr').length;
            const total = typeof totalOverride === 'number' ? totalOverride : (multiUsageFilesTotal || domCount);
            const checkedCount = document.querySelectorAll('.multi-usage-file-checkbox:checked').length;
            const selectedCount = Math.max(checkedCount, Array.isArray(multiUsageSelectedFiles) ? multiUsageSelectedFiles.length : 0);
            counts.textContent = `共 ${total} 个文件，已选 ${selectedCount} 个`;
        }

        // 更新UsageList全选状态
        function updateMultiUsageSelectAllState() {
            const selectAllCheckbox = document.getElementById('multiUsageSelectAll');
            const checkboxes = document.querySelectorAll('.multi-usage-file-checkbox');
            
            if (!selectAllCheckbox || !checkboxes || checkboxes.length === 0) {
                return;
            }
            
            const checkedCount = document.querySelectorAll('.multi-usage-file-checkbox:checked').length;
            
            if (checkedCount === 0) {
                selectAllCheckbox.indeterminate = false;
                selectAllCheckbox.checked = false;
            } else if (checkedCount === checkboxes.length) {
                selectAllCheckbox.indeterminate = false;
                selectAllCheckbox.checked = true;
            } else {
                selectAllCheckbox.indeterminate = true;
                selectAllCheckbox.checked = false;
            }
        }

        // UsageList全选/取消全选
        window.toggleMultiUsageSelectAll = function() {
            const selectAllCheckbox = document.getElementById('multiUsageSelectAll');
            const checkboxes = document.querySelectorAll('.multi-usage-file-checkbox');
            
            checkboxes.forEach(checkbox => {
                if (checkbox.checked !== selectAllCheckbox.checked) {
                    checkbox.checked = selectAllCheckbox.checked;
                    // 直接调用toggleMultiUsageFile，但传入正确的状态
                    const onchangeAttr = checkbox.getAttribute('onchange');
                    if (onchangeAttr) {
                        const match = onchangeAttr.match(/toggleMultiUsageFile\((\d+), '([^']+)', (\d+), '([^']+)'\)/);
                        if (match) {
                            const [, id, filename, filesize, uploadTime] = match;
                            // 根据全选框状态决定是添加还是移除
                            if (selectAllCheckbox.checked) {
                                // 全选：如果文件未选中，则添加
                                const existingIndex = window.multiUsageSelectedFiles.findIndex(f => f.id === parseInt(id));
                                if (existingIndex === -1) {
                                    window.multiUsageSelectedFiles.push({ id: parseInt(id), filename, filesize: parseInt(filesize), uploadTime });
                                }
                            } else {
                                // 取消全选：如果文件已选中，则移除
                                const existingIndex = window.multiUsageSelectedFiles.findIndex(f => f.id === parseInt(id));
                                if (existingIndex !== -1) {
                                    window.multiUsageSelectedFiles.splice(existingIndex, 1);
                                }
                            }
                        }
                    }
                }
            });
            
            // 立即刷新计数
            refreshMultiUsageSelectedCounts();
            
            // 立即更新已选文件显示
            tryUpdateMultiUsageSelectedFilesDisplay();
            
            // 延迟更新基准文件菜单
            setTimeout(() => {
                tryUpdateMultiUsageBaselineMenu();
            }, 300);
            
            // 延迟执行，确保DOM已准备好
            setTimeout(() => {
                updateMultiUsageSelection();
                updateMultiUsageSelectAllState();
                refreshMultiUsageSelectedCounts();
            }, 400);
        };

        // 立即尝试更新UsageList已选文件显示
        function tryUpdateMultiUsageSelectedFilesDisplay() {
            try {
                const selectedFilesDiv = document.getElementById('multiUsageSelectedFiles');
                if (!selectedFilesDiv) return;
                
                if (window.multiUsageSelectedFiles.length === 0) {
                    selectedFilesDiv.innerHTML = '<div class="text-muted">请从左侧选择UsageList文件</div>';
                } else {
                    let html = '';
                    for (const f of window.multiUsageSelectedFiles) {
                        html += `<div class="d-flex justify-content-between align-items-center mb-1 p-1 bg-light rounded">
                            <span>${f.filename}</span>
                            <button type="button" class="btn btn-xs btn-danger" onclick="window.removeMultiUsageFile(${f.id})">
                                <i class="fa fa-times"></i>
                            </button>
                        </div>`;
                    }
                    selectedFilesDiv.innerHTML = html;
                }
                
                // 更新基准文件菜单
                tryUpdateMultiUsageBaselineMenu();
            } catch(e) {
                console.error('Error updating selected files display:', e);
            }
        }

        // 移除单个UsageList文件
        window.removeMultiUsageFile = function(id) {
            const existingIndex = window.multiUsageSelectedFiles.findIndex(f => f.id === id);
            if (existingIndex >= 0) {
                window.multiUsageSelectedFiles.splice(existingIndex, 1);
                // 更新复选框状态
                const checkbox = document.querySelector(`.multi-usage-file-checkbox[onchange*="toggleMultiUsageFile(${id},"]`);
                if (checkbox) {
                    checkbox.checked = false;
                }
                tryUpdateMultiUsageSelectedFilesDisplay();
                tryUpdateMultiUsageBaselineMenu();
                refreshMultiUsageSelectedCounts();
                updateMultiUsageSelectAllState();
            }
        };

        // 尝试更新UsageList基准文件菜单
        function tryUpdateMultiUsageBaselineMenu() {
            try {
                const searchInput = document.getElementById('multiUsageBaselineSearch');
                const list = document.getElementById('multiUsageBaselineList');
                const btnDoCompare = document.getElementById('btnDoMultiUsageCompare');
                
                if (!searchInput || !list) return;
                
                if (multiUsageSelectedFiles.length === 0) {
                    searchInput.disabled = true;
                    searchInput.placeholder = '请先选择文件';
                    list.innerHTML = '';
                    if (btnDoCompare) btnDoCompare.disabled = true;
                    return;
                }
                
                searchInput.disabled = false;
                searchInput.placeholder = '搜索或选择基准文件...';
                
                // 构建菜单选项
                let html = '';
                for (const f of multiUsageSelectedFiles) {
                    const isSelected = f.id === multiUsageBaselineFileId;
                    html += `<li><a class="dropdown-item ${isSelected ? 'active' : ''}" href="#" onclick="selectMultiUsageBaselineFile(${f.id}, '${f.filename}')">${f.filename}</a></li>`;
                }
                list.innerHTML = html;
                
                // 启用/禁用开始对比按钮
                if (btnDoCompare) {
                    btnDoCompare.disabled = !multiUsageBaselineFileId;
                }
            } catch(e) {
                console.error('Error updating baseline menu:', e);
            }
        }

        // 选择UsageList基准文件
        function selectMultiUsageBaselineFile(id, filename) {
            multiUsageBaselineFileId = id;
            const searchInput = document.getElementById('multiUsageBaselineSearch');
            const btnDoCompare = document.getElementById('btnDoMultiUsageCompare');
            
            if (searchInput) {
                searchInput.value = filename;
            }
            if (btnDoCompare) {
                btnDoCompare.disabled = false;
            }
            
            // 关闭下拉菜单
            const dropdown = new bootstrap.Dropdown(document.getElementById('multiUsageBaselineSearch'));
            dropdown.hide();
        }
        
        // 将函数暴露到全局作用域，以便HTML onclick事件调用
        window.selectMultiUsageBaselineFile = selectMultiUsageBaselineFile;
        
        // 初始化UsageList基准文件搜索功能
        function initUsageBaselineSearch() {
            const searchInput = document.getElementById('multiUsageBaselineSearch');
            const menu = document.getElementById('multiUsageBaselineMenu');
            
            if (!searchInput || !menu) {
                return;
            }
            
            // 搜索输入事件：实时过滤基准文件菜单
            searchInput.addEventListener('input', function() {
                filterUsageBaselineMenu(this.value);
            });
            
            // 点击搜索框：显示下拉菜单
            searchInput.addEventListener('click', function(e) {
                e.stopPropagation();
                if (!this.disabled) {
                    // 更新菜单内容
                    tryUpdateMultiUsageBaselineMenu();
                    // 显示下拉菜单
                    const dropdown = bootstrap.Dropdown.getInstance(this);
                    if (!dropdown) {
                        new bootstrap.Dropdown(this, { autoClose: false }).show();
                    } else {
                        dropdown.show();
                    }
                }
            });
            
            // 外部点击：关闭下拉菜单
            document.addEventListener('click', function(e) {
                if (!searchInput.contains(e.target) && !menu.contains(e.target)) {
                    const dropdown = bootstrap.Dropdown.getInstance(searchInput);
                    if (dropdown) {
                        dropdown.hide();
                    } else {
                        menu.classList.remove('show');
                        searchInput.setAttribute('aria-expanded', 'false');
                    }
                }
            });
        }
        
        // 将相关函数暴露到全局作用域
        window.initUsageBaselineSearch = initUsageBaselineSearch;
        window.filterUsageBaselineMenu = filterUsageBaselineMenu;
        window.tryUpdateMultiUsageBaselineMenu = tryUpdateMultiUsageBaselineMenu;
        
        // 过滤UsageList基准文件菜单
        function filterUsageBaselineMenu(searchTerm) {
            const list = document.getElementById('multiUsageBaselineList');
            if (!list) {
                return;
            }
            
            const menuItems = list.querySelectorAll('.dropdown-item');
            const filteredFiles = multiUsageSelectedFiles.filter(file => 
                file.filename.toLowerCase().includes(searchTerm.toLowerCase())
            );
            
            if (filteredFiles.length === 0) {
                list.innerHTML = '<li><span class="dropdown-item-text text-muted">没有匹配的文件</span></li>';
            } else {
                let html = '';
                for (const f of filteredFiles) {
                    const isSelected = f.id === multiUsageBaselineFileId;
                    html += `<li><a class="dropdown-item ${isSelected ? 'active' : ''}" href="#" onclick="selectMultiUsageBaselineFile(${f.id}, '${f.filename}')">${f.filename}</a></li>`;
                }
                list.innerHTML = html;
            }
        }
        
        // 修复UsageList基准文件菜单更新逻辑
        function tryUpdateMultiUsageBaselineMenu() {
            try {
                const searchInput = document.getElementById('multiUsageBaselineSearch');
                const list = document.getElementById('multiUsageBaselineList');
                const btnDoCompare = document.getElementById('btnDoMultiUsageCompare');
                
                if (!searchInput || !list) return;
                
                if (window.multiUsageSelectedFiles.length === 0) {
                    searchInput.disabled = true;
                    searchInput.placeholder = '请先选择文件';
                    list.innerHTML = '';
                    if (btnDoCompare) btnDoCompare.disabled = true;
                    return;
                }
                
                searchInput.disabled = false;
                searchInput.placeholder = '搜索或选择基准文件...';
                
                // 获取当前搜索词
                const searchTerm = searchInput.value.toLowerCase();
                
                // 过滤文件列表
                const filteredFiles = window.multiUsageSelectedFiles.filter(file => 
                    file.filename.toLowerCase().includes(searchTerm)
                );
                
                // 构建菜单选项
                let html = '';
                if (filteredFiles.length === 0) {
                    html = '<li><span class="dropdown-item-text text-muted">没有匹配的文件</span></li>';
                } else {
                    for (const f of filteredFiles) {
                        const isSelected = f.id === window.multiUsageBaselineFileId;
                        html += `<li><a class="dropdown-item ${isSelected ? 'active' : ''}" href="#" onclick="window.selectMultiUsageBaselineFile(${f.id}, '${f.filename}')">${f.filename}</a></li>`;
                    }
                }
                list.innerHTML = html;
                
                // 启用/禁用开始对比按钮
                if (btnDoCompare) {
                    btnDoCompare.disabled = !window.multiUsageBaselineFileId;
                }
            } catch(e) {
                console.error('Error updating baseline menu:', e);
            }
        }

        // 更新UsageList选择状态
        function updateMultiUsageSelection() {
            const btnDoCompare = document.getElementById('btnDoMultiUsageCompare');
            if (btnDoCompare) {
                btnDoCompare.disabled = !window.multiUsageBaselineFileId;
            }
        }

        // 清空UsageList选择
        window.clearMultiUsageSelection = function() {
            window.multiUsageSelectedFiles = [];
            window.multiUsageBaselineFileId = null;
            
            // 重置所有复选框
            document.querySelectorAll('.multi-usage-file-checkbox').forEach(cb => {
                cb.checked = false;
            });
            
            // 清空已选文件显示
            const selectedFilesDiv = document.getElementById('multiUsageSelectedFiles');
            if (selectedFilesDiv) {
                selectedFilesDiv.innerHTML = '<div class="text-muted">请从左侧选择UsageList文件</div>';
            }
            
            // 清空基准文件选择
            const searchInput = document.getElementById('multiUsageBaselineSearch');
            if (searchInput) {
                searchInput.value = '';
                searchInput.disabled = true;
                searchInput.placeholder = '请先选择文件';
            }
            
            // 禁用开始对比按钮
            const btnDoCompare = document.getElementById('btnDoMultiUsageCompare');
            if (btnDoCompare) {
                btnDoCompare.disabled = true;
            }
            
            // 更新全选状态
            updateMultiUsageSelectAllState();
            
            // 刷新计数
            refreshMultiUsageSelectedCounts();
        }

        // 清除UsageList搜索
        function clearMultiUsageSearch() {
            const searchInput = document.getElementById('multiUsageFileSearchInput');
            if (searchInput) {
                searchInput.value = '';
            }
        }

        // 清除UsageList EO搜索
        function clearMultiUsageEoSearch() {
            const eoSearchInput = document.getElementById('multiUsageEoSearchInput');
            if (eoSearchInput) {
                eoSearchInput.value = '';
            }
        }

        // 重置UsageList搜索
        function resetMultiUsageSearch() {
            const searchInput = document.getElementById('multiUsageFileSearchInput');
            const eoSearchInput = document.getElementById('multiUsageEoSearchInput');
            if (searchInput) searchInput.value = '';
            if (eoSearchInput) eoSearchInput.value = '';
            searchMultiUsageFiles(1);
        }

        // UsageList多文件对比开始
        window.doMultiUsageCompare = function() {
            if (!multiUsageBaselineFileId || multiUsageSelectedFiles.length === 0) {
                alert('请选择基准文件和对比文件');
                return;
            }
            
            const fileIds = multiUsageSelectedFiles.map(f => f.id);
            if (!fileIds.includes(multiUsageBaselineFileId)) {
                alert('基准文件必须包含在对比文件列表中');
                return;
            }
            
            const btn = document.getElementById('btnDoMultiUsageCompare');
            const originalText = btn.innerHTML;
            btn.disabled = true;
            btn.innerHTML = '<i class="fa fa-spinner fa-spin me-1"></i>对比中...';
            
            fetch('/api/usage_compare_multi', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': document.querySelector('meta[name="csrf-token"]').getAttribute('content')
                },
                body: JSON.stringify({
                    baseline_file_id: multiUsageBaselineFileId,
                    file_ids: fileIds
                })
            })
            .then(r => r.json())
            .then(data => {
                if (!data.success) {
                    alert(data.error || '对比失败');
                    return;
                }
                
                // 显示对比结果
                displayMultiUsageCompareResult(data);
                
                // 关闭模态框
                const modal = bootstrap.Modal.getInstance(document.getElementById('multiUsageCompareModal'));
                modal.hide();
            })
            .catch(err => {
                alert('对比失败: ' + err.message);
            })
            .finally(() => {
                btn.disabled = false;
                btn.innerHTML = originalText;
            });
        }
        
        // UsageList多文件对比模态框事件处理
        const usageModalEl = document.getElementById('multiUsageCompareModal');
        if (usageModalEl) {
            usageModalEl.addEventListener('show.bs.modal', function() {
                // 进入多文件对比流程，禁用其它来源入口
                activeSource = 'multi';
                updateSourceUI();
                // 每次打开前重置已选与UI，避免残留
                multiUsageSelectedFiles = [];
                // 清空已选文件显示
                const selectedDiv = document.getElementById('multiUsageSelectedFiles');
                if (selectedDiv) {
                    selectedDiv.innerHTML = '<div class="text-muted">请从左侧选择UsageList文件</div>';
                }
                // 清空基准文件选择
                const baselineSearch = document.getElementById('multiUsageBaselineSearch');
                if (baselineSearch) {
                    baselineSearch.value = '';
                    baselineSearch.disabled = true;
                    baselineSearch.placeholder = '请先选择文件';
                }
                // 清空表格
                const tbody = document.getElementById('multiUsageFileTableBody');
                if (tbody) {
                    tbody.innerHTML = '';
                }
                // 清空全选状态
                const selectAll = document.getElementById('multiUsageSelectAll');
                if (selectAll) {
                    selectAll.checked = false;
                    selectAll.indeterminate = false;
                }
                // 拉取文件列表
                searchMultiUsageFiles(1);
                
                // 绑定开始对比按钮事件
                const btnDoCompare = document.getElementById('btnDoMultiUsageCompare');
                if (btnDoCompare) {
                    // 先移除可能存在的事件监听器，避免重复绑定
                    btnDoCompare.removeEventListener('click', doMultiUsageCompare);
                    // 添加事件监听器
                    btnDoCompare.addEventListener('click', doMultiUsageCompare);
                }
                
                // 初始化基准文件搜索功能
                initUsageBaselineSearch();
            });
            
            usageModalEl.addEventListener('shown.bs.modal', function() {
                // 模态框完全显示后，延迟执行初始化操作
                setTimeout(() => {
                    // 确保基准文件菜单被正确初始化
                    tryUpdateMultiUsageBaselineMenu();
                }, 300);
            });
            
            usageModalEl.addEventListener('hidden.bs.modal', function() {
                // 关闭弹窗：如果未执行对比，恢复其它入口
                const resultBox = document.getElementById('multiUsageCompareResult');
                const hasResult = resultBox && resultBox.style.display !== 'none' && resultBox.innerHTML.trim() !== '';
                if (!hasResult) {
                    activeSource = null;
                    updateSourceUI();
                }
            });
        }

        // 显示UsageList多文件对比结果
        function displayMultiUsageCompareResult(data) {
            // 保存到全局变量，供详情功能使用
            window.lastUsagePayload = data;
            
            // 显示结果区域
            const resultBox = document.getElementById('multiUsageCompareResult');
            if (resultBox) {
                resultBox.style.display = 'block';
            }
            
            // 更新基准文件显示
            const baselineSpan = document.getElementById('multiUsageBaseline');
            if (baselineSpan) {
                baselineSpan.textContent = `基准文件: ${data.baseline_file.name}`;
            }
            
            // 更新摘要信息
            const summaryDiv = document.getElementById('multiUsageSummary');
            if (summaryDiv) {
                summaryDiv.innerHTML = `<div class="alert alert-info">
                    <strong>对比摘要</strong><br>
                    基准文件: ${data.baseline_file.name}<br>
                    对比文件数: ${data.file_comparisons.length}<br>
                    总记录数: ${data.summary.total_keys}<br>
                    平均新增: ${Math.round(data.summary.added / data.file_comparisons.length)}<br>
                    平均减少: ${Math.round(data.summary.removed / data.file_comparisons.length)}<br>
                    平均修改: ${Math.round(data.summary.modified / data.file_comparisons.length)}
                </div>`;
            }
            
            // 更新对比表格
            const tbody = document.getElementById('multiUsageCompareTableBody');
            if (tbody) {
                let html = '';
                for (const comparison of data.file_comparisons) {
                    html += `<tr>
                        <td>${comparison.filename}</td>
                        <td>${comparison.added}</td>
                        <td>${comparison.removed}</td>
                        <td>
                            <button class="btn btn-sm btn-outline-primary" onclick="showMultiUsageCompareDetails(${comparison.file_id})">详情</button>
                        </td>
                    </tr>`;
                }
                tbody.innerHTML = html;
            }
            
            // 更新文件计数
            const countDiv = document.getElementById('multiUsageCompareCounts');
            if (countDiv) {
                countDiv.textContent = `共 ${data.file_comparisons.length} 个文件`;
            }
            
            // 绑定下载按钮事件
            const btnDownloadUsageOverview = document.getElementById('btnDownloadUsageOverview');
            const btnDownloadUsageSummary = document.getElementById('btnDownloadUsageSummary');
            const btnDownloadUsageSplit = document.getElementById('btnDownloadUsageSplit');
            
            if (btnDownloadUsageOverview) {
                btnDownloadUsageOverview.onclick = function() {
                    downloadUsageCompareResult('overview', data);
                };
            }
            
            if (btnDownloadUsageSummary) {
                btnDownloadUsageSummary.onclick = function() {
                    downloadUsageCompareResult('summary', data);
                };
            }
            
            if (btnDownloadUsageSplit) {
                btnDownloadUsageSplit.onclick = function() {
                    downloadUsageCompareResult('split_zip', data);
                };
            }
        }
        
        // UsageList多文件对比详情显示
        function showMultiUsageCompareDetails(fileId) {
            if (!window.lastUsagePayload) {
                alert('请先进行对比');
                return;
            }
            
            // 从payload中找到对应的文件名
            const comparison = window.lastUsagePayload.file_comparisons.find(c => c.file_id === fileId);
            if (!comparison) {
                alert('未找到对应的文件对比数据');
                return;
            }
            
            // 调用下载函数，使用single_file模式
            window.downloadUsageCompareResult('single_file', window.lastUsagePayload, fileId, comparison.filename);
        }
        
        // UsageList多文件对比结果下载
        function downloadUsageCompareResult(mode, payload, fileId, filename) {
            if (!payload) {
                alert('请先进行对比');
                return;
            }
            
            // 获取调用该函数的按钮元素
            let btn = null;
            if (typeof event !== 'undefined' && event.target) {
                btn = event.target.closest('button');
            }
            const originalText = btn ? btn.innerHTML : '';
            if (btn) {
                btn.disabled = true;
                btn.innerHTML = '<i class="fa fa-spinner fa-spin me-1"></i>下载中...';
            }
            
            const requestBody = {
                mode: mode,
                payload: payload
            };
            
            // 如果是单个文件详情，添加文件ID
            if (mode === 'single_file' && fileId) {
                requestBody.file_id = fileId;
            }
            
            fetch('/api/usage_compare_multi/download', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': document.querySelector('meta[name="csrf-token"]').getAttribute('content')
                },
                body: JSON.stringify(requestBody)
            })
            .then(r => {
                if (!r.ok) {
                    throw new Error('下载失败');
                }
                return r.blob();
            })
            .then(blob => {
                const url = URL.createObjectURL(blob);
                const a = document.createElement('a');
                let downloadFilename = '';
                
                switch(mode) {
                    case 'overview':
                        downloadFilename = 'UsageList多文件对比_数据汇总.xlsx';
                        break;
                    case 'summary':
                        downloadFilename = 'UsageList多文件对比_汇总.xlsx';
                        break;
                    case 'split_zip':
                        downloadFilename = 'UsageList多文件对比_拆分.zip';
                        break;
                    case 'single_file':
                        // 单个文件详情，使用文件名生成下载文件名
                        downloadFilename = `${filename}_对比明细.xlsx`;
                        break;
                    default:
                        downloadFilename = 'UsageList多文件对比结果.xlsx';
                }
                
                a.href = url;
                a.download = downloadFilename;
                document.body.appendChild(a);
                a.click();
                document.body.removeChild(a);
                URL.revokeObjectURL(url);
            })
            .catch(err => {
                alert('下载失败: ' + err.message);
            })
            .finally(() => {
                if (btn) {
                    btn.disabled = false;
                    btn.innerHTML = originalText;
                }
            });
        }
        
        // 将函数暴露到全局作用域
        window.showMultiUsageCompareDetails = showMultiUsageCompareDetails;
        window.downloadUsageCompareResult = downloadUsageCompareResult;

            // 更新全选状态
            function updateSelectAllState() {
                console.log('updateSelectAllState called, checking modal readiness...');
                
                // 检查模态框是否完全准备好
                if (!isModalReady()) {
                    console.log('Modal not ready, skipping updateSelectAllState');
                    return;
                }
                
                const selectAllCheckbox = document.getElementById('multiSelectAll');
                const checkboxes = document.querySelectorAll('.multi-file-checkbox');
                
                // 检查必要的DOM元素是否存在
                if (!selectAllCheckbox || !checkboxes || checkboxes.length === 0) {
                    console.error('Required DOM elements not found in updateSelectAllState:', {
                        selectAllCheckbox: !!selectAllCheckbox,
                        checkboxes: !!checkboxes,
                        checkboxesLength: checkboxes ? checkboxes.length : 0
                    });
                    return;
                }
                
                const checkedCount = document.querySelectorAll('.multi-file-checkbox:checked').length;
                
                if (checkedCount === 0) {
                    selectAllCheckbox.indeterminate = false;
                    selectAllCheckbox.checked = false;
                } else if (checkedCount === checkboxes.length) {
                    selectAllCheckbox.indeterminate = false;
                    selectAllCheckbox.checked = true;
                } else {
                    selectAllCheckbox.indeterminate = true;
                    selectAllCheckbox.checked = false;
                }
                
                console.log('updateSelectAllState completed successfully');
            }

            // 全选/取消全选
            window.toggleSelectAll = function() {
                const selectAllCheckbox = document.getElementById('multiSelectAll');
                const checkboxes = document.querySelectorAll('.multi-file-checkbox');
                
                console.log('toggleSelectAll called, selectAllCheckbox.checked:', selectAllCheckbox.checked);
                
                checkboxes.forEach(checkbox => {
                    if (checkbox.checked !== selectAllCheckbox.checked) {
                        checkbox.checked = selectAllCheckbox.checked;
                        // 直接调用toggleMultiFile，但传入正确的状态
                        const onchangeAttr = checkbox.getAttribute('onchange');
                        if (onchangeAttr) {
                            const match = onchangeAttr.match(/toggleMultiFile\((\d+), '([^']+)', (\d+), '([^']+)'\)/);
                            if (match) {
                                const [, id, filename, filesize, uploadTime] = match;
                                // 根据全选框状态决定是添加还是移除
                                if (selectAllCheckbox.checked) {
                                    // 全选：如果文件未选中，则添加
                                    const existingIndex = multiSelectedFiles.findIndex(f => f.id === parseInt(id));
                                    if (existingIndex === -1) {
                                        multiSelectedFiles.push({ id: parseInt(id), filename, filesize: parseInt(filesize), uploadTime });
                                    }
                                } else {
                                    // 取消全选：如果文件已选中，则移除
                                    const existingIndex = multiSelectedFiles.findIndex(f => f.id === parseInt(id));
                                    if (existingIndex !== -1) {
                                        multiSelectedFiles.splice(existingIndex, 1);
                                    }
                                }
                            }
                        }
                    }
                });
                
                console.log('After toggleSelectAll, multiSelectedFiles:', multiSelectedFiles);
                // 立即刷新计数
                refreshSelectedCounts();
                
                // 立即更新已选文件显示
                tryUpdateSelectedFilesDisplay();
                
                // 延迟更新基准文件菜单，确保模态框已显示
                setTimeout(() => {
                    tryUpdateBaselineMenu();
                }, 300);
                
                // 延迟执行，确保DOM已准备好，并且模态框已完全显示
                setTimeout(() => {
                    updateMultiSelection();
                    updateSelectAllState();
                    refreshSelectedCounts();
                }, 400);
            };

            // 更新选择状态
            function updateMultiSelection() {
                console.log('updateMultiSelection called, checking modal readiness...');
                
                // 检查模态框是否完全准备好
                if (!isModalReady()) {
                    console.log('Modal not ready, retrying updateMultiSelection...');
                    // 延迟重试，最多重试10次，增加重试次数
                    if (typeof updateMultiSelection.retryCount === 'undefined') {
                        updateMultiSelection.retryCount = 0;
                    }
                    if (updateMultiSelection.retryCount < 10) {
                        updateMultiSelection.retryCount++;
                        console.log(`Retry ${updateMultiSelection.retryCount}/10 for updateMultiSelection`);
                        setTimeout(updateMultiSelection, 200); // 减少重试间隔
                    } else {
                        console.error('updateMultiSelection failed after 10 retries');
                        updateMultiSelection.retryCount = 0;
                        // 即使失败也要尝试更新已选文件显示
                        tryUpdateSelectedFilesDisplay();
                    }
                    return;
                }
                
                // 重置重试计数
                updateMultiSelection.retryCount = 0;
                
                const selectedDiv = document.getElementById('multiSelectedFiles');
                const baselineSearch = document.getElementById('multiBaselineSearch');
                const baselineMenu = document.getElementById('multiBaselineMenu');
                
                // 调试信息
                console.log('updateMultiSelection executing, multiSelectedFiles:', multiSelectedFiles.length, multiSelectedFiles);
                
                if (multiSelectedFiles.length === 0) {
                    selectedDiv.innerHTML = '<div class="text-muted">请从左侧选择SubList文件</div>';
                    baselineSearch.disabled = true;
                    baselineSearch.placeholder = '请先选择文件';
                    baselineSearch.value = '';
                    // 不要清空整个菜单，只更新内容
                    const baselineList = document.getElementById('multiBaselineList');
                    if (baselineList) {
                        baselineList.innerHTML = '<span class="dropdown-item-text text-muted">请先选择文件</span>';
                    }
                    btnCompare.disabled = true;
                    // 确保下拉菜单关闭
                    const dropdown = bootstrap.Dropdown.getInstance(baselineSearch);
                    if (dropdown) {
                        dropdown.hide();
                    }
                } else {
                    selectedDiv.innerHTML = multiSelectedFiles.map(file => 
                        `<div class="d-flex justify-content-between align-items-center mb-1">
                            <span>${file.filename}</span>
                            <button class="btn btn-sm btn-outline-danger" onclick="removeMultiFile(${file.id})">×</button>
                        </div>`
                    ).join('');
                    
                    baselineSearch.disabled = false;
                    baselineSearch.placeholder = '搜索或选择基准文件...';
                    // 清空之前的选择
                    baselineSearch.value = '';
                    // 确保菜单内容已更新
                    console.log('Calling updateBaselineMenu from updateMultiSelection...');
                    updateBaselineMenu();
                    btnCompare.disabled = true; // 重新选择文件后需要重新选择基准文件
                    
                    // 确保基准文件菜单被正确显示
                    console.log('Ensuring baseline menu is properly updated...');
                    tryUpdateBaselineMenu();
                }
                
                console.log('updateMultiSelection completed successfully');
            }

            // 更新基准文件菜单
            function updateBaselineMenu() {
                console.log('updateBaselineMenu called, checking modal readiness...');
                console.log('Current multiSelectedFiles:', multiSelectedFiles);
                
                // 检查模态框是否完全准备好
                if (!isModalReady()) {
                    console.log('Modal not ready, retrying updateBaselineMenu...');
                    // 延迟重试，最多重试10次，增加重试次数
                    if (typeof updateBaselineMenu.retryCount === 'undefined') {
                        updateBaselineMenu.retryCount = 0;
                    }
                    if (updateBaselineMenu.retryCount < 10) {
                        updateBaselineMenu.retryCount++;
                        console.log(`Retry ${updateBaselineMenu.retryCount}/10 for updateBaselineMenu`);
                        setTimeout(updateBaselineMenu, 200); // 减少重试间隔
                    } else {
                        console.error('updateBaselineMenu failed after 10 retries');
                        updateBaselineMenu.retryCount = 0;
                        // 即使失败也要尝试更新菜单
                        tryUpdateBaselineMenu();
                    }
                    return;
                }
                
                // 重置重试计数
                updateBaselineMenu.retryCount = 0;
                
                const baselineList = document.getElementById('multiBaselineList');
                const multiBaselineSearch = document.getElementById('multiBaselineSearch');
                
                console.log('DOM elements found:', {
                    baselineList: !!baselineList,
                    multiBaselineSearch: !!multiBaselineSearch
                });
                
                if (!baselineList || !multiBaselineSearch) {
                    console.error('Required DOM elements not found in updateBaselineMenu');
                    return;
                }
                
                const searchTerm = multiBaselineSearch.value.toLowerCase();
                console.log('Search term:', searchTerm);
                
                // 如果没有选择任何文件，显示提示
                if (multiSelectedFiles.length === 0) {
                    console.log('No files selected, showing placeholder');
                    baselineList.innerHTML = '<span class="dropdown-item-text text-muted">请先选择文件</span>';
                    return;
                }
                
                let filteredFiles = multiSelectedFiles;
                if (searchTerm) {
                    filteredFiles = multiSelectedFiles.filter(file => 
                        file.filename.toLowerCase().includes(searchTerm)
                    );
                }
                
                console.log('Filtered files:', filteredFiles);
                
                if (filteredFiles.length === 0) {
                    baselineList.innerHTML = '<span class="dropdown-item-text text-muted">没有匹配的文件</span>';
                } else {
                    const menuHtml = filteredFiles.map(file => 
                        `<a class="dropdown-item" href="#" onclick="selectBaselineFile(${file.id}, '${file.filename}'); return false;">${file.filename}</a>`
                    ).join('');
                    console.log('Setting menu HTML:', menuHtml);
                    baselineList.innerHTML = menuHtml;
                }
                
                // 调试信息
                console.log('updateBaselineMenu completed successfully, multiSelectedFiles:', multiSelectedFiles.length, multiSelectedFiles);
            }

            // 选择基准文件
            window.selectBaselineFile = function(id, filename) {
                const baselineSearch = document.getElementById('multiBaselineSearch');
                baselineSearch.value = filename;
                btnCompare.disabled = false;
                
                // 关闭下拉菜单
                const dropdown = bootstrap.Dropdown.getInstance(baselineSearch);
                if (dropdown) {
                    dropdown.hide();
                } else {
                    // 如果实例不存在，手动隐藏菜单
                    const menu = document.getElementById('multiBaselineMenu');
                    if (menu) {
                        menu.classList.remove('show');
                        baselineSearch.setAttribute('aria-expanded', 'false');
                    }
                }
            };

            // 获取选中的基准文件ID
            function getSelectedBaselineId() {
                const baselineValue = document.getElementById('multiBaselineSearch').value.trim();
                if (!baselineValue) {
                    return null;
                }
                const selectedFile = multiSelectedFiles.find(file => file.filename === baselineValue);
                return selectedFile ? selectedFile.id : null;
            }

            // 渲染对比结果表格
            function renderCompareTable(data) {
                console.log('renderCompareTable called with data:', data);

                const tbody = document.getElementById('multiCompareTableBody');
                if (!tbody) return;

                const baselineFile = data.baseline_file;
                const fileComparisons = data.file_comparisons || [];

                const total = fileComparisons.length;
                tbody.innerHTML = '';
                if (total === 0){
                    tbody.innerHTML = '<tr><td colspan="5" class="text-center text-muted">暂无对比数据</td></tr>';
                    const countDiv0 = document.getElementById('multiCompareCounts');
                    if (countDiv0) countDiv0.textContent = '共 0 个文件';
                    return;
                }
                const frag = document.createDocumentFragment();
                fileComparisons.forEach((comparison) => {
                        const row = document.createElement('tr');
                        const cleanBaselineName = baselineFile.name.replace(/_SubList\.xls?$/i, '');
                        const cleanComparisonName = comparison.filename.replace(/_SubList\.xls?$/i, '');
                        const totalChanges = (comparison.added || 0) + (comparison.removed || 0);
                        row.innerHTML = `
                            <td>
                                <span class="badge bg-primary me-1">文件</span>
                                <span title="${comparison.filename}">${cleanComparisonName}</span>
                                <span class="text-muted mx-2">VS</span>
                                <span class="badge bg-dark me-1">基准</span>
                                <span title="${baselineFile.name}">${cleanBaselineName}</span>
                            </td>
                            <td><span class="badge bg-success">${comparison.added || 0}</span></td>
                            <td><span class="badge bg-danger">${comparison.removed || 0}</span></td>
                            <td><span class="badge bg-info">${totalChanges}</span></td>
                            <td>
                                <button class="btn btn-sm btn-outline-primary" onclick="downloadFileComparison(${comparison.file_id}, '${comparison.filename}')">
                                    <i class="fa fa-download me-1"></i>下载
                                </button>
                            </td>
                        `;
                        frag.appendChild(row);
                });
                tbody.appendChild(frag);
                const countDiv = document.getElementById('multiCompareCounts');
                if (countDiv) countDiv.textContent = `共 ${total} 个文件`;
            }

            // 下载单个文件对比结果
            window.downloadFileComparison = async function(fileId, filename) {
                if (!lastPayload) { alert('请先对比'); return; }
                try {
                    const csrfToken = document.querySelector('meta[name="csrf-token"]');
                    if (!csrfToken || !csrfToken.content) {
                        alert('CSRF token not found');
                        return;
                    }
                    
                    const res = await fetch('/api/file_compare_multi/download', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'X-CSRFToken': csrfToken.content
                        },
                        body: JSON.stringify({
                            mode: 'single_file',
                            file_id: fileId,
                            payload: lastPayload
                        })
                    });
                    if (!res.ok) { alert('下载失败'); return; }
                    const blob = await res.blob();
                    const url = URL.createObjectURL(blob);
                    const a = document.createElement('a');
                    a.href = url;
                    a.download = `${filename}_对比明细.xlsx`;
                    a.click();
                    URL.revokeObjectURL(url);
                } catch (e) {
                    console.error(e);
                    alert('下载失败');
                }
            };

            // 移除文件
            window.removeMultiFile = function(id) {
                multiSelectedFiles = multiSelectedFiles.filter(f => f.id !== id);
                console.log('removeMultiFile called, remaining files:', multiSelectedFiles.length);
                // 立即刷新计数
                refreshSelectedCounts();
                
                // 立即更新已选文件显示
                tryUpdateSelectedFilesDisplay();
                
                // 延迟更新基准文件菜单，确保模态框已显示
                setTimeout(() => {
                    tryUpdateBaselineMenu();
                }, 300);
                
                // 延迟执行，确保DOM已准备好，并且模态框已完全显示
                setTimeout(() => {
                    updateMultiSelection();
                    refreshSelectedCounts();
                }, 300);
                // 延迟更新表格中的复选框状态，确保DOM已准备好
                setTimeout(() => {
                    const checkbox = document.querySelector(`input[onchange*="${id}"]`);
                    if (checkbox) checkbox.checked = false;
                    refreshSelectedCounts();
                    updateSelectAllState();
                }, 400);
            };

            // 清空选择
            window.clearMultiSelection = function() {
                multiSelectedFiles = [];
                console.log('clearMultiSelection called, cleared all files');
                // 立即刷新计数
                refreshSelectedCounts();
                
                // 立即更新已选文件显示
                tryUpdateSelectedFilesDisplay();
                
                // 延迟更新基准文件菜单，确保模态框已显示
                setTimeout(() => {
                    tryUpdateBaselineMenu();
                }, 300);
                
                // 延迟执行，确保DOM已准备好，并且模态框已完全显示
                setTimeout(() => {
                    updateMultiSelection();
                    refreshSelectedCounts();
                }, 300);
                // 延迟更新表格中的复选框状态，确保DOM已准备好
                setTimeout(() => {
                    const checkboxes = document.querySelectorAll('#multiFileTableBody input[type="checkbox"]');
                    if (checkboxes) {
                        checkboxes.forEach(cb => cb.checked = false);
                    }
                    refreshSelectedCounts();
                }, 400);
                // 延迟执行，确保DOM已准备好
                setTimeout(() => {
                    updateSelectAllState();
                    refreshSelectedCounts();
                }, 500);
                // 同步清空底部的对比结果区域
                try {
                    if (typeof clearMultiCompareUI === 'function') clearMultiCompareUI();
                    lastPayload = null;
                    const resultBox = document.getElementById('multiCompareResult');
                    if (resultBox) resultBox.style.display = 'none';
                } catch (e) {}
                // 回到未选择来源的初始状态
                activeSource = null;
                updateSourceUI();
            };

            // 清空搜索
            window.clearMultiSearch = function() {
                const multiFileSearchInput = document.getElementById('multiFileSearchInput');
                if (multiFileSearchInput) {
                    multiFileSearchInput.value = '';
                    searchMultiFiles(1);
                }
            };

            // 清空EO搜索
            window.clearMultiEoSearch = function() {
                const multiEoSearchInput = document.getElementById('multiEoSearchInput');
                if (multiEoSearchInput) {
                    multiEoSearchInput.value = '';
                    searchMultiFiles(1);
                }
            };

            // 重置搜索
            window.resetMultiSearch = function() {
                const multiFileSearchInput = document.getElementById('multiFileSearchInput');
                const multiEoSearchInput = document.getElementById('multiEoSearchInput');
                if (multiFileSearchInput && multiEoSearchInput) {
                    multiFileSearchInput.value = '';
                    multiEoSearchInput.value = '';
                    searchMultiFiles(1);
                }
            };

            // 搜索函数
            window.searchMultiFiles = searchMultiFiles;

            // 模态框显示时加载文件列表
            if (modalEl) {
                modalEl.addEventListener('show.bs.modal', function() {
                    // 进入多文件对比流程，禁用其它来源入口
                    activeSource = 'multi';
                    updateSourceUI();
                    // 每次打开前重置已选与UI，避免残留
                    multiSelectedFiles = [];
                    refreshSelectedCounts(0);
                    const selectedDiv = document.getElementById('multiSelectedFiles');
                    if (selectedDiv) selectedDiv.innerHTML = '<div class="text-muted">请从左侧选择SubList文件</div>';
                    const baselineSearch = document.getElementById('multiBaselineSearch');
                    if (baselineSearch) {
                        baselineSearch.value = '';
                        baselineSearch.disabled = true;
                        baselineSearch.placeholder = '请先选择文件';
                    }
                    const baselineList = document.getElementById('multiBaselineList');
                    if (baselineList) baselineList.innerHTML = '<span class="dropdown-item-text text-muted">请先选择文件</span>';
                    const tbody = document.getElementById('multiFileTableBody');
                    if (tbody) tbody.innerHTML = '';
                    const selectAll = document.getElementById('multiSelectAll');
                    if (selectAll) { selectAll.checked = false; selectAll.indeterminate = false; }
                    // 再拉取列表
                    searchMultiFiles(1);
                });
                
                // 模态框完全显示后，延迟执行初始化操作
                modalEl.addEventListener('shown.bs.modal', function() {
                    console.log('Modal fully shown, DOM should be ready');
                    // 延迟执行，确保所有DOM元素都已准备好
                    setTimeout(() => {
                        console.log('Modal initialization timeout completed');
                        // 打开时默认无选择
                        updateMultiSelection();
                        
                        // 确保基准文件菜单被正确初始化
                        console.log('Initializing baseline menu...');
                        tryUpdateBaselineMenu();
                    }, 300);
                });
                // 关闭弹窗：如果未执行对比（没有生成 lastPayload 或结果区未展示），恢复其它入口
                modalEl.addEventListener('hidden.bs.modal', function() {
                    const resultBox = document.getElementById('multiCompareResult');
                    const hasResult = resultBox && resultBox.style.display !== 'none' && resultBox.innerHTML.trim() !== '';
                    if (!lastPayload || !hasResult) {
                        activeSource = null;
                        updateSourceUI();
                    }
                });
            }

            // 绑定全选复选框事件 - 使用事件委托
            document.addEventListener('change', function(e) {
                if (e.target && e.target.id === 'multiSelectAll') {
                    // 延迟执行，确保DOM已准备好，并且模态框已完全显示
                    setTimeout(() => {
                        toggleSelectAll();
                    }, 200);
                } else if (e.target && e.target.id === 'multiUsageSelectAll') {
                    // 延迟执行，确保DOM已准备好，并且模态框已完全显示
                    setTimeout(() => {
                        toggleMultiUsageSelectAll();
                    }, 200);
                }
            });

            // 基准文件搜索输入事件
            const multiBaselineSearch = document.getElementById('multiBaselineSearch');
            if (multiBaselineSearch) {
                multiBaselineSearch.addEventListener('input', function() {
                    updateBaselineMenu();
                    // 检查输入的值是否匹配某个文件
                    const inputValue = this.value.trim();
                    if (inputValue) {
                        const matchedFile = multiSelectedFiles.find(file => file.filename === inputValue);
                        btnCompare.disabled = !matchedFile;
                    } else {
                        btnCompare.disabled = true;
                    }
                });
            }

            // 保持开始对比不清空选择，避免点击时判定为空

            // 搜索框点击事件 - 只在点击时显示下拉菜单
            if (multiBaselineSearch) {
                multiBaselineSearch.addEventListener('click', function(e) {
                    e.stopPropagation();
                    if (!this.disabled) {
                        console.log('Click event: updating baseline menu...');
                        // 先更新菜单内容
                        updateBaselineMenu();
                        // 延迟显示下拉菜单，确保内容已更新
                        setTimeout(() => {
                            console.log('Click event: showing dropdown...');
                            const dropdown = bootstrap.Dropdown.getInstance(this);
                            if (!dropdown) {
                                new bootstrap.Dropdown(this, { autoClose: false }).show();
                            } else {
                                dropdown.show();
                            }
                        }, 50);
                    }
                });
                
                // 搜索框输入事件 - 实时过滤菜单内容
                multiBaselineSearch.addEventListener('input', function() {
                    console.log('Input event: filtering baseline menu...');
                    updateBaselineMenu();
                });
            }

            // 点击外部区域关闭下拉菜单
            document.addEventListener('click', function(e) {
                const searchInput = document.getElementById('multiBaselineSearch');
                const menu = document.getElementById('multiBaselineMenu');
                
                // 检查必要的DOM元素是否存在
                if (!searchInput || !menu) {
                    return;
                }
                
                // 如果点击的不是搜索框和菜单，则关闭菜单
                if (!searchInput.contains(e.target) && !menu.contains(e.target)) {
                    const dropdown = bootstrap.Dropdown.getInstance(searchInput);
                    if (dropdown) {
                        dropdown.hide();
                    } else {
                        menu.classList.remove('show');
                        searchInput.setAttribute('aria-expanded', 'false');
                    }
                }
            });

            // 开始对比
            if (btnCompare) {
                btnCompare.addEventListener('click', async ()=>{
                    const baselineId = getSelectedBaselineId();
                    const fileIds = multiSelectedFiles.map(f => f.id);
                    if(!fileIds.length || !baselineId){ alert('请选择文件和基准文件'); return; }
                    if(!fileIds.includes(baselineId)){ alert('基准文件必须包含在选择的文件中'); return; }
                    try{
                        const csrfToken = document.querySelector('meta[name="csrf-token"]');
                        if (!csrfToken || !csrfToken.content) {
                            alert('CSRF token not found');
                            return;
                        }
                        
                        console.log('Sending comparison request:', { baseline_file_id: baselineId, file_ids: fileIds });
                        
                        const res = await fetch('/api/file_compare_multi', {
                            method:'POST', headers:{'Content-Type':'application/json','X-CSRFToken':csrfToken.content},
                            body: JSON.stringify({ baseline_file_id: baselineId, file_ids: fileIds })
                        });
                        
                        console.log('Response status:', res.status);
                        const data = await res.json();
                        console.log('Comparison response data:', data);
                        
                        if(!data.success){ alert(data.error||'处理失败'); return; }
                        lastPayload = data;
                        
                        if (baselineText) baselineText.textContent = `基准：${data.baseline_file.name} (ID: ${data.baseline_file.id})`;
                        if (sumBox) {
                            const s = data.summary||{};
                            console.log('Summary data:', s);
                            sumBox.innerHTML = `总键数 <span class='badge bg-secondary'>${s.total_keys||0}</span> `+
                                `增加 <span class='badge bg-success'>${s.added||0}</span> 减少 <span class='badge bg-danger'>${s.removed||0}`;
                        }
                        
                        // 渲染对比结果表格
                        console.log('Rendering comparison table with data:', data);
                        renderCompareTable(data);
                        
                        if (resultBox) resultBox.style.display = '';
                        if (modalEl) {
                            const modal = bootstrap.Modal.getInstance(modalEl);
                            if (modal) modal.hide();
                        }
                        // 多文件对比已执行，清空其它对比方式区域可能残留的结果
                        if (typeof clearOtherCompareUI === 'function') clearOtherCompareUI();
                        // 保持在“多文件”流程，禁用本地/文件管理入口，显示清空按钮
                        activeSource = 'multi';
                        updateSourceUI();
                    }catch(e){ console.error(e); alert('处理失败'); }
                });
            }

            const btnDownloadSummary = document.getElementById('btnDownloadSummary');
            if (btnDownloadSummary) {
                btnDownloadSummary.addEventListener('click', async()=>{
                    if(!lastPayload){ alert('请先对比'); return; }
                    try {
                        const csrfToken = document.querySelector('meta[name="csrf-token"]');
                        if (!csrfToken || !csrfToken.content) {
                            alert('CSRF token not found');
                            return;
                        }
                        
                        const res = await fetch('/api/file_compare_multi/download', { 
                            method:'POST', 
                            headers:{'Content-Type':'application/json','X-CSRFToken':csrfToken.content}, 
                            body: JSON.stringify({ mode:'summary', payload: lastPayload }) 
                        });
                        if(!res.ok){ alert('下载失败'); return; }
                        const blob = await res.blob();
                        const url = URL.createObjectURL(blob);
                        const a = document.createElement('a'); 
                        a.href=url; 
                        a.download='SubList多文件对比_汇总.xlsx'; 
                        a.click(); 
                        URL.revokeObjectURL(url);
                    } catch (e) {
                        console.error(e);
                        alert('下载失败');
                    }
                });
            }

            // 工具函数：清空多文件对比结果区域
            function clearMultiCompareUI(){
                try { lastPayload = null; } catch(e) {}
                const resultBox = document.getElementById('multiCompareResult');
                const sumBox = document.getElementById('multiSummary');
                const tbody = document.getElementById('multiCompareTableBody');
                const countDiv = document.getElementById('multiCompareCounts');
                if (sumBox) sumBox.innerHTML = '';
                if (tbody) tbody.innerHTML = '';
                if (countDiv) countDiv.textContent = '共 0 个文件';
                if (resultBox) resultBox.style.display = 'none';
            }

            // 预留清空其它对比方式UI（关键列/合并单元）的钩子
            function clearOtherCompareUI(){
                // 如果页面还有其它结果区域，可在此清空
            }
            
            const btnDownloadSplit = document.getElementById('btnDownloadSplit');
            if (btnDownloadSplit) {
                btnDownloadSplit.addEventListener('click', async()=>{
                    if(!lastPayload){ alert('请先对比'); return; }
                    try {
                        const csrfToken = document.querySelector('meta[name="csrf-token"]');
                        if (!csrfToken || !csrfToken.content) {
                            alert('CSRF token not found');
                            return;
                        }
                        
                        const res = await fetch('/api/file_compare_multi/download', { 
                            method:'POST', 
                            headers:{'Content-Type':'application/json','X-CSRFToken':csrfToken.content}, 
                            body: JSON.stringify({ mode:'split_zip', payload: lastPayload }) 
                        });
                        if(!res.ok){ alert('下载失败'); return; }
                        const blob = await res.blob();
                        const url = URL.createObjectURL(blob);
                        const a = document.createElement('a'); 
                        a.href=url; 
                        a.download='SubList多文件对比_拆分.zip'; 
                        a.click(); 
                        URL.revokeObjectURL(url);
                    } catch (e) {
                        console.error(e);
                        alert('下载失败');
                    }
                });
            }

            const btnDownloadOverview = document.getElementById('btnDownloadOverview');
            if (btnDownloadOverview) {
                btnDownloadOverview.addEventListener('click', async()=>{
                    if(!lastPayload){ alert('请先对比'); return; }
                    try {
                        const csrfToken = document.querySelector('meta[name="csrf-token"]');
                        if (!csrfToken || !csrfToken.content) {
                            alert('CSRF token not found');
                            return;
                        }
                        const res = await fetch('/api/file_compare_multi/download', {
                            method:'POST',
                            headers:{'Content-Type':'application/json','X-CSRFToken':csrfToken.content},
                            body: JSON.stringify({ mode:'overview', payload: lastPayload })
                        });
                        if(!res.ok){ alert('下载失败'); return; }
                        const blob = await res.blob();
                        const url = URL.createObjectURL(blob);
                        const a = document.createElement('a');
                        a.href = url;
                        a.download = 'SubList多文件对比_数据汇总.xlsx';
                        a.click();
                        URL.revokeObjectURL(url);
                    } catch (e) {
                        console.error(e);
                        alert('下载失败');
                    }
                });
            }
        })();

        // 获取用于Excel抬头/文件名的标签（去扩展名）
        function getExcelHeaderLabels() {
            // 优先使用最近一次对比的文件名
            const n1 = (lastFileNames && lastFileNames[0]) ? lastFileNames[0] : ((typeof subPno1 === 'string' && subPno1) ? subPno1 : (fileQueue[0]?.name || '文件1'));
            const n2 = (lastFileNames && lastFileNames[1]) ? lastFileNames[1] : ((typeof subPno2 === 'string' && subPno2) ? subPno2 : (fileQueue[1]?.name || '文件2'));
            const f1 = formatHeaderFilename(n1);
            const f2 = formatHeaderFilename(n2);
            return [f1, f2];
        }

        // 创建增加和删除回路合并工作表
        // 检测差异列
        function detectDiffColumns() {
            const headersForExport = getCurrentHeadersFromDOM();
            const HEADERS = (headersForExport.length > 0 ? headersForExport : headers.slice());
            const addedTable = document.getElementById('addedTable');
            const deletedTable = document.getElementById('deletedTable');

            if (!addedTable || !deletedTable) return HEADERS;

            const addedRows = Array.from(addedTable.querySelectorAll('tbody tr'));
            const deletedRows = Array.from(deletedTable.querySelectorAll('tbody tr'));
            let keyIdx = HEADERS.indexOf(keyColumn);
            if (keyIdx === -1) keyIdx = HEADERS.indexOf('回路合并');
            if (keyIdx === -1) keyIdx = 0;

            // 记录有差异的列索引
            const diffColumns = new Set();
            diffColumns.add(keyIdx); // 始终包含关键列

            // 查找修改的行并检测差异列
            addedRows.forEach(addedRow => {
                const keyValue = (addedRow.cells[keyIdx] && addedRow.cells[keyIdx].textContent) || '';

                for (let j = 0; j < deletedRows.length; j++) {
                    const deletedRow = deletedRows[j];
                    const deletedKeyValue = (deletedRow.cells[keyIdx] && deletedRow.cells[keyIdx].textContent) || '';

                    if (keyValue === deletedKeyValue) {
                        // 检查每一列是否有差异
                        for (let k = 0; k < HEADERS.length; k++) {
                            if (k === keyIdx) continue;
                            
                            const addedValue = addedRow.cells[k].textContent;
                            const deletedValue = deletedRow.cells[k].textContent;

                            if (addedValue !== deletedValue) {
                                diffColumns.add(k);
                            }
                        }
                        break;
                    }
                }
            });

            // 如果只有关键列有差异，返回所有列
            if (diffColumns.size === 1) {
                return HEADERS;
            }

            // 返回差异列的标题
            return HEADERS.filter((header, index) => diffColumns.has(index));
        }

        function createCombinedSheet(workbook) {
            // 使用当前DOM中的表头，避免依赖全局headers在不同模式下被复原造成不一致
            const headersForExport = getCurrentHeadersFromDOM();
            const ALL_HEADERS = (headersForExport.length > 0 ? headersForExport : headers.slice());
            // 只显示差异列
            const HEADERS = detectDiffColumns();
            // 获取差异列的索引
            const diffColumnIndices = HEADERS.map(header => ALL_HEADERS.indexOf(header));
            
            const addedTable = document.getElementById('addedTable');
            const deletedTable = document.getElementById('deletedTable');

            if (!addedTable || !deletedTable) return;

            // 预先统计数量与标题信息
            const addedRows = Array.from(addedTable.querySelectorAll('tbody tr'));
            const deletedRows = Array.from(deletedTable.querySelectorAll('tbody tr'));
            const addedCount = typeof lastAddedCount === 'number' ? lastAddedCount : addedRows.length;
            const deletedCount = typeof lastDeletedCount === 'number' ? lastDeletedCount : deletedRows.length;
            const labels = getExcelHeaderLabels();
            const headerLine = `${labels[1]}  --->  ${labels[0]}   +${addedCount}  -${deletedCount}`;

            // 创建工作表
            const worksheet = workbook.addWorksheet('回路变更记录');

            // 顶部总览标题行
            const overviewRow = worksheet.addRow([headerLine]);
            overviewRow.font = { size: 14, bold: true };
            overviewRow.alignment = { horizontal: 'center' };
            try {
                // 合并第一行到所有列，增强可读性
                const colCount = Math.max(headers.length, 3);
                worksheet.mergeCells(1, 1, 1, colCount);
            } catch (e) {}

            // 空一行
            worksheet.addRow([]);

            // 添加表头（仅一次，供"增加/删除"两段共用）
            const headerRow = worksheet.addRow(HEADERS);
            headerRow.font = { bold: true, color: { argb: 'FFFFFFFF' } };
            headerRow.alignment = { horizontal: 'center' };
            headerRow.eachCell((cell, colNumber) => {
                cell.fill = {
                    type: 'pattern',
                    pattern: 'solid',
                    fgColor: { argb: 'FF003E7E' } // 深蓝
                };
                cell.border = {
                    top: { style: 'thin' },
                    left: { style: 'thin' },
                    bottom: { style: 'thin' },
                    right: { style: 'thin' }
                };
            });

            // 准备自适应列宽统计（按字符长度）
            const colMaxChars = HEADERS.map(h => String(h ?? '').length);

            // 增加回路（仅在有数据时渲染）
            if (addedCount > 0) {
                const titleRow = worksheet.addRow(['增加回路']);
                titleRow.font = { size: 12, bold: true };
                titleRow.alignment = { horizontal: 'left' };
                titleRow.height = 20;
                try {
                    const colCount2 = Math.max(HEADERS.length, 3);
                    worksheet.mergeCells(titleRow.number, 1, titleRow.number, colCount2);
                } catch (e) {}
                titleRow.eachCell((cell) => {
                    cell.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FFF9F2CC' } }; // 浅黄
                    cell.border = { top: { style: 'thin' }, left: { style: 'thin' }, bottom: { style: 'thin' }, right: { style: 'thin' } };
                });

                // 添加增加回路数据
                addedRows.forEach(row => {
                    // 只获取差异列的数据
                    const rowCells = Array.from(row.cells);
                    const rowData = diffColumnIndices.map(index => rowCells[index].textContent);
                    const excelRow = worksheet.addRow(rowData);
                    // 记录最大字符数
                    rowData.forEach((v, idx) => {
                        const len = String(v ?? '').length;
                        if (len > colMaxChars[idx]) colMaxChars[idx] = len;
                    });

                    // 应用行样式
                    excelRow.eachCell((cell, colNumber) => {
                        cell.border = {
                            top: { style: 'thin' },
                            left: { style: 'thin' },
                            bottom: { style: 'thin' },
                            right: { style: 'thin' }
                        };

                        // 应用背景色
                        if (row.classList.contains('added')) {
                            cell.fill = {
                                type: 'pattern',
                                pattern: 'solid',
                                fgColor: { argb: 'FFE6FFED' } // 浅绿色
                            };
                        }

                        // 应用文本颜色和样式
                        const originalColIndex = diffColumnIndices[colNumber - 1];
                        applyCellStyles(cell, row.cells[originalColIndex]);
                    });
                });
            }

            // 删除段不再重复表头（与增加段共用一次表头）

            // 删除回路（仅在有数据时渲染）
            if (deletedCount > 0) {
                const deletedTitleRow = worksheet.addRow(['删除回路']);
                deletedTitleRow.font = { size: 12, bold: true };
                deletedTitleRow.alignment = { horizontal: 'left' };
                deletedTitleRow.height = 20;
                try {
                    const colCount3 = Math.max(HEADERS.length, 3);
                    worksheet.mergeCells(deletedTitleRow.number, 1, deletedTitleRow.number, colCount3);
                } catch (e) {}
                deletedTitleRow.eachCell((cell) => {
                    cell.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FFF9F2CC' } };
                    cell.border = { top: { style: 'thin' }, left: { style: 'thin' }, bottom: { style: 'thin' }, right: { style: 'thin' } };
                });

                // 添加删除回路数据
                deletedRows.forEach(row => {
                    // 只获取差异列的数据
                    const rowCells = Array.from(row.cells);
                    const rowData = diffColumnIndices.map(index => rowCells[index].textContent);
                    const excelRow = worksheet.addRow(rowData);
                    // 记录最大字符数
                    rowData.forEach((v, idx) => {
                        const len = String(v ?? '').length;
                        if (len > colMaxChars[idx]) colMaxChars[idx] = len;
                    });

                    // 应用行样式
                    excelRow.eachCell((cell, colNumber) => {
                        cell.border = {
                            top: { style: 'thin' },
                            left: { style: 'thin' },
                            bottom: { style: 'thin' },
                            right: { style: 'thin' }
                        };

                        // 应用背景色（删除行：浅红）
                        if (row.classList.contains('deleted')) {
                            cell.fill = {
                                type: 'pattern',
                                pattern: 'solid',
                                fgColor: { argb: 'FFFDECEA' }
                            };
                        }

                        // 应用文本颜色和样式
                        const originalColIndex = diffColumnIndices[colNumber - 1];
                        applyCellStyles(cell, row.cells[originalColIndex]);
                    });
                });
            }
            // 以上已完成"删除回路"渲染

            // 设置列宽：根据内容长度自适应（字符近似宽度）
            HEADERS.forEach((_, index) => {
                const width = Math.min(Math.max((colMaxChars[index] || 10) + 2, 10), 45);
                worksheet.getColumn(index + 1).width = width;
            });
        }

        // 应用单元格样式
        function applyCellStyles(excelCell, htmlCell) {
            // 应用文本颜色
            const textColor = getComputedStyleValue(htmlCell, 'color');
            if (textColor) {
                excelCell.font = {
                    ...excelCell.font,
                    color: { argb: cssColorToExcelRGB(textColor) }
                };
            }

            // 应用字体粗细
            const fontWeight = getComputedStyleValue(htmlCell, 'font-weight');
            if (fontWeight === 'bold' || fontWeight >= 700) {
                excelCell.font = {
                    ...excelCell.font,
                    bold: true
                };
            }

            // 应用斜体
            const fontStyle = getComputedStyleValue(htmlCell, 'font-style');
            if (fontStyle === 'italic') {
                excelCell.font = {
                    ...excelCell.font,
                    italic: true
                };
            }

            // 应用下划线
            const textDecoration = getComputedStyleValue(htmlCell, 'text-decoration');
            if (textDecoration && textDecoration.includes('underline')) {
                excelCell.font = {
                    ...excelCell.font,
                    underline: true
                };
            }

            // 根据差异高亮类，设置字体为蓝色（导出与页面一致）
            try {
                if (htmlCell && htmlCell.classList && htmlCell.classList.contains('diff-cell')) {
                    excelCell.font = { ...(excelCell.font||{}), color: { argb: 'FF0000FF' } };
                }
            } catch (e) { /* 忽略样式读取错误 */ }
        }

        // 创建修改回路工作表
        function createModifiedSheet(workbook) {
            // 使用DOM表头，保证与页面一致
            const headersForExport = getCurrentHeadersFromDOM();
            const ALL_HEADERS = (headersForExport.length > 0 ? headersForExport : headers.slice());
            // 检测差异列
            const DIFF_HEADERS = detectDiffColumns();
            // 获取差异列的索引
            const diffColumnIndices = DIFF_HEADERS.map(header => ALL_HEADERS.indexOf(header));
            
            let keyIdx = ALL_HEADERS.indexOf(keyColumn);
            if (keyIdx === -1) keyIdx = ALL_HEADERS.indexOf('回路合并');
            if (keyIdx === -1) keyIdx = 0; // 兜底
            
            // 获取关键列在差异列中的索引
            const diffKeyIdx = diffColumnIndices.indexOf(keyIdx);
            
            const addedTable = document.getElementById('addedTable');
            const deletedTable = document.getElementById('deletedTable');

            if (!addedTable || !deletedTable) return;

            const addedRows = Array.from(addedTable.querySelectorAll('tbody tr'));
            const deletedRows = Array.from(deletedTable.querySelectorAll('tbody tr'));

            // 创建修改工作表数据
            const modifiedRows = [];

            // 查找修改的行
            addedRows.forEach(addedRow => {
                const keyValue = (addedRow.cells[keyIdx] && addedRow.cells[keyIdx].textContent) || '';

                // 查找删除表中对应的行
                for (let j = 0; j < deletedRows.length; j++) {
                    const deletedRow = deletedRows[j];
                    const deletedKeyValue = (deletedRow.cells[keyIdx] && deletedRow.cells[keyIdx].textContent) || '';

                    if (keyValue === deletedKeyValue) {
                        // 找到匹配的行，检查是否有差异
                        let hasDiff = false;

                        for (let k = 0; k < HEADERS.length; k++) {
                            if (k === keyIdx) continue;

                            const addedValue = addedRow.cells[k].textContent;
                            const deletedValue = deletedRow.cells[k].textContent;

                            if (addedValue !== deletedValue) {
                                hasDiff = true;
                                break;
                            }
                        }

                        if (hasDiff) {
                            modifiedRows.push({
                                addedRow: addedRow,
                                deletedRow: deletedRow
                            });
                        }

                        break;
                    }
                }
            });

            if (modifiedRows.length > 0) {
                // 创建工作表
                const worksheet = workbook.addWorksheet('修改回路');

                // 表头 - 只显示差异列
                const modifiedHeaders = [];
                DIFF_HEADERS.forEach(header => {
                    modifiedHeaders.push(`${header} (文件1)`);
                    modifiedHeaders.push(`${header} (文件2)`);
                    modifiedHeaders.push("差异");
                });

                const headerRow = worksheet.addRow(modifiedHeaders);
                headerRow.font = { bold: true };
                headerRow.alignment = { horizontal: 'center' };
                headerRow.eachCell((cell, colNumber) => {
                    cell.fill = {
                        type: 'pattern',
                        pattern: 'solid',
                        fgColor: { argb: 'FFE0E0E0' } // 浅灰色
                    };
                    cell.border = {
                        top: { style: 'thin' },
                        left: { style: 'thin' },
                        bottom: { style: 'thin' },
                        right: { style: 'thin' }
                    };
                });

                // 填充修改工作表数据
                modifiedRows.forEach(pair => {
                    const rowData = [];

                    // 只处理差异列
                    diffColumnIndices.forEach(index => {
                        const addedValue = pair.addedRow.cells[index].textContent;
                        const deletedValue = pair.deletedRow.cells[index].textContent;

                        rowData.push(addedValue);
                        rowData.push(deletedValue);
                        rowData.push(addedValue !== deletedValue ? "✗" : "✓");
                    });

                    const excelRow = worksheet.addRow(rowData);

                    // 应用样式
                    excelRow.eachCell((cell, colNumber) => {
                        cell.border = {
                            top: { style: 'thin' },
                            left: { style: 'thin' },
                            bottom: { style: 'thin' },
                            right: { style: 'thin' }
                        };

                        // 差异标记样式 - 修正：使用 colNumber 而非 col
                        if (colNumber % 3 === 0) { // 每3列中的第3列是差异标记 (索引从1开始)
                            if (cell.value === "✗") {
                                cell.font = {
                                    color: { argb: 'FFFF0000' }, // 红色
                                    bold: true
                                };

                                // 标记对应的两个值单元格
                                const valCol1 = colNumber - 2;
                                const valCol2 = colNumber - 1;

                                if (valCol1 > 0) {
                                    const valCell1 = excelRow.getCell(valCol1);
                                    valCell1.font = {
                                        color: { argb: 'FFFF0000' }, // 红色
                                        bold: true
                                    };
                                    // 变更值背景黄色
                                    valCell1.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FFFFF3CD' } };
                                }

                                if (valCol2 > 0) {
                                    const valCell2 = excelRow.getCell(valCol2);
                                    valCell2.font = {
                                        color: { argb: 'FFFF0000' }, // 红色
                                        bold: true
                                    };
                                    // 变更值背景黄色
                                    valCell2.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FFFFF3CD' } };
                                }
                            }
                        }
                        // 关键列样式
                        else if ((colNumber - 1) % 3 === 0 && HEADERS[Math.floor((colNumber - 1) / 3)] === keyColumn) {
                            cell.font = {
                                color: { argb: 'FF0000FF' }, // 蓝色
                                bold: true
                            };
                        }
                    });
                });

                // 设置列宽
                for (let i = 0; i < modifiedHeaders.length; i++) {
                    worksheet.getColumn(i + 1).width = 20;
                }
            }
        }

        // 创建修改详情工作表
        function createDetailsSheet(workbook) {
            // 使用DOM表头，保证与页面一致
            const headersForExport = getCurrentHeadersFromDOM();
            const HEADERS = (headersForExport.length > 0 ? headersForExport : headers.slice());
            let keyIdx = HEADERS.indexOf(keyColumn);
            if (keyIdx === -1) keyIdx = HEADERS.indexOf('回路合并');
            if (keyIdx === -1) keyIdx = 0;
            const addedTable = document.getElementById('addedTable');
            const deletedTable = document.getElementById('deletedTable');

            if (!addedTable || !deletedTable) return;

            const addedRows = Array.from(addedTable.querySelectorAll('tbody tr'));
            const deletedRows = Array.from(deletedTable.querySelectorAll('tbody tr'));

            // 创建详情工作表数据
            const detailsData = [];

            // 添加表头
            detailsData.push([
                keyColumn,
                "变更字段",
                "文件1值",
                "文件2值"
            ]);

            // 查找修改的行和列
            addedRows.forEach(addedRow => {
                const keyValue = (addedRow && addedRow.cells && addedRow.cells[keyIdx] && addedRow.cells[keyIdx].textContent) || '';

                // 查找删除表中对应的行
                for (let j = 0; j < deletedRows.length; j++) {
                    const deletedRow = deletedRows[j];
                    const deletedKeyValue = (deletedRow && deletedRow.cells && deletedRow.cells[keyIdx] && deletedRow.cells[keyIdx].textContent) || '';

                    if (keyValue === deletedKeyValue) {
                        // 找到匹配的行，检查是否有差异
                        for (let k = 0; k < HEADERS.length; k++) {
                            if (k === keyIdx) continue;

                            const addedValue = (addedRow && addedRow.cells && addedRow.cells[k] && addedRow.cells[k].textContent) || '';
                            const deletedValue = (deletedRow && deletedRow.cells && deletedRow.cells[k] && deletedRow.cells[k].textContent) || '';

                            if (addedValue !== deletedValue) {
                                // 找到差异，添加到详情表
                                detailsData.push([
                                    keyValue,
                                    HEADERS[k],
                                    addedValue,
                                    deletedValue
                                ]);
                            }
                        }

                        break;
                    }
                }
            });

            if (detailsData.length > 1) {
                // 创建工作表
                const worksheet = workbook.addWorksheet('修改详情');

                // 添加数据
                detailsData.forEach((rowData, rowIndex) => {
                    const row = worksheet.addRow(rowData);

                    // 应用样式
                    row.eachCell((cell, colNumber) => {
                        cell.border = {
                            top: { style: 'thin' },
                            left: { style: 'thin' },
                            bottom: { style: 'thin' },
                            right: { style: 'thin' }
                        };

                        // 表头样式
                        if (rowIndex === 0) {
                            cell.font = { bold: true };
                            cell.fill = {
                                type: 'pattern',
                                pattern: 'solid',
                                fgColor: { argb: 'FFE0E0E0' } // 浅灰色
                            };
                        }
                        // 关键列值样式
                        else if (colNumber === 1) {
                            cell.font = {
                                color: { argb: 'FF0000FF' }, // 蓝色
                                bold: true
                            };
                        }
                        // 差异值样式
                        else if (colNumber > 2) {
                            cell.font = {
                                color: { argb: 'FFFF0000' }, // 红色
                                bold: true
                            };
                            // 当文件1值与文件2值不一致时，为值单元格加黄底
                            const val1 = row.getCell(3).value;
                            const val2 = row.getCell(4).value;
                            if (val1 !== val2) {
                                if (colNumber === 3 || colNumber === 4) {
                                    cell.fill = {
                                        type: 'pattern',
                                        pattern: 'solid',
                                        fgColor: { argb: 'FFFFF3CD' }
                                    };
                                }
                            }
                        }
                    });
                });

                // 设置列宽
                // worksheet.getColumn(1).width = 25; // 关键列
                // worksheet.getColumn(2).width = 20; // 变更字段
                // worksheet.getColumn(3).width = 30; // 文件1值
                // worksheet.getColumn(4).width = 30; // 文件2值
            }
        }

        // 从DOM中读取当前表头
        function getCurrentHeadersFromDOM() {
            try {
                const ths = document.querySelectorAll('#addedTable thead th');
                const arr = Array.from(ths).map(th => (th.textContent || '').trim());
                return arr;
            } catch (e) {
                return [];
            }
        }

        // 初始化滚动同步
        function initScrollSync() {
            const addedContainer = document.getElementById('addedTableContainer');
            const deletedContainer = document.getElementById('deletedTableContainer');
            const scrollControl = document.getElementById('scrollControl');
            const scrollIndicator = document.getElementById('scrollIndicator');
            const scrollHandle = document.getElementById('scrollHandle');

            // 监听所有滚动容器的滚动事件
            const containers = [addedContainer, deletedContainer, scrollControl];

            // 设置一个变量来避免无限循环
            let isScrolling = false;

            // 为每个容器添加滚动事件监听器
            containers.forEach(container => {
                container.addEventListener('scroll', function() {
                    if (isScrolling) return;

                    isScrolling = true;
                    const scrollLeft = this.scrollLeft;

                    // 同步所有容器的滚动位置
                    containers.forEach(otherContainer => {
                        if (otherContainer !== this) {
                            otherContainer.scrollLeft = scrollLeft;
                        }
                    });

                    // 更新滚动指示器
                    updateScrollIndicator(scrollLeft);

                    isScrolling = false;
                });
            });

            // 为滚动指示器添加点击事件
            scrollIndicator.addEventListener('click', function(e) {
                const rect = this.getBoundingClientRect();
                const x = e.clientX - rect.left;
                const scrollWidth = this.offsetWidth - scrollHandle.offsetWidth;
                const scrollPercentage = x / scrollWidth;

                // 计算新的滚动位置
                const maxScrollLeft = addedContainer.scrollWidth - addedContainer.clientWidth;
                const newScrollLeft = maxScrollLeft * scrollPercentage;

                // 设置滚动位置
                containers.forEach(container => {
                    container.scrollLeft  = newScrollLeft;
                });

                e.preventDefault();
            });

            // 添加鼠标释放事件
            document.addEventListener('mouseup', function() {
                isDragging = false;
            });

            // 初始化滚动指示器
            updateScrollIndicator(0);
        }

        // 更新滚动指示器
        function updateScrollIndicator(scrollLeft) {
            const addedContainer = document.getElementById('addedTableContainer');
            const scrollIndicator = document.getElementById('scrollIndicator');
            const scrollHandle = document.getElementById('scrollHandle');

            // 计算内容宽度与容器宽度的比例
            const contentWidth = addedContainer.scrollWidth;
            const containerWidth = addedContainer.clientWidth;
            const ratio = containerWidth / contentWidth;

            // 设置滑块宽度
            scrollHandle.style.width = `${Math.max(30, ratio * scrollIndicator.offsetWidth)}px`;

            // 计算滑块位置
            const maxScrollLeft = contentWidth - containerWidth;
            const maxHandleLeft = scrollIndicator.offsetWidth - scrollHandle.offsetWidth;
            const handleLeft = (scrollLeft / maxScrollLeft) * maxHandleLeft;

            // 设置滑块位置
            scrollHandle.style.left = `${Math.max(0, Math.min(maxHandleLeft, handleLeft))}px`;
        }
        
        // 调试函数：显示当前状态
        window.debugMultiFileState = function() {
            console.log('=== 多文件对比状态调试 ===');
            console.log('multiSelectedFiles:', multiSelectedFiles);
            console.log('multiSelectedFiles.length:', multiSelectedFiles.length);
            
            const baselineSearch = document.getElementById('multiBaselineSearch');
            const baselineList = document.getElementById('multiBaselineList');
            const selectedDiv = document.getElementById('multiSelectedFiles');
            const btnCompare = document.getElementById('btnDoMultiCompare');
            
            console.log('DOM元素状态:', {
                baselineSearch: !!baselineSearch,
                baselineSearchDisabled: baselineSearch ? baselineSearch.disabled : 'N/A',
                baselineSearchValue: baselineSearch ? baselineSearch.value : 'N/A',
                baselineList: !!baselineList,
                selectedDiv: !!selectedDiv,
                btnCompare: !!btnCompare,
                btnCompareDisabled: btnCompare ? btnCompare.disabled : 'N/A'
            });
            
            if (baselineList) {
                console.log('基准文件菜单内容:', baselineList.innerHTML);
            }
            
            if (selectedDiv) {
                console.log('已选文件显示内容:', selectedDiv.innerHTML);
            }
            
            console.log('=== 调试结束 ===');
        };
