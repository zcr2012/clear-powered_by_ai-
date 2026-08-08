/**
 * Deep Disk Cleaner - Frontend Application
 * Handles UI interactions, API calls, and chart rendering.
 */

// ============================================
// Utilities
// ============================================

/** Escape HTML special chars to prevent XSS in innerHTML contexts. */
function escapeHtml(str) {
    if (str == null) return '';
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// ============================================
// Application State
// ============================================
const state = {
    scanPolling: null,
    dupTaskId: null,
    dupPolling: null,
    categoryChart: null,
    vizChart: null,
    vizPieChart: null,
};

// ============================================
// API Client
// ============================================
const API = {
    async get(url) {
        const res = await fetch(url);
        if (!res.ok) throw new Error(`API error: ${res.status}`);
        return res.json();
    },
    async post(url, data) {
        const res = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(data),
        });
        if (!res.ok) throw new Error(`API error: ${res.status}`);
        return res.json();
    },
};

// ============================================
// Navigation
// ============================================
document.querySelectorAll('.nav-item').forEach(item => {
    item.addEventListener('click', (e) => {
        e.preventDefault();
        const page = item.dataset.page;
        // Update nav
        document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
        item.classList.add('active');
        // Show page
        document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
        document.getElementById(`page-${page}`).classList.add('active');
        // Load page data
        switch (page) {
            case 'dashboard': loadDashboard(); break;
            case 'scan': loadScanPage(); break;
            case 'results': loadResults(); break;
            case 'large-files': loadLargeFiles(); break;
            case 'visualization': initVisualization(); break;
        }
    });
});

// ============================================
// Toast Notifications
// ============================================
function showToast(message, type = 'info', duration = 4000) {
    const container = document.getElementById('toastContainer');
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => {
        toast.style.opacity = '0';
        toast.style.transform = 'translateX(100%)';
        toast.style.transition = 'all 0.3s ease';
        setTimeout(() => toast.remove(), 300);
    }, duration);
}

// ============================================
// Formatting Helpers
// ============================================
function formatSize(bytes) {
    if (!bytes || bytes === 0) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    const k = 1024;
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    const val = bytes / Math.pow(k, i);
    return val < 10 ? val.toFixed(1) + ' ' + units[i] : Math.round(val) + ' ' + units[i];
}

function formatDate(timestamp) {
    if (!timestamp) return '-';
    const d = new Date(timestamp * 1000);
    return d.toLocaleDateString() + ' ' + d.toLocaleTimeString();
}

// ============================================
// Dashboard
// ============================================
async function loadDashboard() {
    await Promise.all([
        loadSystemInfo(),
        loadDiskInfo(),
        loadCleanableEstimates(),
    ]);
}

async function loadSystemInfo() {
    const container = document.getElementById('systemStats');
    try {
        const data = await API.get('/api/system/info');
        container.innerHTML = `
            <div class="stat-card">
                <div class="stat-icon stat-icon-blue">🖥️</div>
                <div class="stat-details">
                    <span class="stat-number">${data.cpu_count}核</span>
                    <span class="stat-label">CPU · ${data.cpu_percent}% 使用中</span>
                </div>
            </div>
            <div class="stat-card">
                <div class="stat-icon stat-icon-green">💾</div>
                <div class="stat-details">
                    <span class="stat-number">${formatSize(data.memory_total)}</span>
                    <span class="stat-label">内存 · ${formatSize(data.memory_available)} 可用</span>
                </div>
            </div>
            <div class="stat-card">
                <div class="stat-icon stat-icon-yellow">💻</div>
                <div class="stat-details">
                    <span class="stat-number">${data.hostname}</span>
                    <span class="stat-label">${data.platform} · Python ${data.python_version}</span>
                </div>
            </div>
            <div class="stat-card">
                <div class="stat-icon stat-icon-red">🧹</div>
                <div class="stat-details">
                    <span class="stat-number">Deep Cleaner</span>
                    <span class="stat-label">v1.0 · 就绪</span>
                </div>
            </div>
        `;
    } catch (err) {
        container.innerHTML = `<div class="stat-card">❌ 加载失败: ${err.message}</div>`;
    }
}

async function loadDiskInfo() {
    const container = document.getElementById('diskList');
    try {
        const data = await API.get('/api/disks');
        container.innerHTML = data.disks.map(d => {
            const percentColor = d.percent > 90 ? '#dc2626' : d.percent > 75 ? '#f59e0b' : '#16a34a';
            return `
                <div class="drive-item">
                    <div class="drive-icon">💿</div>
                    <div class="drive-info">
                        <div class="drive-name">${d.drive}</div>
                        <div class="drive-label">${d.label || d.fs_type} · ${d.fs_type}</div>
                    </div>
                    <div class="drive-stats">
                        <div class="drive-used" style="color:${percentColor}">${d.percent}% 已用</div>
                        <div class="drive-bar">
                            <div class="drive-bar-fill" style="width:${d.percent}%;background:${percentColor}"></div>
                        </div>
                        <div style="font-size:11px;color:#94a3b8;margin-top:2px;">
                            ${formatSize(d.used)} / ${formatSize(d.total)}
                        </div>
                    </div>
                </div>
            `;
        }).join('');
    } catch (err) {
        container.innerHTML = `<p style="color:var(--danger)">❌ 加载失败: ${err.message}</p>`;
    }
}

