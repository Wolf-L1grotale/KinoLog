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

async function loadDropboxStatus() {
    const textEl = document.getElementById('dropbox-status-text');
    const actionsEl = document.getElementById('dropbox-actions');
    const backupBtn = document.getElementById('backup-btn');
    const backupHint = document.querySelector('.backup-hint');
    if (!textEl) return;

    try {
        const resp = await fetch('/api/dropbox/status');
        const data = await resp.json();

        if (data.connected) {
            textEl.innerHTML = `Dropbox подключён <span class="dropbox-account">${data.account_name || ''}</span>`;
            if (actionsEl) actionsEl.innerHTML = '<button onclick="disconnectDropbox()" class="btn btn-sm btn-danger">Отключить</button>';
            if (backupBtn) {
                backupBtn.textContent = 'Сделать бэкап сейчас';
                backupBtn.disabled = false;
                backupBtn.onclick = triggerBackup;
            }
            if (backupHint) backupHint.textContent = 'Автоматическое копирование в Dropbox ежедневно в 03:00';
        } else if (data.configured) {
            textEl.textContent = 'Dropbox не подключён';
            if (actionsEl) actionsEl.innerHTML = '';
            if (backupBtn) {
                backupBtn.textContent = 'Подключить Dropbox';
                backupBtn.disabled = false;
                backupBtn.onclick = connectDropbox;
                backupBtn.className = 'btn btn-primary';
            }
            if (backupHint) backupHint.textContent = 'Подключите Dropbox для автоматических бэкапов';
        } else {
            textEl.textContent = 'Dropbox: настройте APP_KEY и APP_SECRET в .env';
            if (actionsEl) actionsEl.innerHTML = '';
            if (backupBtn) {
                backupBtn.textContent = 'Настроить Dropbox';
                backupBtn.disabled = true;
                backupBtn.className = 'btn btn-secondary';
            }
            if (backupHint) backupHint.textContent = 'Добавьте DROPBOX_APP_KEY и DROPBOX_APP_SECRET в .env';
        }
    } catch (e) {
        textEl.textContent = 'Dropbox: ошибка проверки статуса';
        if (actionsEl) actionsEl.innerHTML = '';
    }
}

async function connectDropbox() {
    try {
        const resp = await fetch('/api/dropbox/auth');
        const data = await resp.json();
        if (data.auth_url) {
            window.location.href = data.auth_url;
        } else if (data.error) {
            alert(data.error);
        }
    } catch (e) {
        alert('Не удалось начать авторизацию');
    }
}

async function disconnectDropbox() {
    if (!confirm('Отключить Dropbox? Бэкапы прекратятся.')) return;
    try {
        await fetch('/api/dropbox/disconnect', { method: 'POST' });
        loadDropboxStatus();
    } catch (e) {
        alert('Ошибка отключения');
    }
}

async function loadBackupList() {
    const container = document.getElementById('backup-list-container');
    if (!container) return;

    try {
        const resp = await fetch('/api/backups/list');
        const backups = await resp.json();

        if (!backups || backups.length === 0) {
            container.innerHTML = '<p class="backup-empty">Бэкапы не найдены</p>';
            return;
        }

        let html = '<div class="backup-list">';
        for (let i = 0; i < backups.length; i++) {
            const b = backups[i];
            const date = new Date(b.modified);
            const dateStr = date.toLocaleString('ru-RU');
            const sizeStr = formatSize(b.size);
            const latestClass = i === 0 ? ' backup-item-latest' : '';
            const latestBadge = i === 0 ? '<span class="backup-latest-badge">последний</span>' : '';
            html += `
                <div class="backup-item${latestClass}">
                    <div class="backup-item-info">
                        <span class="backup-item-name">${b.name} ${latestBadge}</span>
                        <span class="backup-item-meta">${dateStr} &middot; ${sizeStr}</span>
                    </div>
                    <div class="backup-item-actions">
                        <button onclick="restoreBackup('${b.path}')" class="btn btn-sm btn-primary">Восстановить</button>
                        <button onclick="deleteBackup('${b.path}', '${b.name}')" class="btn btn-sm btn-danger">Удалить</button>
                    </div>
                </div>`;
        }
        html += '</div>';
        container.innerHTML = html;
    } catch (e) {
        container.innerHTML = '<p class="backup-empty">Ошибка загрузки списка бэкапов</p>';
    }
}

async function restoreBackup(path) {
    if (!confirm('Перед восстановлением будет создан текущий бэкап. Продолжить?')) return;

    const statusEl = document.getElementById('backup-status');
    statusEl.className = '';
    statusEl.style.display = 'block';
    statusEl.textContent = 'Создание бэкапа текущего состояния...';

    try {
        const backupResp = await fetch('/api/backup', { method: 'POST' });
        const backupData = await backupResp.json();
        if (backupData.status === 'skipped') {
            statusEl.className = 'error';
            statusEl.textContent = 'Невозможно создать бэкап: Dropbox не подключён';
            return;
        }
    } catch (e) {
        statusEl.className = 'error';
        statusEl.textContent = 'Ошибка создания бэкапа перед восстановлением';
        return;
    }

    statusEl.textContent = 'Восстановление из бэкапа...';

    try {
        const formData = new FormData();
        formData.append('path', path);
        const resp = await fetch('/api/backups/restore', { method: 'POST', body: formData });
        const data = await resp.json();

        if (data.status === 'success') {
            statusEl.className = 'success';
            statusEl.textContent = data.message + ' Страница будет перезагружена...';
            setTimeout(() => { location.reload(); }, 2000);
        } else {
            statusEl.className = 'error';
            statusEl.textContent = 'Ошибка: ' + data.message;
        }
    } catch (e) {
        statusEl.className = 'error';
        statusEl.textContent = 'Ошибка сети при восстановлении';
    }
}

async function deleteBackup(path, name) {
    if (!confirm(`Удалить бэкап "${name}"? Это действие необратимо.`)) return;

    const statusEl = document.getElementById('backup-status');
    statusEl.className = '';
    statusEl.style.display = 'block';
    statusEl.textContent = 'Удаление бэкапа...';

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
        statusEl.textContent = 'Ошибка сети при удалении';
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
                    <span class="sync-value">${data.message || data.status || 'Нет данных'}</span>
                </div>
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

    loadDropboxStatus();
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
