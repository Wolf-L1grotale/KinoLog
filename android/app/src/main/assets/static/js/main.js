async function triggerBackup() {
    const statusEl = document.getElementById('backup-status');
    statusEl.className = '';
    statusEl.style.display = 'block';
    statusEl.textContent = 'Выполняется бэкап...';

    try {
        const response = await fetch('/api/backup', { method: 'POST' });
        const data = await response.json();

        if (data.status === 'success') {
            statusEl.className = 'success';
            statusEl.textContent = `Бэкап выполнен успешно! Файл: ${data.filename} (${formatSize(data.size)})`;
        } else if (data.status === 'skipped') {
            statusEl.className = 'error';
            statusEl.textContent = 'Бэкап пропущен: Dropbox не подключён';
        } else {
            statusEl.className = 'error';
            statusEl.textContent = `Ошибка: ${data.message}`;
        }
    } catch (error) {
        statusEl.className = 'error';
        statusEl.textContent = 'Ошибка сети при выполнении бэкапа';
    }
}

function formatSize(bytes) {
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
    return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
}

async function forceSync() {
    const statusEl = document.getElementById('sync-status');
    statusEl.className = '';
    statusEl.style.display = 'block';
    statusEl.textContent = 'Синхронизация...';

    try {
        const response = await fetch('/api/sync', { method: 'POST' });
        const data = await response.json();

        if (data.action === 'none') {
            statusEl.className = 'error';
            statusEl.textContent = data.message || 'Dropbox не подключён';
        } else {
            statusEl.className = 'success';
            statusEl.textContent = data.message || 'Синхронизация завершена';
            loadSyncStatus();
            setTimeout(() => { location.reload(); }, 2000);
        }
    } catch (error) {
        statusEl.className = 'error';
        statusEl.textContent = 'Ошибка синхронизации';
    }
}

async function overwriteCloud() {
    if (!confirm('Заменить облачную копию локальной? Изменения с других устройств будут потеряны.')) return;

    const statusEl = document.getElementById('sync-status');
    statusEl.className = '';
    statusEl.style.display = 'block';
    statusEl.textContent = 'Перезапись облачной копии...';

    try {
        const response = await fetch('/api/sync/overwrite', { method: 'POST' });
        const data = await response.json();

        if (data.action === 'none' || data.action === 'error' || data.action === 'conflict') {
            statusEl.className = 'error';
            statusEl.textContent = data.message || 'Не удалось перезаписать облако';
        } else {
            statusEl.className = 'success';
            statusEl.textContent = data.message || 'Облако перезаписано';
            loadSyncStatus();
            setTimeout(() => { location.reload(); }, 2000);
        }
    } catch (error) {
        statusEl.className = 'error';
        statusEl.textContent = 'Ошибка сети при перезаписи облака';
    }
}


let syncProvidersState = null;
let selectedProvider = 'dropbox';

function currentProviderState() {
    if (!syncProvidersState || !syncProvidersState.providers) return null;
    return syncProvidersState.providers[selectedProvider] || null;
}

async function loadSyncProviders() {
    try {
        const resp = await fetch('/api/sync/providers');
        syncProvidersState = await resp.json();
        selectedProvider = syncProvidersState.active || 'dropbox';
        renderSyncProviders();
    } catch (e) {
        console.error('loadSyncProviders failed', e);
        // fallback to old Dropbox-only UI
        loadDropboxStatus();
    }
}