async function loadCleanableEstimates() {
    const container = document.getElementById('cleanableEstimates');
    try {
        const data = await API.get('/api/estimate');
        const categories = data.categories || {};
        const categoryNames = {
            system_temp: '系统临时文件',
            browser_chrome: 'Chrome 缓存',
            browser_edge: 'Edge 缓存',
            recycle_bin: '回收站',
            windows_update: 'Windows 更新缓存',
            thumbnail_cache: '缩略图缓存',
        };
        const categoryIcons = {
            system_temp: '🗑️',
            browser_chrome: '🌐',
            browser_edge: '🌐',
            recycle_bin: '♻️',
            windows_update: '🔄',
            thumbnail_cache: '🖼️',
        };

        let html = '<div class="category-list">';
        let totalSavable = 0;
        for (const [key, val] of Object.entries(categories)) {
            if (val.size > 0) {
                html += `
                    <div class="category-item">
                        <span class="category-name">${categoryIcons[key] || '📁'} ${categoryNames[key] || key}</span>
                        <span class="category-stats">${formatSize(val.size)} (${val.count} 个文件)</span>
                    </div>
                `;
                totalSavable += val.size;
            }
        }
        html += '</div>';
        html += `<div style="margin-top:16px;padding:12px;background:#eff6ff;border-radius:8px;text-align:center;">
            <strong style="font-size:18px;">总计可清理: ${formatSize(totalSavable)}</strong>
        </div>`;
        container.innerHTML = html;
    } catch (err) {
        container.innerHTML = `<p style="color:var(--danger)">❌ 加载失败: ${err.message}</p>`;
    }
}

// ============================================
// Scan Page
// ============================================
let selectedScanPaths = [];

async function loadScanPage() {
    try {
        const data = await API.get('/api/disks');
        const container = document.getElementById('pathSelector');
        container.innerHTML = data.disks.map(d => {
            // Normalize path: strip trailing backslash for safe HTML attribute usage
            const path = d.drive.replace(/\\+$/, '');
            const checked = selectedScanPaths.includes(path) ? 'checked' : '';
            return `
                <label class="drive-item ${checked ? 'selected' : ''}">
                    <input type="checkbox" data-path="${path}" ${checked}>
                    <span class="drive-icon">💿</span>
                    <span class="drive-info">
                        <span class="drive-name">${d.drive}</span>
                        <span class="drive-label">${d.label || '本地磁盘'} · ${formatSize(d.free)} 可用</span>
                    </span>
                    <span class="drive-stats">
                        <span>${d.percent}% 已用</span>
                    </span>
                </label>
            `;
        }).join('');

        // Use event delegation instead of inline onchange
        container.addEventListener('change', onPathCheckboxChange);
    } catch (err) {
        console.error('Failed to load disks:', err);
    }

    // Check current scan status
    checkScanStatus();
}

function onPathCheckboxChange(e) {
    if (e.target.type === 'checkbox' && e.target.hasAttribute('data-path')) {
        const path = e.target.dataset.path;
        const checked = e.target.checked;
        if (checked) {
            if (!selectedScanPaths.includes(path)) selectedScanPaths.push(path);
        } else {
            selectedScanPaths = selectedScanPaths.filter(p => p !== path);
        }
        // Update visual on all drive-items
        document.querySelectorAll('#pathSelector .drive-item').forEach(item => {
            const cb = item.querySelector('input[type="checkbox"]');
            item.classList.toggle('selected', cb.checked);
        });
    }
}

async function startScan() {
    if (selectedScanPaths.length === 0) {
        showToast('请至少选择一个扫描路径', 'warning');
        return;
    }

    try {
        await API.post('/api/scan/start', { paths: selectedScanPaths });
        showToast('扫描已开始', 'info');
        document.getElementById('btnStartScan').style.display = 'none';
        document.getElementById('btnStopScan').style.display = 'inline-flex';
        document.getElementById('scanProgressCard').style.display = 'block';
        // Start polling
        startScanPolling();
    } catch (err) {
        showToast(`启动扫描失败: ${err.message}`, 'error');
    }
}

async function stopScan() {
    try {
        await API.post('/api/scan/stop');
        showToast('扫描已停止', 'warning');
        stopScanPolling();
        document.getElementById('btnStartScan').style.display = 'inline-flex';
        document.getElementById('btnStopScan').style.display = 'none';
    } catch (err) {
        showToast(`停止扫描失败: ${err.message}`, 'error');
    }
}

function startScanPolling() {
    if (state.scanPolling) clearInterval(state.scanPolling);
    state.scanPolling = setInterval(checkScanStatus, 500);
}

