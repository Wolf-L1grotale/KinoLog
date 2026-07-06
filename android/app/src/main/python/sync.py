import os
import zipfile
import time
import json
import io
import hashlib
import shutil
import tempfile
import aiosqlite
from datetime import datetime, timezone
from pathlib import Path
import database as db
import dropbox_auth

try:
    from timezone_utils import now_iso
except ImportError:
    def now_iso():
        return datetime.now(timezone.utc).isoformat()

SYNC_FILE_NAME = "kinolog_sync.zip"
SYNC_STATE_FILE = "sync_state.json"


def _get_app_path():
    return os.environ.get("KINOLOG_APP_PATH") or os.path.dirname(os.path.abspath(db.DATABASE_PATH))


def get_sync_state_path():
    return os.path.join(_get_app_path(), SYNC_STATE_FILE)


def load_sync_state():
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


def create_sync_zip(db_path=None):
    db_path = db_path or db.DATABASE_PATH
    covers_dir = os.path.join(_get_app_path(), "static", "covers")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zipf:
        zipf.write(db_path, "kinolog.db")
        if os.path.exists(covers_dir):
            for img_file in Path(covers_dir).glob("*.jpg"):
                zipf.write(img_file, f"covers/{img_file.name}")

        metadata = {
            "timestamp": time.time(),
            "device_time": now_iso(),
            "db_hash": calculate_db_hash(db_path)
        }
        zipf.writestr("metadata.json", json.dumps(metadata))

    buf.seek(0)
    return buf.read()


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


async def merge_databases_from_zip(local_db_path, zip_bytes):
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zipf:
        if "kinolog.db" not in zipf.namelist():
            return {"inserted": 0, "updated": 0, "deleted": 0}

        tmp_dir = tempfile.mkdtemp()
        try:
            remote_db_path = os.path.join(tmp_dir, "remote.db")
            with zipf.open("kinolog.db") as src:
                with open(remote_db_path, "wb") as dst:
                    dst.write(src.read())

            remote_titles = await _read_remote_titles(remote_db_path)

            inserted = 0
            updated = 0
            deleted = 0

            remote_tmdb_ids = set()

            for r in remote_titles:
                tmdb_id = r.get("tmdb_id")
                if not tmdb_id:
                    continue

                remote_tmdb_ids.add(tmdb_id)
                deleted_at = r.get("deleted_at")

                if deleted_at:
                    local = await db.get_title_any(tmdb_id)
                    if local:
                        async with aiosqlite.connect(local_db_path) as ldb:
                            await ldb.execute(
                                "UPDATE titles SET deleted_at = ?, updated_at = ? WHERE tmdb_id = ?",
                                (deleted_at, deleted_at, tmdb_id)
                            )
                            await ldb.commit()
                        deleted += 1
                    continue

                local = await db.get_title_any(tmdb_id)

                if local is None:
                    await db.add_title(
                        tmdb_id=tmdb_id,
                        title=r.get("title", ""),
                        original_title=r.get("original_title", ""),
                        media_type=r.get("media_type", "movie"),
                        poster_path=r.get("poster_path", ""),
                        backdrop_path=r.get("backdrop_path", ""),
                        overview=r.get("overview", ""),
                        release_date=r.get("release_date", ""),
                        vote_average=r.get("vote_average", 0),
                        total_seasons=r.get("total_seasons", 0),
                        total_episodes=r.get("total_episodes", 0),
                        local_poster_path=r.get("local_poster_path", ""),
                        local_backdrop_path=r.get("local_backdrop_path", ""),
                        imdb_id=r.get("imdb_id", ""),
                    )
                    await db.update_title(
                        tmdb_id=tmdb_id,
                        current_status=r.get("current_status", "watching"),
                        current_season=r.get("current_season", 1),
                        current_episode=r.get("current_episode", 1),
                        notes=r.get("notes", ""),
                    )
                    inserted += 1
                elif local.get("deleted_at"):
                    continue
                else:
                    r_ts = str(r.get("updated_at") or "")
                    l_ts = str(local.get("updated_at") or "")
                    if r_ts > l_ts:
                        await db.update_title(
                            tmdb_id=tmdb_id,
                            current_status=r.get("current_status", local.get("current_status", "watching")),
                            current_season=r.get("current_season", local.get("current_season", 1)),
                            current_episode=r.get("current_episode", local.get("current_episode", 1)),
                            notes=r.get("notes", local.get("notes", "")),
                        )
                        updated += 1

            all_local = await db.get_all_titles_including_deleted()
            for local_title in all_local:
                local_tmdb_id = local_title.get("tmdb_id")
                if local_tmdb_id and local_tmdb_id not in remote_tmdb_ids:
                    if not local_title.get("deleted_at"):
                        try:
                            from timezone_utils import now_iso
                            now = now_iso()
                        except ImportError:
                            now = datetime.now().isoformat()
                        async with aiosqlite.connect(local_db_path) as ldb:
                            await ldb.execute(
                                "UPDATE titles SET deleted_at = ?, updated_at = ? WHERE tmdb_id = ?",
                                (now, now, local_tmdb_id)
                            )
                            await ldb.commit()
                        deleted += 1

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

            return {"inserted": inserted, "updated": updated, "deleted": deleted}
        except Exception as e:
            return {"inserted": 0, "updated": 0, "deleted": 0, "error": str(e)}
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