function renderSyncProviders() {
    if (!syncProvidersState) return;
    const providers = syncProvidersState.providers || {};
    const p = providers[selectedProvider] || {};
    document.querySelectorAll('input[name="sync_provider"]').forEach(r => { r.checked = r.value === selectedProvider; });

    const title = document.getElementById('sync-provider-title');
    const detail = document.getElementById('sync-provider-detail');
    const badge = document.getElementById('sync-provider-status-badge');
    if (title) title.textContent = p.title || selectedProvider;
    if (detail) detail.textContent = p.account_name || (p.connected ? 'Подключено' : 'Не настроено');
    if (badge) {
        badge.textContent = p.connected ? 'Настроено' : 'Не настроено';
        badge.className = 'sync-status-badge ' + (p.connected ? 'ok' : 'muted');
    }

    ['dropbox','webdav','folder'].forEach(name => {
        const el = document.getElementById('sync-provider-config-' + name);
        if (el) el.style.display = (name === selectedProvider) ? 'block' : 'none';
    });

    const cfg = syncProvidersState.config || {};
    const url = document.getElementById('webdav-url'); if (url) url.value = cfg.webdav_url || '';
    const user = document.getElementById('webdav-username'); if (user) user.value = cfg.webdav_username || '';
    const pass = document.getElementById('webdav-password'); if (pass && !pass.value) pass.placeholder = cfg.webdav_password_set ? 'Пароль сохранён (оставьте пустым)' : 'Пароль / пароль приложения';
    const folder = document.getElementById('folder-path'); if (folder) folder.value = cfg.folder_path || '';

    // keep Dropbox connect/disconnect actions in sync
    loadDropboxStatus();

    const disconnectBtn = document.getElementById('disconnect-provider-btn');
    if (disconnectBtn) disconnectBtn.style.display = (selectedProvider === 'dropbox') ? 'none' : 'inline-block';
}

async function selectSyncProvider(provider) {
    selectedProvider = provider;
    try {
        const resp = await fetch('/api/sync/provider', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({provider}) });
        syncProvidersState = await resp.json();
        selectedProvider = syncProvidersState.active || provider;
    } catch (e) {
        console.error(e);
    }
    renderSyncProviders();
    loadSyncStatus();
}

async function saveWebDavConfig() {
    const payload = {
        url: (document.getElementById('webdav-url')?.value || '').trim(),
        username: (document.getElementById('webdav-username')?.value || '').trim(),
        password: document.getElementById('webdav-password')?.value || '',
    };
    const resp = await fetch('/api/sync/config/webdav', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload) });
    const data = await resp.json();
    const statusEl = document.getElementById('sync-status');
    if (statusEl) { statusEl.style.display='block'; statusEl.className = data.status === 'success' ? 'success' : 'error'; statusEl.textContent = data.status === 'success' ? 'Настройки WebDAV сохранены' : (data.message || 'Ошибка'); }
    if (data.status === 'success') { const pw = document.getElementById('webdav-password'); if (pw) pw.value=''; await loadSyncProviders(); }
}

async function saveFolderConfig() {
    const payload = { path: (document.getElementById('folder-path')?.value || '').trim() };
    const resp = await fetch('/api/sync/config/folder', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload) });
    const data = await resp.json();
    const statusEl = document.getElementById('sync-status');
    if (statusEl) { statusEl.style.display='block'; statusEl.className = data.status === 'success' ? 'success' : 'error'; statusEl.textContent = data.status === 'success' ? 'Папка сохранена' : (data.message || 'Ошибка'); }
    if (data.status === 'success') { await loadSyncProviders(); }
}

async function deleteCloudCopy() {
    const p = currentProviderState();
    const name = p ? p.title : selectedProvider;
    if (!confirm(`Удалить облачную копию и сбросить состояние для "${name}"? Локальные данные останутся.`)) return;
    const resp = await fetch('/api/sync/delete-cloud', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({provider: selectedProvider}) });
    const data = await resp.json();
    const statusEl = document.getElementById('sync-status');
    if (statusEl) { statusEl.style.display='block'; statusEl.className = data.status === 'success' ? 'success' : 'error'; statusEl.textContent = data.message || data.status; }
    loadSyncProviders(); loadSyncStatus();
}

async function disconnectProvider() {
    const p = currentProviderState();
    const name = p ? p.title : selectedProvider;
    if (!confirm(`Отключить "${name}"?`)) return;
    const resp = await fetch('/api/sync/disconnect', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({provider: selectedProvider}) });
    const data = await resp.json();
    const statusEl = document.getElementById('sync-status');
    if (statusEl) { statusEl.style.display='block'; statusEl.className = 'success'; statusEl.textContent = data.message || 'Отключено'; }
    loadSyncProviders(); loadSyncStatus();
}