function stopScanPolling() {
    if (state.scanPolling) {
        clearInterval(state.scanPolling);
        state.scanPolling = null;
    }
}

async function checkScanStatus() {
    try {
        const status = await API.get('/api/scan/status');
        updateScanUI(status);

        if (status.is_complete) {
            stopScanPolling();
            document.getElementById('btnStartScan').style.display = 'inline-flex';
            document.getElementById('btnStopScan').style.display = 'none';
            showToast('扫描完成！', 'success');
            // Auto-load results
            loadResults();
        }
    } catch (err) {
        console.error('Status check failed:', err);
    }
}

function updateScanUI(status) {
    document.getElementById('scanFilesCount').textContent = status.files_scanned.toLocaleString();
    document.getElementById('scanDirsCount').textContent = status.dirs_scanned.toLocaleString();
    document.getElementById('scanTotalSize').textContent = formatSize(status.total_size);
    document.getElementById('scanElapsed').textContent = status.elapsed + 's';

    if (status.current_path) {
        document.getElementById('currentFile').textContent = '扫描中: ' + status.current_path;
    }

    // Progress (indeterminate since we don't know total)
    const fill = document.getElementById('scanProgressFill');
    if (status.is_running) {
        fill.style.width = '60%';
        document.getElementById('scanProgressText').textContent =
            `已扫描 ${status.files_scanned.toLocaleString()} 个文件`;
    }
    if (status.is_complete) {
        fill.style.width = '100%';
        document.getElementById('scanProgressText').textContent = '扫描完成!';
    }
}

// ============================================
// Results Page
// ============================================
let currentCategoryChart = null;

async function loadResults() {
    const noData = document.getElementById('resultsNoData');
    const content = document.getElementById('resultsContent');

    try {
        const data = await API.get('/api/scan/results');
        if (data.status !== 'complete') {
            noData.style.display = 'block';
            content.style.display = 'none';
            return;
        }

        noData.style.display = 'none';
        content.style.display = 'block';

        const summary = data.summary;
        document.getElementById('resultTotalFiles').textContent = summary.total_files.toLocaleString();
        document.getElementById('resultJunkFiles').textContent = summary.junk_files.toLocaleString();
        document.getElementById('resultTotalSize').textContent = formatSize(summary.total_size);
        document.getElementById('resultJunkSize').textContent = formatSize(summary.junk_size);

        // Category chart
        renderCategoryChart(summary.categories);

        // Category list
        renderCategoryList(summary.categories);

        // Junk files table
        renderJunkTable(data.junk_by_category);

    } catch (err) {
        noData.style.display = 'block';
        content.style.display = 'none';
        console.error('Failed to load results:', err);
    }
}

function renderCategoryChart(categories) {
    const ctx = document.getElementById('categoryChart').getContext('2d');

    if (currentCategoryChart) {
        currentCategoryChart.destroy();
    }

    const categoryNames = {
        temp: '临时文件', cache: '缓存', log: '日志',
        system: '系统', browser: '浏览器', recycle_bin: '回收站',
        downloads: '下载', document: '文档', image: '图片',
        video: '视频', audio: '音频', archive: '压缩包',
        executable: '可执行文件', other: '其他',
    };

    const labels = [];
    const data = [];
    const colors = [];

    const colorMap = {
        temp: '#ef4444', cache: '#f97316', log: '#eab308',
        system: '#84cc16', browser: '#22c55e', recycle_bin: '#06b6d4',
        document: '#3b82f6', image: '#8b5cf6', video: '#a855f7',
        audio: '#d946ef', archive: '#ec4899', executable: '#f43f5e',
        other: '#64748b',
    };

    // Sort by size descending
    const sorted = Object.entries(categories).sort((a, b) => b[1].size - a[1].size);

    for (const [cat, info] of sorted) {
        if (info.size > 0) {
            labels.push(categoryNames[cat] || cat);
            data.push(info.size);
            colors.push(colorMap[cat] || '#64748b');
        }
    }

    currentCategoryChart = new Chart(ctx, {
        type: 'doughnut',
        data: {
            labels,
            datasets: [{
                data,
                backgroundColor: colors,
                borderWidth: 2,
                borderColor: '#ffffff',
            }],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: {
                    position: 'right',
                    labels: { font: { size: 12 } },
                },
                tooltip: {
                    callbacks: {
                        label: (ctx) => {
                            const total = ctx.dataset.data.reduce((a, b) => a + b, 0);
                            const pct = ((ctx.parsed / total) * 100).toFixed(1);
                            return `${ctx.label}: ${formatSize(ctx.parsed)} (${pct}%)`;
                        },
                    },
                },
            },
        },
    });
}