async def get_dropbox_client(db_path=None):
    tokens = await db.get_dropbox_tokens()
    if not tokens:
        return None

    access_token = tokens["access_token"]
    refresh_token = tokens["refresh_token"]
    expires_at = tokens.get("expires_at")

    if dropbox_auth.is_token_expired(expires_at):
        try:
            new_data = dropbox_auth.refresh_access_token(refresh_token)
            access_token = new_data["access_token"]
            new_expires_in = new_data.get("expires_in", 0)
            new_expires_at = time.time() + new_expires_in if new_expires_in else None
            if "refresh_token" in new_data:
                refresh_token = new_data["refresh_token"]
            await db.update_dropbox_access_token(access_token, new_expires_at)
        except Exception:
            return None

    return dropbox_auth.get_dropbox_client(access_token)


async def upload_sync_file(dbx, db_path=None):
    db_path = db_path or db.DATABASE_PATH
    zip_bytes = create_sync_zip(db_path)

    try:
        dbx.files_upload(zip_bytes, f"/{SYNC_FILE_NAME}", mode="overwrite")

        state = load_sync_state()
        state["last_sync_time"] = time.time()
        state["local_hash"] = calculate_db_hash(db_path)
        save_sync_state(state)

        return {"status": "success", "message": "Данные загружены в облако"}
    except Exception as e:
        return {"status": "error", "message": str(e)}


async def download_sync_file(dbx):
    try:
        result = dbx.files_download(f"/{SYNC_FILE_NAME}")
        if hasattr(result, "content"):
            return result.content
        _, res = result
        return res.content
    except Exception:
        return None


async def sync_on_startup(db_path):
    state = load_sync_state()
    local_hash = calculate_db_hash(db_path)
    was_launched_before = state.get("last_sync_time") is not None

    dbx = await get_dropbox_client(db_path)
    if not dbx:
        await db.log_sync("startup", "skipped", "Dropbox не подключён")
        return {"action": "none", "message": "Dropbox не подключён"}

    remote_data = await download_sync_file(dbx)

    if not remote_data:
        if not was_launched_before:
            result = await upload_sync_file(dbx, db_path)
            await db.log_sync("startup", "uploaded", result.get("message", "Данные загружены"),
                             calculate_db_hash(db_path))
            return {"action": "uploaded", "message": result.get("message", "Данные загружены")}
        await db.log_sync("startup", "up_to_date", "Данные актуальны", local_hash)
        return {"action": "up_to_date", "message": "Данные актуальны"}

    merge_result = await merge_databases_from_zip(db_path, remote_data)

    state = load_sync_state()
    state["last_sync_time"] = time.time()
    state["local_hash"] = calculate_db_hash(db_path)
    save_sync_state(state)

    await upload_sync_file(dbx, db_path)

    if merge_result and not merge_result.get("error"):
        ins = merge_result['inserted']
        upd = merge_result['updated']
        del_count = merge_result.get('deleted', 0)
        if ins == 0 and upd == 0 and del_count == 0:
            msg = "Данные актуальны"
        else:
            parts = []
            if ins > 0:
                parts.append(f"Добавлено: {ins}")
            if upd > 0:
                parts.append(f"Обновлено: {upd}")
            if del_count > 0:
                parts.append(f"Удалено: {del_count}")
            msg = ", ".join(parts)
    else:
        msg = "Данные синхронизированы"

    await db.log_sync("startup", "synced", msg, calculate_db_hash(db_path))
    return {"action": "synced", "message": msg}


