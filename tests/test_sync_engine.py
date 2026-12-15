"""Local integration tests for the Enpass-style sync engine.

A fake Dropbox keeps `rev`/`content_hash` and honours revision-conditioned
uploads, so the scenarios below exercise the real `sync.perform_sync` code
without network access.
"""

import asyncio
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aiosqlite

import database as db
import dropbox_auth
import sync


class FakeDropbox:
    def __init__(self):
        self.files = {}
        self.rev_counter = 0
        self.upload_count = 0

    def _next_rev(self):
        self.rev_counter += 1
        return f"rev{self.rev_counter:04d}"

    def files_upload(self, content, dropbox_path, mode="add"):
        existing = self.files.get(dropbox_path)
        if isinstance(mode, dict) and mode.get(".tag") == "update":
            if existing is None or existing["rev"] != mode.get("update"):
                raise dropbox_auth.DropboxConflictError()
        self.upload_count += 1
        meta = {
            "rev": self._next_rev(),
            "content_hash": hashlib.md5(content).hexdigest(),
            "server_modified": "2026-01-01T00:00:00Z",
        }
        self.files[dropbox_path] = {"content": content, **meta}
        return meta.copy()

    def files_get_metadata(self, dropbox_path):
        item = self.files.get(dropbox_path)
        if not item:
            return None
        return {k: item[k] for k in ("rev", "content_hash", "server_modified")}

    def files_download(self, dropbox_path):
        item = self.files.get(dropbox_path)
        return SimpleNamespace(content=item["content"]) if item else None

    def put_zip(self, content):
        return self.files_upload(content, sync.SYNC_PATH, mode="overwrite")

    @property
    def current_zip(self):
        item = self.files.get(sync.SYNC_PATH)
        return item["content"] if item else None


def file_md5(db_file):
    h = hashlib.md5()
    with open(db_file, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def make_zip_without_sync_info(db_file):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zipf:
        zipf.write(db_file, "kinolog.db")
        zipf.writestr("metadata.json", json.dumps({
            "timestamp": time.time(),
            "device_time": "2025-01-01T00:00:00.000",
            "db_hash": file_md5(db_file),
        }))
    return buf.getvalue()


async def read_rows(db_file):
    async with aiosqlite.connect(db_file) as conn:
        conn.row_factory = aiosqlite.Row
        cursor = await conn.execute("SELECT * FROM titles")
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]


async def make_cloud_zip(db_file, vault_id, include_sync_info=True):
    rows = await read_rows(db_file)
    checksum = sync.content_hash(rows)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zipf:
        zipf.write(db_file, "kinolog.db")
        metadata = {
            "timestamp": time.time(),
            "device_time": "2026-01-01T00:00:00.000",
            "db_hash": file_md5(db_file),
        }
        if include_sync_info:
            metadata["sync_info"] = {
                "vault_id": vault_id,
                "sync_type": "dropbox",
                "device_id": "phone",
                "last_modified_time": "2026-01-01T00:00:00.000",
                "last_modified_device": "phone",
                "last_modified_by_user": "",
                "checksum": checksum,
                "db_hash": metadata["db_hash"],
            }
        zipf.writestr("metadata.json", json.dumps(metadata))
    return buf.getvalue(), checksum


def extract_db(zip_bytes):
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zipf:
        return zipf.read("kinolog.db")


class SyncEngineTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old_app_path = os.environ.get("KINOLOG_APP_PATH")
        os.environ["KINOLOG_APP_PATH"] = self.tmp
        self.old_db_path = db.DATABASE_PATH
        db.DATABASE_PATH = os.path.join(self.tmp, "filmograf.db")
        os.makedirs(os.path.join(self.tmp, "static", "covers"), exist_ok=True)
        await db.init_db()
        self.fake = FakeDropbox()

        async def fake_client(db_path=None):
            return self.fake

        self.old_get_client = sync.get_dropbox_client
        sync.get_dropbox_client = fake_client
        sync._sync_lock = asyncio.Lock()

    async def asyncTearDown(self):
        sync.get_dropbox_client = self.old_get_client
        db.DATABASE_PATH = self.old_db_path
        if self.old_app_path is None:
            os.environ.pop("KINOLOG_APP_PATH", None)
        else:
            os.environ["KINOLOG_APP_PATH"] = self.old_app_path
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def add_title(self, tmdb_id=603, title="The Matrix"):
        await db.add_title(
            tmdb_id=tmdb_id, title=title, original_title=title,
            media_type="movie", poster_path="/p.jpg", backdrop_path="/b.jpg",
            overview="Neo", release_date="1999-03-31", vote_average=8.2,
            total_seasons=0, total_episodes=0, imdb_id="tt0133093",
        )

    async def copy_db(self, name="remote.db"):
        path = os.path.join(self.tmp, name)
        shutil.copy(db.DATABASE_PATH, path)
        return path

    async def test_empty_cloud_upload_then_up_to_date(self):
        await self.add_title()
        first = await sync.force_sync(db.DATABASE_PATH)
        self.assertEqual(first["action"], "uploaded")
        self.assertEqual(first["message"], "Данные загружены в облако")
        state = await db.get_sync_state()
        self.assertIsNotNone(state["remote_rev"])
        self.assertEqual(self.fake.upload_count, 1)
        info = sync.parse_sync_info(self.fake.current_zip)
        self.assertEqual(info["vault_id"], state["remote_id"])
        self.assertEqual(info["sync_type"], "dropbox")
        self.assertEqual(info["checksum"], await db.content_fingerprint())
        self.assertNotIn("revision", info)

        rev = state["remote_rev"]
        second = await sync.force_sync(db.DATABASE_PATH)
        self.assertEqual(second["action"], "up_to_date")
        self.assertEqual(second["message"], "Данные актуальны")
        self.assertEqual(self.fake.upload_count, 1)
        self.assertEqual((await db.get_sync_state())["remote_rev"], rev)

    async def test_local_change_uploads_and_bumps_rev(self):
        await self.add_title()
        await sync.force_sync(db.DATABASE_PATH)
        old_rev = self.fake.files[sync.SYNC_PATH]["rev"]

        await db.update_title(603, current_status="completed")
        result = await sync.force_sync(db.DATABASE_PATH)
        self.assertEqual(result["action"], "uploaded")
        self.assertEqual(result["message"], "Изменения загружены в облако")
        self.assertNotEqual(self.fake.files[sync.SYNC_PATH]["rev"], old_rev)
        self.assertEqual(self.fake.upload_count, 2)
        info = sync.parse_sync_info(self.fake.current_zip)
        self.assertEqual(info["revision"], old_rev)
        self.assertEqual(info["checksum"], await db.content_fingerprint())

    async def test_remote_only_change_is_downloaded_without_reupload(self):
        await self.add_title()
        await sync.force_sync(db.DATABASE_PATH)
        state = await db.get_sync_state()
        uploads_before = self.fake.upload_count

        remote_db = await self.copy_db()
        async with aiosqlite.connect(remote_db) as conn:
            await conn.execute(
                "UPDATE titles SET title = ?, hlc_time = ?, hlc_counter = ?, device_id = ? WHERE tmdb_id = 603",
                ("The Matrix (phone edit)", int(time.time() * 1000) + 5000, 0, "phone"),
            )
            await conn.commit()
        zip_bytes, _ = await make_cloud_zip(remote_db, state["remote_id"])
        self.fake.put_zip(zip_bytes)
        self.fake.upload_count = uploads_before

        result = await sync.force_sync(db.DATABASE_PATH)
        self.assertEqual(result["action"], "downloaded")
        self.assertEqual(result["message"], "Обновлено: 1")
        self.assertEqual((await db.get_title_any(603))["title"], "The Matrix (phone edit)")
        self.assertEqual(self.fake.upload_count, uploads_before)

    async def test_both_sides_changed_merge_and_single_upload(self):
        await self.add_title()
        await sync.force_sync(db.DATABASE_PATH)
        state = await db.get_sync_state()
        uploads_before = self.fake.upload_count

        await db.update_title(603, notes="local note")
        remote_db = await self.copy_db()
        async with aiosqlite.connect(remote_db) as conn:
            await conn.execute(
                "UPDATE titles SET title = ?, hlc_time = ?, hlc_counter = ?, device_id = ? WHERE tmdb_id = 603",
                ("Remote wins", int(time.time() * 1000) + 10000, 0, "phone"),
            )
            await conn.commit()
        zip_bytes, _ = await make_cloud_zip(remote_db, state["remote_id"])
        self.fake.put_zip(zip_bytes)
        self.fake.upload_count = uploads_before

        result = await sync.force_sync(db.DATABASE_PATH)
        self.assertEqual(result["action"], "synced")
        local = await db.get_title_any(603)
        self.assertEqual(local["title"], "Remote wins")
        self.assertEqual(local["notes"], "local note")
        self.assertEqual(self.fake.upload_count, uploads_before + 1)

    async def test_title_missing_from_old_cloud_zip_is_not_deleted(self):
        """Regression: absence in remote used to soft-delete the local title."""
        await self.add_title()
        await sync.force_sync(db.DATABASE_PATH)
        state = await db.get_sync_state()
        uploads_before = self.fake.upload_count

        remote_db = await self.copy_db("old_cloud.db")
        async with aiosqlite.connect(remote_db) as conn:
            await conn.execute("DELETE FROM titles WHERE tmdb_id = 603")
            await conn.commit()
        zip_bytes, _ = await make_cloud_zip(remote_db, state["remote_id"])
        self.fake.put_zip(zip_bytes)
        self.fake.upload_count = uploads_before

        result = await sync.force_sync(db.DATABASE_PATH)
        self.assertEqual(result["action"], "synced")
        local = await db.get_title_any(603)
        self.assertIsNotNone(local)
        self.assertIsNone(local["deleted_at"])
        self.assertEqual(self.fake.upload_count, uploads_before + 1)
        remote_rows = await read_rows_from_zip(self.fake.current_zip)
        self.assertEqual([r["tmdb_id"] for r in remote_rows], [603])

    async def test_tombstone_propagates_and_newer_remote_edit_resurrects(self):
        await self.add_title()
        await sync.force_sync(db.DATABASE_PATH)
        state = await db.get_sync_state()

        self.assertTrue(await db.delete_title(603))
        result = await sync.force_sync(db.DATABASE_PATH)
        self.assertEqual(result["action"], "uploaded")
        remote_rows = await read_rows_from_zip(self.fake.current_zip)
        self.assertIsNotNone(remote_rows[0]["deleted_at"])

        tombstone_hlc = remote_rows[0]["hlc_time"]
        remote_db = await self.copy_db("resurrect.db")
        async with aiosqlite.connect(remote_db) as conn:
            await conn.execute(
                """UPDATE titles SET deleted_at = NULL, title = ?, hlc_time = ?,
                          hlc_counter = ?, device_id = ? WHERE tmdb_id = 603""",
                ("Resurrected", tombstone_hlc + 1000, 0, "phone"),
            )
            await conn.commit()
        zip_bytes, _ = await make_cloud_zip(remote_db, state["remote_id"])
        self.fake.put_zip(zip_bytes)

        result = await sync.force_sync(db.DATABASE_PATH)
        self.assertEqual(result["action"], "downloaded")
        local = await db.get_title_any(603)
        self.assertIsNone(local["deleted_at"])
        self.assertEqual(local["title"], "Resurrected")

    async def test_foreign_vault_id_conflict_then_overwrite(self):
        await self.add_title()
        await sync.force_sync(db.DATABASE_PATH)
        state = await db.get_sync_state()
        local_vault = state["remote_id"]

        remote_db = await self.copy_db("foreign.db")
        async with aiosqlite.connect(remote_db) as conn:
            await conn.execute("UPDATE titles SET title = 'Foreign data' WHERE tmdb_id = 603")
            await conn.commit()
        zip_bytes, _ = await make_cloud_zip(remote_db, "foreign_vault")
        self.fake.put_zip(zip_bytes)

        before = await db.get_title_any(603)
        result = await sync.force_sync(db.DATABASE_PATH)
        self.assertEqual(result["action"], "conflict")
        self.assertIn("REMOTE ID NOT MATCHING", result["message"])
        self.assertEqual(await db.get_title_any(603), before)

        overwrite = await sync.overwrite_cloud(db.DATABASE_PATH)
        self.assertEqual(overwrite["action"], "uploaded")
        info = sync.parse_sync_info(self.fake.current_zip)
        self.assertEqual(info["vault_id"], local_vault)
        rows = await read_rows_from_zip(self.fake.current_zip)
        self.assertEqual(rows[0]["title"], "The Matrix")

    async def test_old_zip_without_sync_info_is_merged_and_adopted(self):
        await self.add_title()
        remote_db = await self.copy_db("old_format.db")
        self.fake.put_zip(make_zip_without_sync_info(remote_db))

        result = await sync.force_sync(db.DATABASE_PATH)
        self.assertEqual(result["action"], "synced")
        info = sync.parse_sync_info(self.fake.current_zip)
        self.assertTrue(info.get("vault_id"))
        self.assertTrue(info.get("checksum"))
        state = await db.get_sync_state()
        self.assertEqual(state["remote_id"], info["vault_id"])

        again = await sync.force_sync(db.DATABASE_PATH)
        self.assertEqual(again["action"], "up_to_date")


async def read_rows_from_zip(zip_bytes):
    tmp = tempfile.mkdtemp()
    try:
        path = os.path.join(tmp, "remote.db")
        with open(path, "wb") as f:
            f.write(extract_db(zip_bytes))
        return await read_rows(path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