function renderCategoryList(categories) {
    const container = document.getElementById('categoryList');
    const categoryNames = {
        temp: '临时文件', cache: '缓存', log: '日志',
        system: '系统', browser: '浏览器缓存', recycle_bin: '回收站',
        downloads: '下载', document: '文档', image: '图片',
        video: '视频', audio: '音频', archive: '压缩包',
        executable: '可执行文件', other: '其他',
    };

    const sorted = Object.entries(categories).sort((a, b) => b[1].size - a[1].size);

    container.innerHTML = sorted.map(([cat, info]) => {
        if (info.size === 0) return '';
        return `
            <div class="category-item">
                <span class="category-name">${categoryNames[cat] || cat}</span>
                <span class="category-stats">${formatSize(info.size)} (${info.count} 文件)</span>
            </div>
        `;
    }).join('');
}

function renderJunkTable(junkByCategory) {
    const tbody = document.getElementById('junkTableBody');
    const allFiles = [];

    for (const [cat, files] of Object.entries(junkByCategory)) {
        for (const f of files) {
            allFiles.push({ ...f, category: cat });
        }
    }

    // Sort by size descending
    allFiles.sort((a, b) => b.size - a.size);

    const categoryNames = {
        temp: '临时文件', cache: '缓存', log: '日志',
        system: '系统', browser: '浏览器缓存', recycle_bin: '回收站',
        large_file: '大文件',
    };

    if (allFiles.length === 0) {
        tbody.innerHTML = '<tr><td colspan="4" style="text-align:center;color:#94a3b8;">没有发现可清理文件</td></tr>';
        return;
    }

    // Show top 100
    const showFiles = allFiles.slice(0, 100);
    tbody.innerHTML = showFiles.map(f => `
        <tr>
            <td class="file-path" title="${escapeHtml(f.path)}">${escapeHtml(f.path)}</td>
            <td><span class="badge">${escapeHtml(categoryNames[f.category] || f.category)}</span></td>
            <td>${formatSize(f.size)}</td>
            <td>
                <button class="btn btn-xs btn-danger delete-btn" data-path="${escapeHtml(f.path)}">删除</button>
            </td>
        </tr>
    `).join('');
}

// Use event delegation for all delete buttons
document.addEventListener('click', function(e) {
    const btn = e.target.closest('.delete-btn');
    if (!btn) return;
    e.stopPropagation();
    // Prevent double-fire if the click bubbles through nested listeners
    if (btn._deleting) return;
    btn._deleting = true;
    const filePath = btn.getAttribute('data-path');
    if (filePath) {
        deleteFile(filePath).finally(() => { btn._deleting = false; });
    } else {
        btn._deleting = false;
    }
});

// ============================================
// Safety Confirm Dialog
// ============================================

let _safetyDialogOpen = false;  // prevent concurrent dialogs

/**
 * Show a safety dialog with a file preview and return a Promise<boolean>.
 * Resolves true if user confirms, false if they cancel.
 */
function showSafetyConfirm({ title, files, totalSize, useRecycleBin }) {
    if (_safetyDialogOpen) return Promise.resolve(false);  // guard: reject concurrent calls
    _safetyDialogOpen = true;

    return new Promise(resolve => {
        const overlay    = document.getElementById('safetyConfirmOverlay');
        const titleEl    = document.getElementById('safetyTitle');
        const summaryEl  = document.getElementById('safetySummary');
        const listEl     = document.getElementById('safetyFileList');
        const confirmBtn = document.getElementById('safetyConfirmBtn');
        const cancelBtn  = document.getElementById('safetyCancelBtn');

        titleEl.textContent = title;

        const recycleTip = useRecycleBin ? '文件将移入回收站，可恢复' : '⚠️ 文件将被永久删除，无法恢复！';
        summaryEl.innerHTML = `
            <strong>${files.length}</strong> 个文件，合计 <strong>${formatSize(totalSize)}</strong><br>
            <span style="font-size:13px;font-weight:400">${recycleTip}</span>
        `;

        // Render file list (max 50 previewed)
        const MAX_SHOW = 50;
        listEl.innerHTML = '';
        const shown = files.slice(0, MAX_SHOW);
        for (const f of shown) {
            const item = document.createElement('div');
            item.className = 'safety-file-item';
            const name = document.createElement('span');
            name.textContent = f.path || f;   // textContent — no XSS
            const size = document.createElement('span');
            size.className = 'file-size';
            size.textContent = f.size != null ? formatSize(f.size) : '';
            item.appendChild(name);
            item.appendChild(size);
            listEl.appendChild(item);
        }
        if (files.length > MAX_SHOW) {
            const more = document.createElement('div');
            more.className = 'safety-more';
            more.textContent = `…还有 ${files.length - MAX_SHOW} 个文件未显示`;
            listEl.appendChild(more);
        }

        overlay.style.display = 'flex';

        const cleanup = (result) => {
            overlay.style.display = 'none';
            confirmBtn.onclick = null;
            cancelBtn.onclick  = null;
            _safetyDialogOpen  = false;
            resolve(result);
        };

        confirmBtn.onclick = () => cleanup(true);
        cancelBtn.onclick  = () => cleanup(false);
    });
}

