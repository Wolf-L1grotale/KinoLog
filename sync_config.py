import json, os

def _path(app_path=None):
    app_path = app_path or os.environ.get("KINOLOG_APP_PATH") or os.getcwd()
    return os.path.join(app_path, "sync_config.json")

DEFAULTS = {
    "sync_provider": "dropbox",
    "webdav_url": "",
    "webdav_username": "",
    "webdav_password": "",
    "folder_path": "",
}

def load_sync_config(app_path=None):
    path = _path(app_path)
    data = dict(DEFAULTS)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                for k in DEFAULTS:
                    if k in loaded and loaded[k] is not None:
                        data[k] = loaded[k]
        except Exception:
            pass
    return data

def save_sync_config(cfg, app_path=None):
    path = _path(app_path)
    data = dict(DEFAULTS)
    data.update({k: cfg.get(k, data[k]) for k in DEFAULTS})
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return data

def get_active_provider(app_path=None):
    return load_sync_config(app_path).get("sync_provider") or "dropbox"

def set_active_provider(provider, app_path=None):
    cfg = load_sync_config(app_path)
    cfg["sync_provider"] = provider
    save_sync_config(cfg, app_path)
    return provider
