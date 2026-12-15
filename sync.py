import os
import zipfile
import time
import json
import io
import hashlib
import shutil
import tempfile
import asyncio
import platform
import socket
import uuid
import aiosqlite
from datetime import datetime, timezone
from pathlib import Path
import database as db

from sync_config import get_active_provider, set_active_provider as _set_active_provider, load_sync_config
from sync_backends import (
    SYNC_FILE_NAME, SYNC_PATH, CloudConflictError,
    DropboxBackend, WebDavBackend, FolderBackend, get_backend, provider_title,
)

try:
    from timezone_utils import now_iso
except ImportError:
    def now_iso():
        return datetime.now(timezone.utc).isoformat()

SYNC_STATE_FILE = "sync_state.json"

# Serializes sync runs (analogue of @Synchronized in the mobile client).
_sync_lock = asyncio.Lock()


def _get_app_path():
    return os.environ.get("KINOLOG_APP_PATH") or os.path.dirname(os.path.abspath(db.DATABASE_PATH))


def get_sync_state_path():
    return os.path.join(_get_app_path(), SYNC_STATE_FILE)


def load_sync_state():
    """Legacy JSON state. Kept for reading old installations; the sync logic
    itself now uses the provider_state/sync_state tables."""
    path = get_sync_state_path()
    if os.path.exists(path):
        with open(path, "r") as f:
            return json.load(f)
    return {"last_sync_time": None, "local_hash": None}


def save_sync_state(state):
    with open(get_sync_state_path(), "w") as f:
        json.dump(state, f)