async function deleteFile(filePath) {
    // Safety preview before deleting
    const confirmed = await showSafetyConfirm({
        title: '确认删除文件',
        files: [{ path: filePath, size: null }],
        totalSize: 0,
        useRecycleBin: true,
    });
    if (!confirmed) return;

    try {
        const { task_id, total_files } = await API.post('/api/clean/files', {
            files: [filePath],
            use_recycle_bin: true,
        });
        await pollDeleteProgress(task_id, total_files);
        loadResults();
    } catch (err) {
        showToast('删除失败: ' + err.message, 'error');
    }
}

async function cleanAllJunk() {
    try {
        const data = await API.get('/api/scan/results');
        if (data.status !== 'complete') {
            showToast('没有可清理的数据', 'warning');
            return;
        }

        // Collect all junk files with size info
        const allFiles = [];
        let totalSize = 0;
        for (const files of Object.values(data.junk_by_category)) {
            for (const f of files) {
                allFiles.push({ path: f.path, size: f.size });
                totalSize += f.size || 0;
            }
        }

        if (allFiles.length === 0) {
            showToast('没有可清理的文件', 'info');
            return;
        }

        // Safety preview
        const confirmed = await showSafetyConfirm({
            title: '确认清理所有垃圾文件',
            files: allFiles,
            totalSize,
            useRecycleBin: true,
        });
        if (!confirmed) return;

        const { task_id, total_files } = await API.post('/api/clean/files', {
            files: allFiles.map(f => f.path),
            file_sizes: Object.fromEntries(allFiles.map(f => [f.path, f.size || 0])),
            use_recycle_bin: true,
        });
        await pollDeleteProgress(task_id, total_files);
        loadResults();
    } catch (err) {
        showToast('清理失败: ' + err.message, 'error');
    }
}

async function pollDeleteProgress(task_id, total_files) {
    const overlay   = document.getElementById('deleteProgressOverlay');
    const bar       = document.getElementById('deleteProgressBar');
    const stats     = document.getElementById('deleteProgressStats');
    const sizeEl    = document.getElementById('deleteProgressSize');
    const title     = document.getElementById('deleteProgressTitle');
    const currentEl = document.getElementById('deleteProgressCurrent');
    const cancelBtn = document.getElementById('deleteProgressCancel');

    let cancelled = false;
    const cleanup = () => {
        overlay.style.display = 'none';
        if (cancelBtn) cancelBtn.onclick = null;
        cancelled = true;
    };
    if (cancelBtn) cancelBtn.onclick = cleanup;

    overlay.style.display = 'flex';
    title.textContent = '正在删除文件...';
    bar.style.width = '0%';
    stats.textContent = `0 / ${total_files} 个文件`;
    sizeEl.textContent = '已释放: 0 B';
    if (currentEl) currentEl.textContent = '';

    const MAX_WAIT_MS = 5 * 60 * 1000;  // 5 minutes
    const startTime = Date.now();
    let consecutiveErrors = 0;

    while (!cancelled) {
        await new Promise(r => setTimeout(r, 150));

        if (Date.now() - startTime > MAX_WAIT_MS) {
            cleanup();
            showToast('删除操作超时（5分钟），请检查后台状态', 'warning');
            break;
        }

        let progress;
        try {
            progress = await API.get(`/api/clean/progress/${task_id}`);
            consecutiveErrors = 0;
        } catch (e) {
            consecutiveErrors++;
            if (consecutiveErrors >= 10) {
                cleanup();
                showToast('无法获取删除进度，连接可能已断开', 'error');
                break;
            }
            continue;
        }

        const cleaned = progress.files_cleaned || 0;
        const pct = total_files > 0 ? Math.round((cleaned / total_files) * 100) : 0;
        bar.style.width = pct + '%';
        stats.textContent = `${cleaned} / ${total_files} 个文件`;
        sizeEl.textContent = `已释放: ${formatSize(progress.size_cleaned || 0)}`;
        if (currentEl && progress.current_file) {
            const parts = progress.current_file.replace(/\\/g, '/').split('/');
            currentEl.textContent = parts[parts.length - 1] || '';
        }

        if (progress.status === 'complete') {
            bar.style.width = '100%';
            stats.textContent = `${progress.files_cleaned} / ${total_files} 个文件`;
            await new Promise(r => setTimeout(r, 400));
            cleanup();

            const skipped  = progress.files_skipped || 0;
            const errCount = (progress.errors || []).length;
            let tone, msg;

            if (progress.success || (progress.files_cleaned > 0 && errCount === 0)) {
                tone = 'success';
                msg  = `清理完成！删除 ${progress.files_cleaned} 个文件，释放 ${formatSize(progress.size_cleaned)}`;
                if (skipped > 0) msg += `（${skipped} 个系统文件已跳过）`;
            } else if (progress.partial_success || (progress.files_cleaned > 0 && errCount > 0)) {
                tone = 'warning';
                msg  = `部分完成：删除 ${progress.files_cleaned}/${total_files} 个，释放 ${formatSize(progress.size_cleaned)}`;
                if (skipped > 0)  msg += `，跳过 ${skipped} 个（权限不足）`;
                if (errCount > 0) msg += `，${errCount} 个错误`;
            } else if (skipped > 0 && progress.files_cleaned === 0) {
                tone = 'warning';
                msg  = `所有文件均无权限删除（${skipped} 个被跳过），请以管理员身份运行`;
            } else {
                tone = 'error';
                const firstErr = (progress.errors || [])[0] || '';
                msg  = firstErr ? `清理失败：${firstErr}` : '清理失败：文件可能已被其他程序占用';
            }
            showToast(msg, tone);
            break;
        }
    }
}

