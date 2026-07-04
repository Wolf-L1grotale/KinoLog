import os
import sys
import zipfile
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from dotenv import load_dotenv
from database import log_backup, log_sync, get_database_size, DATABASE_PATH, get_dropbox_tokens, update_dropbox_access_token
import dropbox_auth

load_dotenv()

def _resolve_static(subdir):
    bundle_path = os.environ.get("KINOLOG_BUNDLE_PATH")
    if bundle_path:
        return Path(bundle_path) / subdir
    if getattr(sys, 'frozen', False):
        local = Path(os.getcwd()) / subdir
        if local.exists():
            return local
        return Path(sys._MEIPASS) / subdir
    return Path(subdir)

DROPBOX_BACKUP_FOLDER = "/kinolog_backups"
BACKUP_RETENTION_DAYS = 30
COVERS_DIR = _resolve_static("static/covers")


async def _get_dropbox_client():
    tokens = await get_dropbox_tokens()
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
            await update_dropbox_access_token(access_token, new_expires_at)
        except Exception:
            return None

    return dropbox_auth.get_dropbox_client(access_token)


async def backup_to_dropbox() -> dict:
    dbx = await _get_dropbox_client()
    if not dbx:
        return {"status": "skipped", "message": "Dropbox не подключён"}

    try:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_filename = f"kinolog_backup_{timestamp}.zip"
        local_backup_path = f"./backups/{backup_filename}"
        dropbox_path = f"{DROPBOX_BACKUP_FOLDER}/{backup_filename}"

        os.makedirs("./backups", exist_ok=True)

        with zipfile.ZipFile(local_backup_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            zipf.write(DATABASE_PATH, "kinolog.db")

            if COVERS_DIR.exists():
                for img_file in COVERS_DIR.glob("*.jpg"):
                    zipf.write(img_file, f"covers/{img_file.name}")

        file_size = os.path.getsize(local_backup_path)

        with open(local_backup_path, "rb") as f:
            dbx.files_upload(f.read(), dropbox_path)

        await log_backup("success", file_size)
        await log_sync("backup", "success", f"Создан бэкап: {backup_filename}")
        cleanup_old_backups(dbx)

        os.remove(local_backup_path)

        return {
            "status": "success",
            "filename": backup_filename,
            "size": file_size,
            "dropbox_path": dropbox_path,
            "message": f"Бэкап создан: {backup_filename}"
        }

    except Exception as e:
        await log_backup("error", error_message=str(e))
        await log_sync("backup", "error", str(e))
        return {"status": "error", "message": str(e)}

def cleanup_old_backups(dbx):
    try:
        result = dbx.files_list_folder(DROPBOX_BACKUP_FOLDER)
        files = result.entries if hasattr(result, "entries") else result
        cutoff = datetime.now().timestamp() - (BACKUP_RETENTION_DAYS * 86400)

        for file in files:
            file_time = None
            if hasattr(file, "server_modified"):
                file_time = file.server_modified.timestamp()
            elif isinstance(file, dict) and "server_modified" in file:
                from datetime import datetime as dt
                file_time = dt.fromisoformat(file["server_modified"]).timestamp()

            if file_time and file_time < cutoff:
                path = file.path_lower if hasattr(file, "path_lower") else file.get("path_lower", "")
                if path:
                    dbx.files_delete_v2(path)
    except Exception:
        pass

async def get_backup_status() -> dict:
    from database import get_all_backups, get_sync_status

    backups = await get_all_backups()
    sync_status = await get_sync_status()

    return {
        "backups": backups,
        "sync_status": sync_status,
        "total_backups": len(backups)
    }

async def list_dropbox_backups() -> list:
    dbx = await _get_dropbox_client()
    if not dbx:
        return []

    try:
        result = dbx.files_list_folder(DROPBOX_BACKUP_FOLDER)
        files = result.entries if hasattr(result, "entries") else result
        backups = []
        for file in files:
            name = file.name if hasattr(file, "name") else file.get("name", "")
            size = file.size if hasattr(file, "size") else file.get("size", 0)
            modified = ""
            if hasattr(file, "server_modified"):
                modified = file.server_modified.isoformat()
            elif isinstance(file, dict) and "server_modified" in file:
                modified = file["server_modified"]

            if name.startswith("kinolog_backup_") and len(name) > 25:
                try:
                    ts = name.replace("kinolog_backup_", "").replace(".zip", "")
                    local_dt = datetime.strptime(ts, "%Y%m%d_%H%M%S")
                    try:
                        from timezone_utils import get_tz_offset
                        offset = get_tz_offset()
                    except Exception:
                        offset = 0
                    local_tz = timezone(timedelta(seconds=offset))
                    local_dt = local_dt.replace(tzinfo=local_tz)
                    modified = local_dt.isoformat()
                except Exception:
                    pass

            path = file.path_lower if hasattr(file, "path_lower") else file.get("path_lower", "")

            if name and path:
                backups.append({
                    "name": name,
                    "size": size,
                    "modified": modified,
                    "path": path
                })
        backups.sort(key=lambda x: x["name"], reverse=True)
        return backups
    except Exception:
        return []


async def delete_backup(dropbox_path: str) -> dict:
    dbx = await _get_dropbox_client()
    if not dbx:
        return {"status": "error", "message": "Dropbox не подключён"}

    try:
        dbx.files_delete_v2(dropbox_path)
        await log_sync("backup_delete", "success", f"Удалён бэкап: {dropbox_path}")
        return {"status": "success", "message": "Бэкап удалён"}
    except Exception as e:
        return {"status": "error", "message": str(e)}


async def restore_from_backup(dropbox_path: str) -> dict:
    dbx = await _get_dropbox_client()
    if not dbx:
        return {"status": "error", "message": "Dropbox не подключён"}

    local_tmp = "./backups/restore_tmp.zip"
    try:
        os.makedirs("./backups", exist_ok=True)

        result = dbx.files_download(dropbox_path)
        if hasattr(result, "content"):
            file_content = result.content
        else:
            _, response = result
            file_content = response.content

        with open(local_tmp, "wb") as f:
            f.write(file_content)

        with zipfile.ZipFile(local_tmp, 'r') as zipf:
            names = zipf.namelist()

            db_entry = None
            if "kinolog.db" in names:
                backup_db_path = f"./backups/restore_kinolog_{int(time.time())}.db"
                with open(backup_db_path, "wb") as f:
                    f.write(zipf.read("kinolog.db"))
                db_entry = backup_db_path

            if "covers/" in names or any(n.startswith("covers/") for n in names):
                for name in names:
                    if name.startswith("covers/") and name.endswith(".jpg"):
                        cover_data = zipf.read(name)
                        cover_filename = os.path.basename(name)
                        cover_dest = COVERS_DIR / cover_filename
                        cover_dest.parent.mkdir(parents=True, exist_ok=True)
                        with open(cover_dest, "wb") as f:
                            f.write(cover_data)

        if db_entry:
            import shutil
            shutil.copy2(db_entry, DATABASE_PATH)
            os.remove(db_entry)

        os.remove(local_tmp)

        await log_sync("restore", "success", f"Восстановлено из: {os.path.basename(dropbox_path)}")
        return {"status": "success", "message": "Данные восстановлены из бэкапа"}
    except Exception as e:
        if os.path.exists(local_tmp):
            os.remove(local_tmp)
        await log_sync("restore", "error", str(e))
        return {"status": "error", "message": str(e)}