def calculate_db_hash(db_path=None):
    db_path = db_path or db.DATABASE_PATH
    if not os.path.exists(db_path):
        return None
    h = hashlib.md5()
    with open(db_path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Logical content checksum - byte-for-byte port of mobile ContentHash.kt.
# Excludes id/created_at/updated_at/local_* paths so two devices merged to the
# same logical state produce the same value.
# ---------------------------------------------------------------------------

NULL = "\x00"
SEP = "\x01"


def _text(v):
    return NULL if v is None else str(v)


def _text_default(v, default):
    return default if v is None else str(v)


def _int(v):  # Kotlin: getInt()/getLong() on NULL -> 0
    return "0" if v is None else str(int(v))


def _double(v):  # Kotlin: Double?.toString() -> "8.0", "7.5"
    if v is None:
        return NULL
    f = float(v)
    return f"{f:.1f}" if f == int(f) else repr(f)


def content_hash(rows):
    md = hashlib.md5()
    for r in sorted(rows, key=lambda x: int(x["tmdb_id"])):
        fields = [
            str(int(r["tmdb_id"])),
            _text(r.get("imdb_id")),
            _text(r.get("title")),
            _text(r.get("original_title")),
            _text_default(r.get("media_type"), "movie"),
            _text(r.get("poster_path")),
            _text(r.get("backdrop_path")),
            _text(r.get("overview")),
            _text(r.get("release_date")),
            _double(r.get("vote_average")),
            _text_default(r.get("current_status"), "watching"),
            _int(r.get("current_season")),
            _int(r.get("current_episode")),
            _int(r.get("total_seasons")),
            _int(r.get("total_episodes")),
            _text(r.get("notes")),
            _double(r.get("personal_rating")),
            _int(r.get("hlc_time")),
            _int(r.get("hlc_counter")),
            _text_default(r.get("device_id"), ""),
            _text(r.get("deleted_at")),
        ]
        md.update(SEP.join(fields).encode("utf-8"))
        md.update(b"\n")
    return md.hexdigest()


def create_sync_zip(db_path=None, fingerprint=None, vault_id=None,
                    base_rev=None, account_name="", provider="dropbox"):
    db_path = db_path or db.DATABASE_PATH
    covers_dir = os.path.join(_get_app_path(), "static", "covers")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zipf:
        zipf.write(db_path, "kinolog.db")
        if os.path.exists(covers_dir):
            for img_file in Path(covers_dir).glob("*.jpg"):
                zipf.write(img_file, f"covers/{img_file.name}")

        from hlc import _state_path, get_device_id
        hlc_path = _state_path()
        if os.path.exists(hlc_path):
            zipf.write(hlc_path, "hlc_state.json")

        db_hash = calculate_db_hash(db_path)
        metadata = {
            "timestamp": time.time(),
            "device_time": now_iso(),
            "db_hash": db_hash,
        }
        # Enpass-style block. Older clients ignore it; newer ones use it to
        # decide which side changed without transferring the whole vault.
        sync_info = {
            "vault_id": vault_id or uuid.uuid4().hex,
            "sync_type": provider,
            "device_id": get_device_id(),
            "last_modified_time": now_iso(),
            "last_modified_device": socket.gethostname() or platform.node() or "desktop",
            "last_modified_by_user": account_name or "",
            "checksum": fingerprint or "",
            "db_hash": db_hash,
        }
        if base_rev is not None:
            sync_info["revision"] = base_rev
        metadata["sync_info"] = sync_info
        zipf.writestr("metadata.json", json.dumps(metadata))

    buf.seek(0)
    return buf.read()


def parse_sync_info(zip_bytes):
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zipf:
            if "metadata.json" not in zipf.namelist():
                return {}
            metadata = json.loads(zipf.read("metadata.json").decode("utf-8"))
            info = metadata.get("sync_info")
            return info if isinstance(info, dict) else {}
    except Exception:
        return {}


def restore_from_sync_zip(db_path, zip_bytes):
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zipf:
        if "kinolog.db" in zipf.namelist():
            with zipf.open("kinolog.db") as db_file:
                with open(db_path, "wb") as out:
                    out.write(db_file.read())

        covers_dir = os.path.join(_get_app_path(), "static", "covers")
        os.makedirs(covers_dir, exist_ok=True)

        for name in zipf.namelist():
            if name.startswith("covers/") and name.endswith(".jpg"):
                cover_path = os.path.join(_get_app_path(), "static", name)
                os.makedirs(os.path.dirname(cover_path), exist_ok=True)
                with zipf.open(name) as src:
                    with open(cover_path, "wb") as dst:
                        dst.write(src.read())


async def _read_remote_titles(remote_db_path):
    conn = await aiosqlite.connect(remote_db_path)
    try:
        cursor = await conn.execute("SELECT * FROM titles")
        rows = await cursor.fetchall()
        col_names = [desc[0] for desc in cursor.description]
        return [dict(zip(col_names, row)) for row in rows]
    finally:
        await conn.close()


def _hlc(row):
    return (
        row.get("hlc_time") or 0,
        row.get("hlc_counter") or 0,
        row.get("device_id") or "",
    )


async def merge_databases_from_zip(local_db_path, zip_bytes):
    """Merge the cloud DB into the local DB using HLC last-writer-wins.

    Deletions propagate only through explicit `deleted_at` tombstones; a title
    missing from the remote copy is NOT treated as deleted.
    """
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zipf:
        if "kinolog.db" not in zipf.namelist():
            return {"inserted": 0, "updated": 0, "deleted": 0, "remote_fingerprint": ""}

        if "hlc_state.json" in zipf.namelist():
            try:
                remote_hlc = json.loads(zipf.read("hlc_state.json"))
                from hlc import update_from
                update_from(remote_hlc.get("last_hlc_time", 0), remote_hlc.get("last_counter", 0))
            except Exception:
                pass

        tmp_dir = tempfile.mkdtemp()
        try:
            remote_db_path = os.path.join(tmp_dir, "remote.db")
            with zipf.open("kinolog.db") as src:
                with open(remote_db_path, "wb") as dst:
                    dst.write(src.read())

            remote_titles = await _read_remote_titles(remote_db_path)
            remote_fingerprint = content_hash(
                [r for r in remote_titles if r.get("tmdb_id")]
            )

            inserted = 0
            updated = 0
            deleted = 0

            from hlc import compare as hlc_compare, update_from

            for r in remote_titles:
                tmdb_id = r.get("tmdb_id")
                if not tmdb_id:
                    continue

                local = await db.get_title_any(tmdb_id)
                r_hlc = _hlc(r)

                if r.get("deleted_at"):
                    # Explicit tombstone: deletion wins ties against a live
                    # row, but a newer local edit keeps the title alive.
                    if local is not None:
                        cmp = hlc_compare(r_hlc, _hlc(local))
                        should_apply = cmp >= 0 if not local.get("deleted_at") else cmp > 0
                        if should_apply:
                            await db.apply_remote_title(r)
                            update_from(r_hlc[0], r_hlc[1])
                            if not local.get("deleted_at"):
                                deleted += 1
                    continue

                if local is None:
                    await db.apply_remote_title(r)
                    update_from(r_hlc[0], r_hlc[1])
                    inserted += 1
                    continue

                # A newer live remote row replaces the local one and also
                # resurrects a local tombstone.
                if hlc_compare(r_hlc, _hlc(local)) > 0:
                    await db.apply_remote_title(r)
                    update_from(r_hlc[0], r_hlc[1])
                    updated += 1

            covers_dir = os.path.join(_get_app_path(), "static", "covers")
            os.makedirs(covers_dir, exist_ok=True)
            for name in zipf.namelist():
                if name.startswith("covers/") and name.endswith(".jpg"):
                    cover_path = os.path.join(_get_app_path(), "static", name)
                    os.makedirs(os.path.dirname(cover_path), exist_ok=True)
                    if not os.path.exists(cover_path):
                        with zipf.open(name) as src:
                            with open(cover_path, "wb") as dst:
                                dst.write(src.read())

            return {
                "inserted": inserted,
                "updated": updated,
                "deleted": deleted,
                "remote_fingerprint": remote_fingerprint,
            }
        except Exception as e:
            return {"inserted": 0, "updated": 0, "deleted": 0,
                    "remote_fingerprint": "", "error": str(e)}
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


# Compatibility shim (used by old code paths / tests that monkeypatch).
async def get_dropbox_client(db_path=None):
    backend = await DropboxBackend.create()
    return backend.dbx if backend else None


async def _resolve_backend(provider, app_path):
    # Backward compat: tests monkeypatch get_dropbox_client() to return a fake client.
    if provider == "dropbox":
        # If get_dropbox_client was monkeypatched, honor it.
        try:
            dbx = await get_dropbox_client(db.DATABASE_PATH)
        except TypeError:
            dbx = await get_dropbox_client()
        if dbx is not None:
            # if it's our real backend client, also try to preserve account name
            tokens = await db.get_dropbox_tokens()
            return DropboxBackend(dbx, (tokens or {}).get("account_name"))
    return await get_backend(provider, app_path)


def _merge_message(merge, base):
    if not merge or merge.get("error"):
        return base
    inserted = merge.get("inserted", 0)
    updated = merge.get("updated", 0)
    deleted = merge.get("deleted", 0)
    if inserted == 0 and updated == 0 and deleted == 0:
        return base
    parts = []
    if inserted > 0:
        parts.append(f"Добавлено: {inserted}")
    if updated > 0:
        parts.append(f"Обновлено: {updated}")
    if deleted > 0:
        parts.append(f"Удалено: {deleted}")
    return ", ".join(parts)


async def _remember(provider, state, vault_id, remote_id, meta, fingerprint, account_name):
    await db.save_provider_state({
        "provider": provider,
        "vault_id": vault_id,
        "remote_id": remote_id or state.get("remote_id"),
        "remote_rev": (meta.rev if meta else None) or state.get("remote_rev"),
        "remote_hash": (meta.content_hash if meta else None) or state.get("remote_hash"),
        "remote_modified": (meta.server_modified if meta else None) or state.get("remote_modified"),
        "local_fingerprint": fingerprint,
        "last_sync_time": now_iso(),
        "account_name": account_name or state.get("account_name"),
        "config_json": state.get("config_json") or "{}",
    })


async def _perform_sync_once(db_path, backend, provider, sync_type, force_upload, account_name):
    state = await db.get_provider_state(provider)
    local_fp = await db.content_fingerprint()
    local_dirty = (
        state.get("local_fingerprint") is None
        or state.get("local_fingerprint") != local_fp
    )
    # Shared identity of the vault in the cloud (adopted from the cloud copy).
    cloud_vault_id = state.get("remote_id") or state.get("vault_id")

    if force_upload:
        zip_bytes = create_sync_zip(db_path, local_fp, cloud_vault_id,
                                    base_rev=None, account_name=account_name, provider=provider)
        meta = await backend.upload(zip_bytes, None)
        await _remember(provider, state, cloud_vault_id, cloud_vault_id, meta, local_fp, account_name)
        msg = "Локальные данные загружены в облако (перезапись)"
        await db.log_sync(sync_type, "uploaded", msg, local_fp, meta.content_hash)
        return {"action": "uploaded", "message": msg}

    remote_meta = await backend.get_remote_meta()
    if remote_meta is None:
        # Cloud empty / file missing -> upload the local copy.
        zip_bytes = create_sync_zip(db_path, local_fp, cloud_vault_id,
                                    base_rev=None, account_name=account_name, provider=provider)
        meta = await backend.upload(zip_bytes, None)
        await _remember(provider, state, cloud_vault_id, cloud_vault_id, meta, local_fp, account_name)
        msg = "Данные загружены в облако"
        await db.log_sync(sync_type, "uploaded", msg, local_fp, meta.content_hash)
        return {"action": "uploaded", "message": msg}

    remote_changed = (
        state.get("remote_rev") is None
        or state.get("remote_rev") != remote_meta.rev
    )

    if not remote_changed and not local_dirty:
        await _remember(provider, state, cloud_vault_id, state.get("remote_id"), remote_meta, local_fp, account_name)
        await db.log_sync(sync_type, "up_to_date", "Данные актуальны",
                          local_fp, remote_meta.content_hash)
        return {"action": "up_to_date", "message": "Данные актуальны"}

    if not remote_changed and local_dirty:
        zip_bytes = create_sync_zip(db_path, local_fp, cloud_vault_id,
                                    base_rev=remote_meta.rev,
                                    account_name=account_name, provider=provider)
        meta = await backend.upload(zip_bytes, remote_meta.rev)
        await _remember(provider, state, cloud_vault_id, cloud_vault_id, meta, local_fp, account_name)
        msg = "Изменения загружены в облако"
        await db.log_sync(sync_type, "uploaded", msg, local_fp, meta.content_hash)
        return {"action": "uploaded", "message": msg}

    # Cloud changed -> fetch, verify identity, merge, upload only if needed.
    remote_zip = await backend.download()
    if remote_zip is None:
        raise RuntimeError("Не удалось скачать облачную копию")
    info = parse_sync_info(remote_zip)

    if (state.get("remote_id") and info.get("vault_id")
            and state.get("remote_id") != info.get("vault_id")):
        msg = "Облачная копия принадлежит другому хранилищу (REMOTE ID NOT MATCHING)"
        await db.log_sync(sync_type, "conflict", msg, local_fp, remote_meta.content_hash)
        return {"action": "conflict", "message": msg}

    merge = await merge_databases_from_zip(db_path, remote_zip)
    merged_fp = await db.content_fingerprint()
    remote_fp = info.get("checksum") or merge.get("remote_fingerprint") or ""
    need_upload = local_dirty or not remote_fp or remote_fp != merged_fp
    # Adopt the cloud vault id so every device advertises the same identity.
    vault_id = info.get("vault_id") or cloud_vault_id

    final_meta = remote_meta
    if need_upload:
        zip_bytes = create_sync_zip(db_path, merged_fp, vault_id,
                                    base_rev=remote_meta.rev,
                                    account_name=account_name, provider=provider)
        final_meta = await backend.upload(zip_bytes, remote_meta.rev)
    await _remember(provider, state, vault_id, vault_id, final_meta, merged_fp, account_name)

    base = "Данные синхронизированы" if need_upload else "Данные обновлены из облака"
    msg = _merge_message(merge, base)
    await db.log_sync(sync_type, "synced", msg, merged_fp, final_meta.content_hash)
    return {"action": "synced" if need_upload else "downloaded", "message": msg}


async def perform_sync(db_path, force_upload=False, sync_type="manual", provider=None):
    db_path = db_path or db.DATABASE_PATH
    provider = provider or get_active_provider(_get_app_path())
    if provider == "wifi":
        return {"action": "none", "message": "Wi-Fi Sync пока недоступен на десктопе"}
    async with _sync_lock:
        backend = await _resolve_backend(provider, _get_app_path())
        if not backend or not backend.is_connected():
            await db.log_sync(sync_type, "skipped", f"{provider_title(provider)} не подключён")
            return {"action": "none", "message": f"{provider_title(provider)} не подключён"}

        account_name = backend.account_label() or ""

        attempt = 0
        while True:
            try:
                return await _perform_sync_once(
                    db_path, backend, provider, sync_type, force_upload, account_name
                )
            except CloudConflictError:
                # The cloud copy changed under us; re-read and merge once more.
                attempt += 1
                if attempt >= 2:
                    msg = "Облачная копия изменилась во время синхронизации. Повторите позже."
                    await db.log_sync(sync_type, "conflict", msg)
                    return {"action": "conflict", "message": msg}
            except Exception as e:
                await db.log_sync(sync_type, "error", str(e))
                return {"action": "error", "message": f"Ошибка синхронизации: {e}"}


async def sync_on_startup(db_path):
    return await perform_sync(db_path, sync_type="startup")


async def sync_after_connect(db_path, provider="dropbox"):
    return await perform_sync(db_path, sync_type="connect", provider=provider)


async def force_sync(db_path=None, provider=None):
    return await perform_sync(db_path, sync_type="manual", provider=provider)


async def overwrite_cloud(db_path=None, provider=None):
    return await perform_sync(db_path, force_upload=True, sync_type="manual_overwrite", provider=provider)


async def backup_to_dropbox(db_path=None):
    # Backward-compatible: scheduled backup uploads via active provider (defaults to dropbox).
    provider = get_active_provider(_get_app_path())
    result = await perform_sync(db_path, force_upload=True, sync_type="backup", provider=provider)
    if result.get("action") == "none":
        return {"status": "skipped", "message": result.get("message", f"{provider_title(provider)} не подключён")}
    if result.get("action") in ("error", "conflict"):
        return {"status": "error", "message": result.get("message", "Ошибка синхронизации")}
    return {"status": "success", "message": result.get("message", "Данные загружены в облако")}


async def delete_cloud_copy(provider=None):
    provider = provider or get_active_provider(_get_app_path())
    backend = await get_backend(provider, _get_app_path())
    if not backend or not backend.is_connected():
        return {"status": "error", "message": f"{provider_title(provider)} не подключён"}
    try:
        ok = await backend.delete_remote()
        if ok:
            state = await db.get_provider_state(provider)
            state.update({"remote_id": None, "remote_rev": None, "remote_hash": None, "remote_modified": None})
            await db.save_provider_state(state)
        return {"status": "success" if ok else "error", "message": "Облачная копия удалена" if ok else "Не удалось удалить облачную копию"}
    except Exception as e:
        return {"status": "error", "message": str(e)}


async def disconnect_provider(provider):
    if provider == "dropbox":
        await db.delete_dropbox_tokens()
    elif provider == "webdav":
        from sync_config import load_sync_config, save_sync_config
        cfg = load_sync_config(_get_app_path())
        cfg["webdav_password"] = ""
        save_sync_config(cfg, _get_app_path())
    elif provider == "folder":
        from sync_config import load_sync_config, save_sync_config
        cfg = load_sync_config(_get_app_path())
        cfg["folder_path"] = ""
        save_sync_config(cfg, _get_app_path())
    return {"status": "disconnected"}


def set_active_provider(provider):
    return _set_active_provider(provider, _get_app_path())


async def get_provider_states():
    active = get_active_provider(_get_app_path())
    cfg = load_sync_config(_get_app_path())
    states = {}
    for p in ("dropbox", "webdav", "folder", "wifi"):
        st = await db.get_provider_state(p)
        connected = False
        label = None
        if p == "dropbox":
            tokens = await db.get_dropbox_tokens()
            connected = tokens is not None
            label = (tokens or {}).get("account_name")
        elif p == "webdav":
            connected = bool((cfg.get("webdav_url") or "").strip())
            label = (cfg.get("webdav_url") or "").strip() or None
        elif p == "folder":
            connected = bool((cfg.get("folder_path") or "").strip())
            label = (cfg.get("folder_path") or "").strip() or None
        states[p] = {
            "provider": p,
            "title": provider_title(p),
            "active": p == active,
            "connected": connected,
            "account_name": label or st.get("account_name"),
            "vault_id": st.get("vault_id"),
            "remote_id": st.get("remote_id"),
            "remote_rev": st.get("remote_rev"),
            "last_sync_time": st.get("last_sync_time"),
            "local_fingerprint": st.get("local_fingerprint"),
            "available": p != "wifi",
        }
    return {"active": active, "providers": states, "config": {
        "webdav_url": cfg.get("webdav_url", ""),
        "webdav_username": cfg.get("webdav_username", ""),
        "webdav_password_set": bool(cfg.get("webdav_password")),
        "folder_path": cfg.get("folder_path", ""),
    }}


async def get_backup_status():
    from database import get_sync_status as db_get_sync_status

    sync_status = await db_get_sync_status()
    return {
        "sync_status": sync_status,
        "last_sync": sync_status.get("sync_time"),
        "sync_message": sync_status.get("message", "")
    }


async def get_sync_status():
    from database import get_sync_status as db_get_sync_status
    return await db_get_sync_status()