// ============================================
// Large Files Page
// ============================================
async function loadLargeFiles() {
    const noData = document.getElementById('largeNoData');
    const content = document.getElementById('largeContent');

    try {
        const minSize = parseInt(document.getElementById('largeMinSize').value);
        const data = await API.post('/api/analyze/large-files', {
            min_size_mb: minSize,
            top_n: 50,
        });

        noData.style.display = 'none';
        content.style.display = 'block';

        const tbody = document.getElementById('largeTableBody');
        if (data.large_files.length === 0) {
            tbody.innerHTML = '<tr><td colspan="5" style="text-align:center;color:#94a3b8;">没有找到大文件</td></tr>';
            return;
        }

        tbody.innerHTML = data.large_files.map((f, i) => `
            <tr>
                <td>${i + 1}</td>
                <td class="file-path" title="${escapeHtml(f.path)}">${escapeHtml(f.path)}</td>
                <td><strong>${formatSize(f.size)}</strong></td>
                <td>${escapeHtml(f.category)}</td>
                <td>
                    <button class="btn btn-xs btn-danger delete-btn"
                            data-path="${escapeHtml(f.path)}">删除</button>
                </td>
            </tr>
        `).join('');

    } catch (err) {
        noData.style.display = 'block';
        content.style.display = 'none';
        if (err.message.includes('No scan data')) {
            showToast('请先运行磁盘扫描', 'warning');
        }
    }
}

// ============================================
// Duplicates Page
// ============================================
async function startDuplicateScan() {
    const btn = document.querySelector('#page-duplicates .btn-primary');
    btn.disabled = true;
    btn.textContent = '⏳ 分析中...';

    document.getElementById('dupProgress').style.display = 'block';
    document.getElementById('dupResults').innerHTML = '';

    try {
        const result = await API.post('/api/analyze/duplicates', {
            min_size_kb: 1024,
        });

        state.dupTaskId = result.task_id;
        // Start polling
        if (state.dupPolling) clearInterval(state.dupPolling);
        state.dupPolling = setInterval(checkDupStatus, 2000);

    } catch (err) {
        showToast('启动分析失败: ' + err.message, 'error');
        btn.disabled = false;
        btn.textContent = '🔍 开始查找重复文件';
        document.getElementById('dupProgress').style.display = 'none';
    }
}

async function checkDupStatus() {
    if (!state.dupTaskId) return;

    try {
        const status = await API.get(`/api/analyze/duplicates/status/${state.dupTaskId}`);

        if (status.status === 'complete') {
            clearInterval(state.dupPolling);
            state.dupPolling = null;
            document.getElementById('dupProgress').style.display = 'none';

            const btn = document.querySelector('#page-duplicates .btn-primary');
            btn.disabled = false;
            btn.textContent = '🔍 开始查找重复文件';

            renderDuplicates(status.data);
        } else if (status.status === 'error') {
            clearInterval(state.dupPolling);
            state.dupPolling = null;
            document.getElementById('dupProgress').style.display = 'none';
            showToast('分析出错: ' + status.error, 'error');

            const btn = document.querySelector('#page-duplicates .btn-primary');
            btn.disabled = false;
            btn.textContent = '🔍 开始查找重复文件';
        }
    } catch (err) {
        console.error('Duplicate status check failed:', err);
    }
}

function renderDuplicates(groups) {
    const container = document.getElementById('dupResults');

    if (!groups || groups.length === 0) {
        container.innerHTML = '<div class="no-data"><div class="no-data-icon">✅</div><p>没有发现重复文件</p></div>';
        return;
    }

    let totalWasted = 0;
    groups.forEach(g => {
        totalWasted += g.size * (g.files.length - 1);
    });

    let html = `
        <div style="padding:12px;background:#eff6ff;border-radius:8px;margin-bottom:16px;">
            <strong>发现 ${groups.length} 组重复文件</strong>
            <span style="float:right;">可释放: ${formatSize(totalWasted)}</span>
        </div>
    `;

    // Show first 50 groups
    const showGroups = groups.slice(0, 50);
    html += showGroups.map((g, i) => `
        <div class="dup-group">
            <div class="dup-header" onclick="this.nextElementSibling.style.display = this.nextElementSibling.style.display === 'none' ? 'block' : 'none'">
                <span>📋 组 ${i + 1} · ${g.files.length} 个文件 · 每个 ${formatSize(g.size)}</span>
                <span>可释放: ${formatSize(g.size * (g.files.length - 1))}</span>
            </div>
            <div class="dup-body" style="display:none;">
                ${g.files.map(fp => `
                    <div class="dup-file-item">
                        <span title="${escapeHtml(fp)}">${escapeHtml(fp)}</span>
                        <button class="btn btn-xs btn-danger delete-btn"
                                data-path="${escapeHtml(fp)}">删除</button>
                    </div>
                `).join('')}
            </div>
        </div>
    `).join('');

    if (groups.length > 50) {
        html += `<p style="text-align:center;color:#94a3b8;">还有 ${groups.length - 50} 组未显示</p>`;
    }

    container.innerHTML = html;
}

