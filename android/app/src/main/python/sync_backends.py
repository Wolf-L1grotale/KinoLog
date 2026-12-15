import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import httpx

import database as db
import dropbox_auth
from sync_config import load_sync_config

SYNC_FILE_NAME = "kinolog_sync.zip"
SYNC_PATH = f"/{SYNC_FILE_NAME}"


class CloudConflictError(Exception):
    pass


@dataclass
class RemoteMeta:
    rev: Optional[str] = None
    content_hash: Optional[str] = None
    server_modified: Optional[str] = None
    size: Optional[int] = None


class SyncBackend:
    provider_id = ""

    def is_configured(self) -> bool:
        return False

    def is_connected(self) -> bool:
        return self.is_configured()

    def account_label(self) -> Optional[str]:
        return None

    async def get_remote_meta(self) -> Optional[RemoteMeta]:
        raise NotImplementedError

    async def download(self) -> Optional[bytes]:
        raise NotImplementedError

    async def upload(self, zip_bytes: bytes, base_rev: Optional[str]) -> RemoteMeta:
        raise NotImplementedError

    async def delete_remote(self) -> bool:
        raise NotImplementedError


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class DropboxBackend(SyncBackend):
    provider_id = "dropbox"

    def __init__(self, dbx, account_name=None):
        self.dbx = dbx
        self._account_name = account_name

    @classmethod
    async def create(cls):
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

        return cls(dropbox_auth.get_dropbox_client(access_token), (tokens or {}).get("account_name"))

    def is_configured(self) -> bool:
        return dropbox_auth.is_configured()

    def is_connected(self) -> bool:
        return self.dbx is not None

    def account_label(self) -> Optional[str]:
        return self._account_name

    async def get_remote_meta(self) -> Optional[RemoteMeta]:
        meta = self.dbx.files_get_metadata(SYNC_PATH)
        if not meta:
            return None
        return RemoteMeta(
            rev=meta.get("rev"),
            content_hash=meta.get("content_hash"),
            server_modified=meta.get("server_modified"),
            size=meta.get("size"),
        )

    async def download(self) -> Optional[bytes]:
        result = self.dbx.files_download(SYNC_PATH)
        if result is None:
            return None
        return result.content

    async def upload(self, zip_bytes: bytes, base_rev: Optional[str]) -> RemoteMeta:
        mode = {" .tag".strip(): "update", "update": base_rev} if base_rev else "overwrite"
        try:
            meta = self.dbx.files_upload(zip_bytes, SYNC_PATH, mode=mode)
        except dropbox_auth.DropboxConflictError as e:
            raise CloudConflictError(str(e))
        return RemoteMeta(
            rev=meta.get("rev"),
            content_hash=meta.get("content_hash"),
            server_modified=meta.get("server_modified"),
            size=meta.get("size"),
        )

    async def delete_remote(self) -> bool:
        try:
            self.dbx.files_delete_v2(SYNC_PATH)
            return True
        except Exception:
            meta = self.dbx.files_get_metadata(SYNC_PATH)
            return meta is None