async function loadDropboxStatus() {
    const statusText = document.getElementById('dropbox-status-text');
    const actionsEl = document.getElementById('dropbox-actions');
    const backupBtn = document.getElementById('backup-btn');
    if (!statusText) return;

    try {
        const resp = await fetch('/api/dropbox/status');
        const data = await resp.json();

        if (data.connected) {
            statusText.textContent = `Подключено: ${data.account_name || 'аккаунт Dropbox'}`;
            statusText.className = 'dropbox-connected';
            actionsEl.innerHTML = `<button onclick="disconnectDropbox()" class="btn btn-small btn-danger">Отключить</button>`;
            if (backupBtn && selectedProvider === 'dropbox') {
                backupBtn.textContent = 'Сделать бэкап сейчас';
                backupBtn.disabled = false;
                backupBtn.onclick = triggerBackup;
                backupBtn.className = 'btn btn-secondary';
            }
        } else if (data.configured) {
            statusText.textContent = 'Dropbox не подключён';
            statusText.className = 'dropbox-disconnected';
            actionsEl.innerHTML = `<button onclick="connectDropbox()" class="btn btn-small btn-primary">Подключить Dropbox</button>`;
            if (backupBtn && selectedProvider === 'dropbox') {
                backupBtn.textContent = 'Подключить Dropbox';
                backupBtn.disabled = false;
                backupBtn.onclick = connectDropbox;
                backupBtn.className = 'btn btn-primary';
            }
        } else {
            statusText.textContent = 'Dropbox не настроен (задайте DROPBOX_APP_KEY/SECRET в config/.env)';
            statusText.className = 'dropbox-not-configured';
            actionsEl.innerHTML = '';
            if (backupBtn && selectedProvider === 'dropbox') {
                backupBtn.textContent = 'Dropbox не настроен';
                backupBtn.disabled = true;
                backupBtn.className = 'btn btn-secondary';
            }
        }
    } catch (e) {
        statusText.textContent = 'Ошибка проверки статуса';
        statusText.className = 'dropbox-error';
    }
}

async function connectDropbox() {
    try {
        const resp = await fetch('/api/dropbox/auth-url');
        const data = await resp.json();
        if (data.auth_url) {
            window.location.href = data.auth_url;
        } else {
            alert('Ошибка: ' + (data.error || 'не удалось получить URL авторизации'));
        }
    } catch (e) {
        alert('Ошибка подключения к серверу');
    }
}

async function disconnectDropbox() {
    if (!confirm('Отключить Dropbox? Автоматические бэкапы перестанут работать.')) return;
    try {
        const resp = await fetch('/api/dropbox/disconnect', { method: 'POST' });
        const data = await resp.json();
        if (data.status === 'disconnected') {
            loadDropboxStatus();
            loadSyncProviders();
        }
    } catch (e) {
        alert('Ошибка отключения');
    }
}

async function triggerBackup() {
    const btn = document.getElementById('backup-btn');
    const statusEl = document.getElementById('backup-status');
    if (!btn) return;
    const prev = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Загрузка...';
    statusEl.className = '';
    statusEl.style.display = 'block';
    statusEl.textContent = 'Создание и загрузка бэкапа...';

    try {
        const resp = await fetch('/api/backup/trigger', { method: 'POST' });
        const data = await resp.json();

        if (data.status === 'success') {
            statusEl.className = 'success';
            statusEl.textContent = 'Бэкап успешно загружен в облако';
            loadBackupList();
            loadSyncStatus();
            loadSyncProviders();
        } else {
            statusEl.className = 'error';
            statusEl.textContent = 'Ошибка: ' + data.message;
        }
    } catch (e) {
        statusEl.className = 'error';
        statusEl.textContent = 'Ошибка при выполнении бэкапа';
    }

    btn.disabled = false;
    btn.textContent = prev;
}