// ============================================
// Visualization Page
// ============================================
async function initVisualization() {
    try {
        const data = await API.get('/api/disks');
        const select = document.getElementById('vizPath');
        select.innerHTML = data.disks.map(d => {
            const path = d.drive.replace(/\\+$/, '');
            return `<option value="${path}">${d.drive} ${d.label || ''} (${formatSize(d.free)} 可用)</option>`;
        }).join('');
    } catch (err) {
        console.error('Failed to load disks for viz:', err);
    }
}

let vizTreeData = null;

async function loadVisualization() {
    const path = document.getElementById('vizPath').value;
    const depth = parseInt(document.getElementById('vizDepth').value);

    document.getElementById('vizLoader').style.display = 'block';
    document.getElementById('vizContainer').innerHTML = '';

    try {
        const data = await API.post('/api/analyze/tree', {
            path: path,
            max_depth: depth,
        });

        vizTreeData = data;
        document.getElementById('vizLoader').style.display = 'none';
        renderVizTree(data);

        // Treemap chart
        renderVizTreemap(data);

        // Pie chart
        renderVizPieChart(data);

    } catch (err) {
        document.getElementById('vizLoader').style.display = 'none';
        document.getElementById('vizContainer').innerHTML =
            `<div class="no-data"><div class="no-data-icon">❌</div><p>加载失败: ${err.message}</p></div>`;
        showToast('可视化加载失败: ' + err.message, 'error');
    }
}

function renderVizTree(data) {
    const container = document.getElementById('vizContainer');
    container.innerHTML = `<div class="viz-tree">${buildTreeHTML(data, 0)}</div>`;
}

function buildTreeHTML(node, depth) {
    if (!node || !node.children || node.children.length === 0) {
        return `<div class="viz-tree-node" style="padding-left:${depth * 20}px">
            <span>📄 ${node.name} (${formatSize(node.size)})</span>
        </div>`;
    }

    const totalSize = node.children.reduce((sum, c) => sum + c.size, 0);
    const pct = totalSize > 0 ? ((node.size / totalSize) * 100).toFixed(1) : 0;

    let html = `<div class="viz-tree-node" style="padding-left:${depth * 20}px">
        <div class="viz-tree-folder" onclick="toggleVizChildren(this)">
            📁 <strong>${node.name}</strong>
            <span style="color:#94a3b8;font-size:12px;">${formatSize(node.size)}</span>
        </div>
        <div class="viz-tree-children" style="${depth >= 1 ? 'display:none;' : ''}">`;

    // Sort by size desc
    const sorted = [...node.children].sort((a, b) => b.size - a.size);

    // Show top 30 children
    const showChildren = sorted.slice(0, 30);

    for (const child of showChildren) {
        const childPct = totalSize > 0 ? ((child.size / totalSize) * 100).toFixed(1) : 0;
        const barWidth = Math.max(2, childPct * 2);

        if (child.is_dir) {
            html += buildTreeHTML(child, depth + 1);
        } else {
            const ext = child.ext || '';
            html += `<div class="viz-tree-node" style="padding-left:${(depth + 1) * 20}px">
                <span class="viz-tree-bar" style="width:${barWidth}px;background:${getExtColor(ext)}"></span>
                📄 ${child.name}
                <span style="color:#94a3b8;font-size:12px;">${formatSize(child.size)}</span>
            </div>`;
        }
    }

    if (sorted.length > 30) {
        html += `<div style="padding-left:20px;color:#94a3b8;font-size:12px;">
            ...还有 ${sorted.length - 30} 项</div>`;
    }

    html += '</div></div>';
    return html;
}

function toggleVizChildren(el) {
    const children = el.nextElementSibling;
    if (children) {
        children.style.display = children.style.display === 'none' ? 'block' : 'none';
        el.innerHTML = (children.style.display === 'none' ? '📂 ' : '📁 ') + el.innerHTML.substring(2);
    }
}