class WebDavBackend(SyncBackend):
    provider_id = "webdav"

    def __init__(self, app_path=None):
        self.app_path = app_path
        cfg = load_sync_config(app_path)
        self.url = (cfg.get("webdav_url") or "").strip().rstrip("/")
        self.username = cfg.get("webdav_username") or ""
        self.password = cfg.get("webdav_password") or ""

    def is_configured(self) -> bool:
        return bool(self.url)

    def account_label(self) -> Optional[str]:
        return self.url or None

    def _target_url(self) -> str:
        if self.url.lower().endswith(".zip"):
            return self.url
        return f"{self.url}/{SYNC_FILE_NAME}"

    def _auth(self):
        if self.username or self.password:
            return (self.username, self.password)
        return None

    def _etag(self, resp) -> Optional[str]:
        etag = resp.headers.get("ETag") or resp.headers.get("OC-ETag")
        return etag.strip('"').strip() if etag else None

    async def get_remote_meta(self) -> Optional[RemoteMeta]:
        url = self._target_url()
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
            resp = await client.head(url, auth=self._auth())
            if resp.status_code == 404:
                return None
            if resp.status_code in (405, 501):
                body = "<?xml version=\"1.0\"?><d:propfind xmlns:d=\"DAV:\"><d:prop><d:getetag/><d:getlastmodified/><d:getcontentlength/></d:prop></d:propfind>"
                resp2 = await client.request("PROPFIND", url, auth=self._auth(), headers={"Depth": "0"}, content=body)
                if resp2.status_code == 404:
                    return None
                if resp2.status_code not in (200, 207):
                    raise RuntimeError(f"WebDAV PROPFIND: HTTP {resp2.status_code}")
                xml = resp2.text
                import re
                def tag(name):
                    m = re.search(rf"<[^>]*{re.escape(name)}[^>]*>([^<]*)</", xml, re.IGNORECASE)
                    return m.group(1).strip().strip('"') if m else None
                return RemoteMeta(rev=tag("getetag"), server_modified=tag("getlastmodified"), size=int(tag("getcontentlength")) if tag("getcontentlength") else None)
            if resp.status_code in (401, 403):
                raise RuntimeError(f"WebDAV: доступ запрещён (HTTP {resp.status_code})")
            resp.raise_for_status()
            return RemoteMeta(
                rev=self._etag(resp),
                content_hash=resp.headers.get("OC-Checksum") or resp.headers.get("Content-MD5"),
                server_modified=resp.headers.get("Last-Modified"),
                size=int(resp.headers["Content-Length"]) if resp.headers.get("Content-Length") else None,
            )

    async def download(self) -> Optional[bytes]:
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
            resp = await client.get(self._target_url(), auth=self._auth())
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return resp.content

    async def upload(self, zip_bytes: bytes, base_rev: Optional[str]) -> RemoteMeta:
        headers = {"Content-Type": "application/zip"}
        if base_rev:
            headers["If-Match"] = f'"{base_rev}"'
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
            # best-effort ensure parent collection exists
            try:
                parent = self._target_url().rsplit("/", 1)[0]
                await client.request("MKCOL", parent, auth=self._auth())
            except Exception:
                pass
            resp = await client.put(self._target_url(), auth=self._auth(), headers=headers, content=zip_bytes)
            if resp.status_code == 412:
                raise CloudConflictError("Cloud copy changed during sync")
            if resp.status_code not in (200, 201, 204):
                resp.raise_for_status()
            etag = self._etag(resp)
            if not etag:
                meta = await self.get_remote_meta()
                etag = meta.rev if meta else f"sha256:{_sha256(zip_bytes)}"
            return RemoteMeta(rev=etag, content_hash=f"sha256:{_sha256(zip_bytes)}", server_modified=resp.headers.get("Last-Modified"), size=len(zip_bytes))

    async def delete_remote(self) -> bool:
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
            resp = await client.delete(self._target_url(), auth=self._auth())
            return resp.status_code in (200, 202, 204, 404)


class FolderBackend(SyncBackend):
    provider_id = "folder"

    def __init__(self, app_path=None):
        self.app_path = app_path
        cfg = load_sync_config(app_path)
        self.folder = (cfg.get("folder_path") or "").strip()

    def is_configured(self) -> bool:
        return bool(self.folder)

    def account_label(self) -> Optional[str]:
        return self.folder or None

    def _target(self) -> Path:
        base = Path(self.folder)
        return base if base.suffix.lower() == ".zip" else base / SYNC_FILE_NAME

    async def get_remote_meta(self) -> Optional[RemoteMeta]:
        p = self._target()
        if not p.exists():
            return None
        data = p.read_bytes()
        return RemoteMeta(
            rev=_sha256(data),
            content_hash=f"sha256:{_sha256(data)}",
            server_modified=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(p.stat().st_mtime)),
            size=len(data),
        )

    async def download(self) -> Optional[bytes]:
        p = self._target()
        return p.read_bytes() if p.exists() else None

    async def upload(self, zip_bytes: bytes, base_rev: Optional[str]) -> RemoteMeta:
        p = self._target()
        p.parent.mkdir(parents=True, exist_ok=True)
        if base_rev and p.exists():
            current = _sha256(p.read_bytes())
            if current != base_rev:
                raise CloudConflictError("Cloud copy changed during sync")
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_bytes(zip_bytes)
        os.replace(tmp, p)
        h = _sha256(zip_bytes)
        return RemoteMeta(rev=h, content_hash=f"sha256:{h}", server_modified=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), size=len(zip_bytes))

    async def delete_remote(self) -> bool:
        p = self._target()
        if p.exists():
            p.unlink()
        return True


async def get_backend(provider: str, app_path=None):
    if provider == "dropbox":
        return await DropboxBackend.create()
    if provider == "webdav":
        b = WebDavBackend(app_path)
        return b if b.is_configured() else None
    if provider == "folder":
        b = FolderBackend(app_path)
        return b if b.is_configured() else None
    return None


def provider_title(provider: str) -> str:
    return {
        "dropbox": "Dropbox",
        "webdav": "WebDAV",
        "folder": "Папка",
        "wifi": "Wi-Fi Sync",
    }.get(provider, provider)
