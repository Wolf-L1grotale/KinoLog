import sys
import os
import threading
import time


def start_server(port, app_path, db_path):
    os.environ["KINOLOG_PORT"] = str(port)
    os.environ["KINOLOG_APP_PATH"] = app_path
    os.environ["KINOLOG_DB_PATH"] = db_path
    os.environ["KINOLOG_BUNDLE_PATH"] = app_path
    os.chdir(app_path)

    sys.path.insert(0, app_path)

    from dotenv import load_dotenv
    env_path = os.path.join(app_path, "config", ".env")
    load_dotenv(env_path)

    try:
        import database as db
        db.DATABASE_PATH = db_path

        import tmdb
        import kinopoisk
        import kinorium
        import backup
        import dropbox_auth
        import images

        from fastapi import FastAPI, Request, Form, HTTPException, UploadFile, File, Query
        from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
        from fastapi.staticfiles import StaticFiles
        from fastapi.templating import Jinja2Templates
        from contextlib import asynccontextmanager

        def _resolve_path(subdir):
            bundle_path = os.environ.get("KINOLOG_BUNDLE_PATH")
            if bundle_path:
                return os.path.join(bundle_path, subdir)
            return subdir

        @asynccontextmanager
        async def lifespan(app: FastAPI):
            await db.init_db()
            try:
                import sync
                result = await sync.sync_on_startup(db_path)
                print(f"Sync result: {result}")
            except Exception as e:
                print(f"Sync error: {e}")
            yield

        app = FastAPI(title="KinoLog", lifespan=lifespan)

        static_dir = _resolve_path("static")
        if os.path.exists(static_dir):
            app.mount("/static", StaticFiles(directory=static_dir), name="static")

        covers_dir = os.path.join(os.environ.get("KINOLOG_APP_PATH", ""), "static", "covers")
        if not os.path.exists(covers_dir):
            os.makedirs(covers_dir, exist_ok=True)
        app.mount("/static/covers", StaticFiles(directory=covers_dir), name="covers")

        templates = Jinja2Templates(directory=_resolve_path("templates"))

        @app.get("/", response_class=HTMLResponse)
        async def index(request: Request, type: str = "", status: str = ""):
            titles = await db.get_all_titles()
            if type:
                titles = [t for t in titles if t["media_type"] == type]
            if status:
                titles = [t for t in titles if t["current_status"] == status]
            backup_info = await backup.get_backup_status()
            return templates.TemplateResponse("index.html", {
                "request": request,
                "titles": titles,
                "backup_info": backup_info
            })

        @app.get("/search", response_class=HTMLResponse)
        async def search_page(request: Request, q: str = "", type: str = "all"):
            results = []
            search_performed = False
            error_message = None
            search_errors = []
            if q:
                search_performed = True
                if q.startswith("http"):
                    extracted = tmdb.extract_tmdb_id_from_url(q)
                    if extracted:
                        tmdb_id, media_type = extracted
                        if media_type == "anime":
                            details = await tmdb.get_shikimori_details(tmdb_id)
                        elif media_type == "kinopoisk":
                            details = await kinopoisk.get_kinopoisk_details(tmdb_id)
                        elif media_type == "kinorium":
                            details = await kinorium.get_kinorium_details(tmdb_id)
                        else:
                            details = None
                        if details:
                            results = [details]
                        else:
                            results = await tmdb.search_titles_manual(q)
                else:
                    results = await tmdb.search_titles(q, type)
                    if not results:
                        results = await tmdb.search_titles_manual(q)
            return templates.TemplateResponse("search.html", {
                "request": request, "query": q, "results": results,
                "content_type": type, "api_status": {},
                "search_performed": search_performed,
                "error_message": error_message, "search_errors": search_errors
            })

        @app.get("/add/preview", response_class=HTMLResponse)
        async def add_preview(
            request: Request, tmdb_id: int = Query(...), title: str = Query(""),
            original_title: str = Query(""), media_type: str = Query("movie"),
            poster_path: str = Query(""), backdrop_path: str = Query(""),
            overview: str = Query(""), release_date: str = Query(""),
            vote_average: float = Query(0.0), total_seasons: int = Query(0),
            total_episodes: int = Query(0)
        ):
            existing = await db.get_title(tmdb_id)
            if existing:
                return RedirectResponse(url=f"/title/{tmdb_id}", status_code=303)
            title_data = {
                "tmdb_id": tmdb_id, "title": title, "original_title": original_title,
                "media_type": media_type, "poster_path": poster_path,
                "backdrop_path": backdrop_path, "overview": overview,
                "release_date": release_date, "vote_average": vote_average,
                "total_seasons": total_seasons, "total_episodes": total_episodes
            }
            return templates.TemplateResponse("add.html", {"request": request, "title": title_data})

        @app.post("/add")
        async def add_title(
            tmdb_id: int = Form(...), title: str = Form(...),
            original_title: str = Form(""), media_type: str = Form("movie"),
            poster_path: str = Form(""), backdrop_path: str = Form(""),
            overview: str = Form(""), release_date: str = Form(""),
            vote_average: float = Form(0.0), total_seasons: int = Form(0),
            total_episodes: int = Form(0), current_status: str = Form("watching"),
            current_season: int = Form(1), current_episode: int = Form(1),
            notes: str = Form("")
        ):
            existing = await db.get_title(tmdb_id)
            if existing:
                return RedirectResponse(url=f"/title/{tmdb_id}", status_code=303)
            local_images = await images.download_title_images(tmdb_id, poster_path, backdrop_path)
            await db.add_title(
                tmdb_id=tmdb_id, title=title, original_title=original_title,
                media_type=media_type, poster_path=poster_path, backdrop_path=backdrop_path,
                local_poster_path=local_images["poster"], local_backdrop_path=local_images["backdrop"],
                overview=overview, release_date=release_date, vote_average=vote_average,
                total_seasons=total_seasons, total_episodes=total_episodes
            )
            await db.update_title(
                tmdb_id=tmdb_id, current_status=current_status,
                current_season=current_season, current_episode=current_episode, notes=notes
            )
            return RedirectResponse(url=f"/title/{tmdb_id}", status_code=303)

        @app.get("/title/{tmdb_id}", response_class=HTMLResponse)
        async def title_page(request: Request, tmdb_id: int):
            title = await db.get_title(tmdb_id)
            if not title:
                raise HTTPException(status_code=404, detail="Title not found")
            return templates.TemplateResponse("title.html", {"request": request, "title": title})

        @app.post("/title/{tmdb_id}/update")
        async def update_title(
            tmdb_id: int, current_status: str = Form(...),
            current_season: int = Form(1), current_episode: int = Form(1),
            notes: str = Form("")
        ):
            await db.update_title(
                tmdb_id=tmdb_id, current_status=current_status,
                current_season=current_season, current_episode=current_episode, notes=notes
            )
            return RedirectResponse(url=f"/title/{tmdb_id}", status_code=303)

        @app.post("/title/{tmdb_id}/upload")
        async def upload_image(tmdb_id: int, image_type: str = Form(...), image: UploadFile = File(...)):
            import base64
            try:
                content = await image.read()
                local_path = images.save_uploaded_image(content, tmdb_id, image_type)
                field = "local_poster_path" if image_type == "poster" else "local_backdrop_path"
                await db.update_title(tmdb_id, **{field: local_path})
            except Exception:
                pass
            return RedirectResponse(url=f"/title/{tmdb_id}", status_code=303)

        @app.post("/title/{tmdb_id}/delete")
        async def delete_title(tmdb_id: int):
            images.delete_title_images(tmdb_id)
            await db.delete_title(tmdb_id)
            return RedirectResponse(url="/", status_code=303)

        @app.get("/api/stats")
        async def stats():
            titles = await db.get_all_titles()
            return JSONResponse(content={
                "total": len(titles),
                "watching": len([t for t in titles if t["current_status"] == "watching"]),
                "completed": len([t for t in titles if t["current_status"] == "completed"]),
                "planned": len([t for t in titles if t["current_status"] == "planned"]),
                "dropped": len([t for t in titles if t["current_status"] == "dropped"]),
                "movies": len([t for t in titles if t["media_type"] == "movie"]),
                "tv_shows": len([t for t in titles if t["media_type"] == "tv"]),
                "anime": len([t for t in titles if t["media_type"] == "anime"])
            })

        @app.get("/api/dropbox/status")
        async def dropbox_status():
            tokens = await db.get_dropbox_tokens()
            return JSONResponse(content={
                "connected": tokens is not None,
                "configured": dropbox_auth.is_configured(),
                "account_name": tokens.get("account_name", "") if tokens else None,
            })

        @app.get("/api/dropbox/auth")
        async def dropbox_auth_start():
            if not dropbox_auth.is_configured():
                return JSONResponse(status_code=400, content={"error": "DROPBOX_APP_KEY и DROPBOX_APP_SECRET не заданы в .env"})
            auth_url, state = dropbox_auth.get_auth_url()
            return JSONResponse(content={"auth_url": auth_url, "state": state})

        @app.get("/api/dropbox/callback")
        async def dropbox_auth_callback(code: str = "", state: str = ""):
            if not code or not state:
                return RedirectResponse(url="/?dropbox_error=missing_params", status_code=302)
            if not dropbox_auth.validate_state(state):
                return RedirectResponse(url="/?dropbox_error=invalid_state", status_code=302)
            try:
                token_data = dropbox_auth.exchange_code(code)
            except Exception:
                return RedirectResponse(url="/?dropbox_error=exchange_failed", status_code=302)
            access_token = token_data.get("access_token", "")
            refresh_token = token_data.get("refresh_token", "")
            expires_in = token_data.get("expires_in", 0)
            expires_at = time.time() + expires_in if expires_in else None
            account_name = ""
            try:
                dc = dropbox_auth.get_dropbox_client(access_token)
                account = dc.users_get_current_account()
                account_name = account.name.display_name
            except Exception:
                pass
            await db.save_dropbox_tokens(access_token, refresh_token, expires_at, account_name)
            try:
                import sync
                await sync.sync_after_connect(db_path)
            except Exception:
                pass
            return RedirectResponse(url="/?dropbox_connected=1", status_code=302)

        @app.post("/api/dropbox/disconnect")
        async def dropbox_disconnect():
            await db.delete_dropbox_tokens()
            return JSONResponse(content={"status": "disconnected"})

        @app.post("/api/backup")
        async def trigger_backup():
            result = await backup.backup_to_dropbox()
            return JSONResponse(content=result)

        @app.get("/api/backup/status")
        async def backup_status():
            status = await backup.get_backup_status()
            return JSONResponse(content=status)

        @app.get("/api/backups/list")
        async def list_backups():
            backups = await backup.list_dropbox_backups()
            return JSONResponse(content=backups)

        @app.post("/api/backups/restore")
        async def restore_backup(path: str = Form(...)):
            result = await backup.restore_from_backup(path)
            return JSONResponse(content=result)

        @app.post("/api/backups/delete")
        async def delete_backup(path: str = Form(...)):
            result = await backup.delete_backup(path)
            return JSONResponse(content=result)

        @app.get("/api/sync/status")
        async def sync_status():
            from database import get_sync_status as db_get_sync_status
            status = await db_get_sync_status()
            return JSONResponse(content=status)

        @app.post("/api/sync")
        async def trigger_sync():
            import sync
            result = await sync.force_sync(db_path)
            return JSONResponse(content=result)

        @app.post("/api/restart")
        async def restart_app():
            def restart():
                time.sleep(1)
                os._exit(0)
            threading.Thread(target=restart, daemon=True).start()
            return JSONResponse(content={"status": "restarting"})

        @app.get("/api/timezone")
        async def get_timezone():
            try:
                from timezone_utils import get_tz_offset, offset_to_string
                offset = get_tz_offset()
                return JSONResponse(content={
                    "offset_seconds": offset,
                    "display": offset_to_string(offset),
                    "auto": not os.path.exists(
                        os.path.join(_get_app_path(), "timezone_config.json")
                    )
                })
            except Exception as e:
                return JSONResponse(content={"error": str(e)})

        @app.post("/api/timezone")
        async def set_timezone(request: Request):
            try:
                data = await request.json()
                offset = data.get("offset_seconds")
                if offset is None:
                    return JSONResponse(content={"error": "offset_seconds required"})
                from timezone_utils import save_timezone_config, offset_to_string
                save_timezone_config(offset)
                return JSONResponse(content={
                    "status": "success",
                    "display": offset_to_string(offset)
                })
            except Exception as e:
                return JSONResponse(content={"error": str(e)})

        @app.get("/config", response_class=HTMLResponse)
        async def config_page(request: Request):
            env_path = os.path.join(app_path, "config", ".env")
            env_content = ""
            if os.path.exists(env_path):
                with open(env_path, "r", encoding="utf-8") as f:
                    env_content = f.read()
            return HTMLResponse(content=f"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>KinoLog - Конфигурация</title>
    <style>
        body {{ font-family: sans-serif; background: #1a1a1a; color: #fff; padding: 20px; }}
        h1 {{ color: #4CAF50; }}
        textarea {{ width: 100%; height: 200px; background: #2d2d2d; color: #fff; border: 1px solid #444; padding: 10px; font-family: monospace; font-size: 14px; box-sizing: border-box; }}
        .btn {{ background: #4CAF50; color: white; border: none; padding: 10px 20px; margin: 5px; cursor: pointer; border-radius: 4px; font-size: 14px; }}
        .btn:hover {{ background: #45a049; }}
        .btn-secondary {{ background: #555; }}
        .btn-secondary:hover {{ background: #666; }}
        .btn-danger {{ background: #f44336; }}
        .btn-danger:hover {{ background: #d32f2f; }}
        .info {{ background: #2d2d2d; padding: 15px; border-radius: 8px; margin: 10px 0; }}
        .path {{ color: #888; font-family: monospace; font-size: 12px; }}
        .success {{ color: #4CAF50; margin: 10px 0; }}
        .error {{ color: #f44336; margin: 10px 0; }}
        .buttons {{ margin: 15px 0; }}
    </style>
</head>
<body>
    <h1>KinoLog - Конфигурация</h1>
    <div class="info">
        <p><strong>Путь приложения:</strong></p>
        <p class="path">{app_path}</p>
        <p><strong>Путь БД:</strong></p>
        <p class="path">{db_path}</p>
    </div>
    <h3>Настройки (.env)</h3>
    <form id="config-form">
        <textarea id="env-content" name="env">{env_content}</textarea>
        <div class="buttons">
            <button type="submit" class="btn">Сохранить</button>
            <button type="button" class="btn btn-secondary" onclick="window.location.href='/'">Назад</button>
            <button type="button" class="btn btn-danger" onclick="restartApp()">Перезапустить</button>
        </div>
    </form>
    <div id="status"></div>

    <div class="info" style="margin-top:20px">
        <h3>Часовой пояс</h3>
        <p>Текущий: <strong id="tz-current">...</strong></p>
        <div style="margin:10px 0">
            <select id="tz-select" style="background:#2d2d2d;color:#fff;border:1px solid #444;padding:8px;border-radius:4px;font-size:14px;width:100%;-webkit-appearance:auto;appearance:auto">
            </select>
        </div>
        <div class="buttons">
            <button type="button" class="btn" onclick="saveTimezone()">Сохранить часовой пояс</button>
        </div>
        <div id="tz-status"></div>
    </div>

    <script>
        document.getElementById('config-form').addEventListener('submit', async (e) => {{
            e.preventDefault();
            const content = document.getElementById('env-content').value;
            try {{
                const resp = await fetch('/api/config/save', {{
                    method: 'POST',
                    headers: {{'Content-Type': 'application/json'}},
                    body: JSON.stringify({{ content: content }})
                }});
                const data = await resp.json();
                const status = document.getElementById('status');
                if (data.status === 'success') {{
                    status.innerHTML = '<p class="success">Настройки сохранены!</p>';
                }} else {{
                    let errMsg = data.message || 'Неизвестная ошибка';
                    if (data.detail) {{
                        errMsg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail);
                    }}
                    status.innerHTML = '<p class="error">Ошибка: ' + errMsg + '</p>';
                }}
            }} catch (err) {{
                document.getElementById('status').innerHTML = '<p class="error">Ошибка сохранения</p>';
            }}
        }});
        async function restartApp() {{
            try {{
                await fetch('/api/restart', {{ method: 'POST' }});
                document.getElementById('status').innerHTML = '<p class="success">Перезапуск...</p>';
            }} catch (err) {{
                document.getElementById('status').innerHTML = '<p class="error">Ошибка перезапуска</p>';
            }}
        }}

        const tzOptions = [
            ["UTC-12:00",-43200],["UTC-11:00",-39600],["UTC-10:00",-36000],
            ["UTC-09:00",-32400],["UTC-08:00",-28800],["UTC-07:00",-25200],
            ["UTC-06:00",-21600],["UTC-05:00",-18000],["UTC-04:00",-14400],
            ["UTC-03:00",-10800],["UTC-02:00",-7200],["UTC-01:00",-3600],
            ["UTC+00:00",0],["UTC+01:00",3600],["UTC+02:00",7200],
            ["UTC+03:00",10800],["UTC+04:00",14400],["UTC+05:00",18000],
            ["UTC+05:30",19800],["UTC+06:00",21600],["UTC+07:00",25200],
            ["UTC+08:00",28800],["UTC+09:00",32400],["UTC+10:00",36000],
            ["UTC+11:00",39600],["UTC+12:00",43200]
        ];

        async function loadTimezone() {{
            try {{
                const resp = await fetch('/api/timezone');
                const data = await resp.json();
                const sel = document.getElementById('tz-select');
                sel.innerHTML = '';
                for (const [label, offset] of tzOptions) {{
                    const opt = document.createElement('option');
                    opt.value = offset;
                    opt.textContent = label;
                    if (offset === data.offset_seconds) opt.selected = true;
                    sel.appendChild(opt);
                }}
                const autoLabel = data.auto ? ' (авто)' : '';
                document.getElementById('tz-current').textContent = data.display + autoLabel;
            }} catch(e) {{
                document.getElementById('tz-current').textContent = 'ошибка';
            }}
        }}

        async function saveTimezone() {{
            const offset = parseInt(document.getElementById('tz-select').value);
            const statusEl = document.getElementById('tz-status');
            try {{
                const resp = await fetch('/api/timezone', {{
                    method: 'POST',
                    headers: {{'Content-Type': 'application/json'}},
                    body: JSON.stringify({{ offset_seconds: offset }})
                }});
                const data = await resp.json();
                if (data.status === 'success') {{
                    statusEl.innerHTML = '<p class="success">Часовой пояс: ' + data.display + '</p>';
                    document.getElementById('tz-current').textContent = data.display;
                }} else {{
                    statusEl.innerHTML = '<p class="error">Ошибка: ' + (data.error || '') + '</p>';
                }}
            }} catch(e) {{
                statusEl.innerHTML = '<p class="error">Ошибка сохранения</p>';
            }}
        }}

        loadTimezone();
    </script>
</body>
</html>""")

        @app.post("/api/config/save")
        async def save_config(request: Request):
            try:
                data = await request.json()
                env_content = data.get("content", "")
                env_path = os.path.join(app_path, "config", ".env")
                os.makedirs(os.path.dirname(env_path), exist_ok=True)
                with open(env_path, "w", encoding="utf-8") as f:
                    f.write(env_content)
                return JSONResponse(content={"status": "success"})
            except Exception as e:
                return JSONResponse(content={"status": "error", "message": str(e)})

        def run_uvicorn():
            import uvicorn
            uvicorn.run(app, host="0.0.0.0", port=port)

        t = threading.Thread(target=run_uvicorn, daemon=True)
        t.start()
        time.sleep(1)

    except Exception as e:
        print(f"Server error: {e}")
        import traceback
        traceback.print_exc()