function getExtColor(ext) {
    const colors = {
        '.jpg': '#ef4444', '.jpeg': '#ef4444', '.png': '#f97316',
        '.gif': '#eab308', '.bmp': '#84cc16', '.webp': '#22c55e',
        '.mp4': '#06b6d4', '.avi': '#0891b2', '.mkv': '#3b82f6',
        '.mp3': '#8b5cf6', '.wav': '#a855f7', '.flac': '#d946ef',
        '.zip': '#ec4899', '.rar': '#f43f5e', '.7z': '#64748b',
        '.pdf': '#dc2626', '.doc': '#2563eb', '.docx': '#2563eb',
        '.xls': '#16a34a', '.xlsx': '#16a34a', '.ppt': '#f97316',
        '.exe': '#7c3aed', '.msi': '#7c3aed', '.dll': '#6366f1',
        '.py': '#22c55e', '.js': '#eab308', '.ts': '#3b82f6',
        '.html': '#ef4444', '.css': '#3b82f6', '.json': '#64748b',
        '.txt': '#94a3b8', '.md': '#475569',
    };
    return colors[ext] || '#94a3b8';
}

function renderVizTreemap(data) {
    const ctx = document.getElementById('vizChart').getContext('2d');

    if (state.vizChart) state.vizChart.destroy();

    // Build data for treemap-like bar chart
    const sorted = [...data.children].sort((a, b) => b.size - a.size);
    const top20 = sorted.slice(0, 20);

    state.vizChart = new Chart(ctx, {
        type: 'bar',
        data: {
            labels: top20.map(c => c.name),
            datasets: [{
                label: '占用空间',
                data: top20.map(c => Math.round(c.size / (1024 * 1024))), // MB
                backgroundColor: top20.map((c, i) => {
                    const hue = (i * 25) % 360;
                    return `hsl(${hue}, 65%, 55%)`;
                }),
                borderWidth: 1,
            }],
        },
        options: {
            indexAxis: 'y',
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { display: false },
                title: {
                    display: true,
                    text: '最大文件/文件夹分布 (MB)',
                    font: { size: 14 },
                },
                tooltip: {
                    callbacks: {
                        label: (ctx) => `${formatSize(ctx.raw * 1024 * 1024)}`,
                    },
                },
            },
            scales: {
                x: {
                    title: { display: true, text: '大小 (MB)' },
                },
                y: {
                    ticks: {
                        font: { size: 10 },
                    },
                },
            },
        },
    });
}

function renderVizPieChart(data) {
    const ctx = document.getElementById('vizPieChart').getContext('2d');

    if (state.vizPieChart) state.vizPieChart.destroy();

    // Group by file type
    const typeSizes = {};

    function countType(node) {
        if (!node.children) {
            const ext = (node.ext || 'other').toLowerCase() || 'other';
            typeSizes[ext] = (typeSizes[ext] || 0) + node.size;
            return;
        }
        for (const child of node.children) {
            countType(child);
        }
    }
    countType(data);

    const extNames = {
        '.jpg': '图片', '.jpeg': '图片', '.png': '图片', '.gif': '图片',
        '.mp4': '视频', '.avi': '视频', '.mkv': '视频',
        '.mp3': '音频', '.wav': '音频', '.flac': '音频',
        '.zip': '压缩包', '.rar': '压缩包', '.7z': '压缩包',
        '.pdf': '文档', '.doc': '文档', '.docx': '文档',
        '.exe': '程序', '.msi': '程序',
        '.py': '代码', '.js': '代码', '.ts': '代码',
        'other': '其他',
    };

    const typeGroups = {};
    for (const [ext, size] of Object.entries(typeSizes)) {
        const group = extNames[ext] || ext.replace('.', '').toUpperCase() || '其他';
        typeGroups[group] = (typeGroups[group] || 0) + size;
    }

    const sorted = Object.entries(typeGroups).sort((a, b) => b[1] - a[1]);
    const labels = sorted.map(s => s[0]);
    const dataVals = sorted.map(s => s[1]);

    state.vizPieChart = new Chart(ctx, {
        type: 'pie',
        data: {
            labels,
            datasets: [{
                data: dataVals,
                backgroundColor: [
                    '#ef4444', '#f97316', '#eab308', '#22c55e',
                    '#06b6d4', '#3b82f6', '#8b5cf6', '#d946ef',
                    '#ec4899', '#64748b',
                ],
            }],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: {
                    position: 'right',
                    labels: { font: { size: 12 } },
                },
                title: {
                    display: true,
                    text: '文件类型分布',
                    font: { size: 14 },
                },
                tooltip: {
                    callbacks: {
                        label: (ctx) => {
                            const total = ctx.dataset.data.reduce((a, b) => a + b, 0);
                            const pct = ((ctx.parsed / total) * 100).toFixed(1);
                            return `${ctx.label}: ${formatSize(ctx.parsed)} (${pct}%)`;
                        },
                    },
                },
            },
        },
    });
}

// ============================================
// Initialization
// ============================================
document.addEventListener('DOMContentLoaded', () => {
    loadDashboard();
    initVisualization();
});