async def sync_after_connect(db_path):
    dbx = await get_dropbox_client(db_path)
    if not dbx:
        return {"action": "none", "message": "Dropbox не подключён"}

    remote_data = await download_sync_file(dbx)
    if remote_data:
        merge_result = await merge_databases_from_zip(db_path, remote_data)

        state = load_sync_state()
        state["last_sync_time"] = time.time()
        state["local_hash"] = calculate_db_hash(db_path)
        save_sync_state(state)

        await upload_sync_file(dbx, db_path)

        if merge_result and not merge_result.get("error"):
            ins = merge_result['inserted']
            upd = merge_result['updated']
            del_count = merge_result.get('deleted', 0)
            if ins == 0 and upd == 0 and del_count == 0:
                msg = "Данные актуальны"
            else:
                parts = []
                if ins > 0:
                    parts.append(f"Добавлено: {ins}")
                if upd > 0:
                    parts.append(f"Обновлено: {upd}")
                if del_count > 0:
                    parts.append(f"Удалено: {del_count}")
                msg = ", ".join(parts)
        else:
            msg = "Данные синхронизированы"
        await db.log_sync("connect", "restored", msg, calculate_db_hash(db_path))
        return {"action": "restored", "message": msg}

    result = await upload_sync_file(dbx, db_path)
    await db.log_sync("connect", "uploaded", result.get("message", "Данные загружены"),
                     calculate_db_hash(db_path))
    return {"action": "uploaded", "message": result.get("message", "Данные загружены")}


async def force_sync(db_path=None):
    db_path = db_path or db.DATABASE_PATH
    try:
        dbx = await get_dropbox_client(db_path)
        if not dbx:
            await db.log_sync("manual", "skipped", "Dropbox не подключён")
            return {"action": "none", "message": "Dropbox не подключён"}

        remote_data = await download_sync_file(dbx)

        if not remote_data:
            result = await upload_sync_file(dbx, db_path)
            await db.log_sync("manual", "uploaded", result.get("message", "Данные загружены"),
                             calculate_db_hash(db_path))
            return {"action": "uploaded", "message": "Данные загружены в облако"}

        merge_result = await merge_databases_from_zip(db_path, remote_data)

        state = load_sync_state()
        state["last_sync_time"] = time.time()
        state["local_hash"] = calculate_db_hash(db_path)
        save_sync_state(state)

        result = await upload_sync_file(dbx, db_path)

        if merge_result and not merge_result.get("error"):
            ins = merge_result['inserted']
            upd = merge_result['updated']
            del_count = merge_result.get('deleted', 0)
            if ins == 0 and upd == 0 and del_count == 0:
                msg = "Данные уже синхронизированы"
            else:
                parts = []
                if ins > 0:
                    parts.append(f"добавлено {ins}")
                if upd > 0:
                    parts.append(f"обновлено {upd}")
                if del_count > 0:
                    parts.append(f"удалено {del_count}")
                msg = "Слияние: " + ", ".join(parts)
        else:
            err = merge_result.get("error", "") if merge_result else ""
            msg = "Слияние выполнено" + (f" ({err})" if err else "")

        await db.log_sync("manual", "synced", msg, calculate_db_hash(db_path))
        return {"action": "synced", "message": msg}

    except Exception as e:
        await db.log_sync("manual", "error", str(e))
        return {"action": "error", "message": f"Ошибка синхронизации: {e}"}


async def backup_to_dropbox(db_path=None):
    db_path = db_path or db.DATABASE_PATH
    try:
        dbx = await get_dropbox_client(db_path)
        if not dbx:
            return {"status": "skipped", "message": "Dropbox не подключён"}

        result = await upload_sync_file(dbx, db_path)
        await db.log_sync("backup", result.get("status", "success"),
                         result.get("message", "Бэкап создан"),
                         calculate_db_hash(db_path))
        return result
    except Exception as e:
        await db.log_sync("backup", "error", str(e))
        return {"status": "error", "message": str(e)}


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