async function forceSync() {
    const btn = document.getElementById('sync-btn');
    const statusEl = document.getElementById('sync-status');
    btn.disabled = true;
    btn.textContent = 'Синхронизация...';
    statusEl.style.display = 'none';
    statusEl.className = '';

    try {
        const resp = await fetch('/api/sync', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({provider: selectedProvider}) });
        const data = await resp.json();

        statusEl.style.display = 'block';
        if (data.action === 'none') {
            statusEl.className = 'warning';
            statusEl.textContent = data.message;
        } else if (data.action === 'up_to_date') {
            statusEl.className = 'success';
            statusEl.textContent = data.message;
        } else if (data.action === 'conflict') {
            statusEl.className = 'warning';
            statusEl.textContent = data.message;
        } else if (data.action === 'error') {
            statusEl.className = 'error';
            statusEl.textContent = data.message;
        } else {
            statusEl.className = 'success';
            statusEl.textContent = data.message;
            setTimeout(() => location.reload(), 1500);
        }
        loadSyncStatus();
        loadSyncProviders();
    } catch (e) {
        statusEl.style.display = 'block';
        statusEl.className = 'error';
        statusEl.textContent = 'Ошибка синхронизации: ' + e.message;
    }

    btn.disabled = false;
    btn.textContent = 'Синхронизировать';
}

async function overwriteCloud() {
    const p = currentProviderState();
    const name = p ? p.title : selectedProvider;
    if (!confirm(`Перезаписать облачную копию (${name}) локальными данными? Это заменит файл в облаке.`)) return;
    const btn = document.getElementById('overwrite-btn');
    const statusEl = document.getElementById('sync-status');
    btn.disabled = true;
    btn.textContent = 'Загрузка...';
    statusEl.style.display = 'none';
    statusEl.className = '';

    try {
        const resp = await fetch('/api/sync/overwrite', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({provider: selectedProvider}) });
        const data = await resp.json();
        statusEl.style.display = 'block';
        if (data.action === 'error' || data.action === 'conflict' || data.action === 'none') {
            statusEl.className = data.action === 'error' ? 'error' : 'warning';
            statusEl.textContent = data.message;
        } else {
            statusEl.className = 'success';
            statusEl.textContent = data.message;
        }
        loadSyncStatus();
        loadSyncProviders();
    } catch (e) {
        statusEl.style.display = 'block';
        statusEl.className = 'error';
        statusEl.textContent = 'Ошибка: ' + e.message;
    }

    btn.disabled = false;
    btn.textContent = 'Перезаписать облако';
}

async function loadBackupList() {
    const listEl = document.getElementById('backup-list');
    if (!listEl) return;

    try {
        const resp = await fetch('/api/backups');
        const data = await resp.json();

        if (data.backups && data.backups.length > 0) {
            listEl.innerHTML = data.backups.map(b => `
                <div class="backup-item">
                    <div class="backup-item-info">
                        <span class="backup-item-name">${b.name}</span>
                        <span class="backup-item-meta">${(b.size / 1024 / 1024).toFixed(2)} MB · ${new Date(b.created * 1000).toLocaleString('ru-RU')}</span>
                    </div>
                    <div class="backup-item-actions">
                        <button onclick="restoreBackup('${b.path.replace(/\\/g, '\\\\')}')" class="btn btn-small btn-primary">Восстановить</button>
                        <button onclick="deleteBackup('${b.path.replace(/\\/g, '\\\\')}')" class="btn btn-small btn-danger">Удалить</button>
                    </div>
                </div>
            `).join('');
        } else {
            listEl.innerHTML = '<p class="backup-empty">Локальных бэкапов нет</p>';
        }
    } catch (e) {
        listEl.innerHTML = '<p class="backup-empty">Ошибка загрузки списка</p>';
    }
}

async function restoreBackup(path) {
    if (!confirm('Восстановить из этого бэкапа? Текущая база будет заменена. Перезапустите приложение после восстановления.')) return;

    const statusEl = document.getElementById('backup-status');
    statusEl.className = '';
    statusEl.style.display = 'block';
    statusEl.textContent = 'Восстановление...';

    try {
        const formData = new FormData();
        formData.append('path', path);
        const resp = await fetch('/api/backups/restore', { method: 'POST', body: formData });
        const data = await resp.json();

        if (data.status === 'success') {
            statusEl.className = 'success';
            statusEl.textContent = 'Бэкап восстановлен. Перезапустите приложение.';
        } else {
            statusEl.className = 'error';
            statusEl.textContent = 'Ошибка: ' + data.message;
        }
    } catch (e) {
        statusEl.className = 'error';
        statusEl.textContent = 'Ошибка восстановления';
    }
}

async function deleteBackup(path) {
    if (!confirm('Удалить этот бэкап?')) return;

    const statusEl = document.getElementById('backup-status');
    statusEl.className = '';
    statusEl.style.display = 'block';
    statusEl.textContent = 'Удаление...';

    try {
        const formData = new FormData();
        formData.append('path', path);
        const resp = await fetch('/api/backups/delete', { method: 'POST', body: formData });
        const data = await resp.json();

        if (data.status === 'success') {
            statusEl.className = 'success';
            statusEl.textContent = 'Бэкап удалён';
            loadBackupList();
        } else {
            statusEl.className = 'error';
            statusEl.textContent = 'Ошибка: ' + data.message;
        }
    } catch (e) {
        statusEl.className = 'error';
        statusEl.textContent = 'Ошибка удаления';
    }
}

async function loadSyncStatus() {
    const statusEl = document.getElementById('sync-status-info');
    if (!statusEl) return;

    try {
        const resp = await fetch('/api/sync/status');
        const data = await resp.json();

        if (data.sync_time) {
            let timeStr;
            if (typeof data.sync_time === 'number') {
                timeStr = new Date(data.sync_time * 1000).toLocaleString('ru-RU');
            } else {
                timeStr = new Date(data.sync_time).toLocaleString('ru-RU');
            }
            statusEl.innerHTML = `
                <div class="sync-detail">
                    <span class="sync-label">Последняя синхронизация:</span>
                    <span class="sync-value">${timeStr}</span>
                </div>
                <div class="sync-detail">
                    <span class="sync-label">Статус:</span>
                    <span class="sync-value">${data.message || data.status || 'нет данных'}</span>
                </div>
                ${data.provider ? `
                <div class="sync-detail">
                    <span class="sync-label">Провайдер:</span>
                    <span class="sync-value">${data.provider}</span>
                </div>` : ''}
                ${data.rev ? `
                <div class="sync-detail">
                    <span class="sync-label">Ревизия:</span>
                    <span class="sync-value">${data.rev}</span>
                </div>` : ''}
            `;
        } else {
            statusEl.innerHTML = '<p class="sync-empty">Синхронизация ещё не выполнялась</p>';
        }
    } catch (e) {
        statusEl.innerHTML = '<p class="sync-empty">Ошибка загрузки статуса</p>';
    }
}

document.addEventListener('DOMContentLoaded', () => {
    const searchInput = document.querySelector('.search-input');
    if (searchInput) {
        searchInput.addEventListener('keypress', (e) => {
            if (e.key === 'Enter') {
                searchInput.closest('form').submit();
            }
        });
    }

    loadSyncProviders();
    loadSyncStatus();
    loadBackupList();

    const params = new URLSearchParams(window.location.search);
    if (params.get('dropbox_connected') === '1') {
        window.history.replaceState({}, '', '/');
        const statusEl = document.getElementById('backup-status');
        if (statusEl) {
            statusEl.className = 'success';
            statusEl.style.display = 'block';
            statusEl.textContent = 'Dropbox успешно подключён!';
            setTimeout(() => { statusEl.style.display = 'none'; }, 3000);
        }
    }
    if (params.get('dropbox_error')) {
        window.history.replaceState({}, '', '/');
        const statusEl = document.getElementById('backup-status');
        if (statusEl) {
            statusEl.className = 'error';
            statusEl.style.display = 'block';
            statusEl.textContent = 'Ошибка подключения Dropbox. Попробуйте ещё раз.';
        }
    }
});
