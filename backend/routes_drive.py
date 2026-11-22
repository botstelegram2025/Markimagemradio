import io
import json
import os
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from mutagen.mp3 import MP3
from mutagen.id3 import ID3

from core import db, new_id, now_iso, store_file, require_roles, ROLE_SUPER, audit, _fernet

router = APIRouter()
superadmin = require_roles(ROLE_SUPER)
MAX_MP3_BYTES = 30 * 1024 * 1024
DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]


def extract_folder_id(value):
    value = (value or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{10,}", value):
        return value
    match = re.search(r"/folders/([A-Za-z0-9_-]+)", value)
    if not match:
        raise HTTPException(400, "Informe um link válido de pasta do Google Drive.")
    return match.group(1)


def oauth_redirect_uri():
    frontend = os.environ.get("FRONTEND_URL", "").strip().rstrip("/")
    if not frontend:
        raise HTTPException(503, "URL pública do sistema não configurada.")
    return f"{frontend}/api/admin/music/drive/oauth/callback"


async def drive_oauth_settings():
    doc = await db.system_settings.find_one({"key": "general"}, {"_id": 0}) or {}
    values = doc.get("values", {})
    encrypted = values.get("google_oauth_client_secret") or ""
    try:
        client_secret = _fernet.decrypt(encrypted.encode()).decode() if encrypted else ""
    except Exception:
        client_secret = ""
    return (values.get("google_oauth_client_id") or "").strip(), client_secret


@router.get("/admin/music/drive/oauth/config")
async def get_drive_oauth_config(user=Depends(superadmin)):
    client_id, client_secret = await drive_oauth_settings()
    return {"client_id": client_id, "client_secret_set": bool(client_secret)}


@router.put("/admin/music/drive/oauth/config")
async def save_drive_oauth_config(body: dict, user=Depends(superadmin)):
    client_id = str(body.get("client_id") or "").strip()
    client_secret = str(body.get("client_secret") or "").strip()
    if client_id and not client_id.endswith(".apps.googleusercontent.com"):
        raise HTTPException(400, "Client ID do Google inválido.")
    doc = await db.system_settings.find_one({"key": "general"}, {"_id": 0}) or {"values": {}}
    values = doc.get("values", {})
    values["google_oauth_client_id"] = client_id
    if client_secret:
        values["google_oauth_client_secret"] = _fernet.encrypt(client_secret.encode()).decode()
    elif not client_id:
        values["google_oauth_client_secret"] = ""
    await db.system_settings.update_one({"key": "general"}, {"$set": {"values": values, "updated_at": now_iso()}}, upsert=True)
    await audit(user, "google_drive_oauth_config_update", "system_settings", "google_drive_oauth", {})
    return {"client_id": client_id, "client_secret_set": bool(values.get("google_oauth_client_secret"))}


async def drive_credentials():
    client_id, client_secret = await drive_oauth_settings()
    if not client_id or not client_secret:
        raise HTTPException(503, "Configure o Client ID e o Client Secret do Google nas Configurações.")
    connection = await db.radio_drive_oauth.find_one({"key": "global"}, {"_id": 0}) or {}
    token = connection.get("token_encrypted")
    if not token:
        raise HTTPException(503, "Conecte uma conta Google antes de acessar o Drive.")
    try:
        info = json.loads(_fernet.decrypt(token.encode()).decode())
        credentials = Credentials.from_authorized_user_info(info, scopes=DRIVE_SCOPES)
        if credentials.expired and credentials.refresh_token:
            credentials.refresh(GoogleRequest())
            await db.radio_drive_oauth.update_one(
                {"key": "global"}, {"$set": {"token_encrypted": _fernet.encrypt(credentials.to_json().encode()).decode(),
                "updated_at": now_iso()}}, upsert=True
            )
        if not credentials.valid:
            raise ValueError("Token OAuth inválido")
        return credentials
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "A autorização do Google expirou ou foi revogada. Conecte novamente.")


def drive_service(credentials=None):
    if credentials is None:
        raise RuntimeError("Credenciais Google ausentes")
    return build("drive", "v3", credentials=credentials, cache_discovery=False)


@router.get("/admin/music/drive/oauth/status")
async def drive_oauth_status(user=Depends(superadmin)):
    client_id, client_secret = await drive_oauth_settings()
    connection = await db.radio_drive_oauth.find_one({"key": "global"}, {"_id": 0}) or {}
    return {
        "configured": bool(client_id and client_secret),
        "connected": bool(connection.get("token_encrypted")),
        "email": connection.get("email") or "",
        "connected_at": connection.get("connected_at"),
    }


@router.get("/admin/music/drive/oauth/start")
async def drive_oauth_start(user=Depends(superadmin)):
    client_id, client_secret = await drive_oauth_settings()
    if not client_id or not client_secret:
        raise HTTPException(400, "Cadastre o Client ID e o Client Secret nas Configurações.")
    client_config = {"web": {
        "client_id": client_id, "client_secret": client_secret,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": [oauth_redirect_uri()],
    }}
    flow = Flow.from_client_config(client_config, scopes=DRIVE_SCOPES, redirect_uri=oauth_redirect_uri())
    authorization_url, state = flow.authorization_url(
        access_type="offline", include_granted_scopes="true", prompt="consent"
    )
    await db.radio_drive_oauth_states.insert_one({
        "state": state, "user_id": user["id"], "created_at": now_iso(),
    })
    return {"authorization_url": authorization_url}


@router.get("/admin/music/drive/oauth/callback")
async def drive_oauth_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    frontend = os.environ.get("FRONTEND_URL", "").strip().rstrip("/")
    if error:
        return RedirectResponse(f"{frontend}/admin/configuracoes?drive_oauth=denied")
    state_doc = await db.radio_drive_oauth_states.find_one({"state": state}, {"_id": 0})
    if not state_doc:
        raise HTTPException(400, "Estado OAuth inválido ou expirado. Inicie a conexão novamente.")
    try:
        created = datetime.fromisoformat(state_doc["created_at"].replace("Z", "+00:00"))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if (datetime.now(timezone.utc) - created).total_seconds() > 600:
            await db.radio_drive_oauth_states.delete_one({"state": state})
            raise HTTPException(400, "A autorização expirou. Inicie a conexão novamente.")
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, "Estado OAuth inválido. Inicie a conexão novamente.")
    await db.radio_drive_oauth_states.delete_one({"state": state})
    client_id, client_secret = await drive_oauth_settings()
    client_config = {"web": {
        "client_id": client_id,
        "client_secret": client_secret,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": [oauth_redirect_uri()],
    }}
    try:
        flow = Flow.from_client_config(client_config, scopes=DRIVE_SCOPES, state=state,
                                       redirect_uri=oauth_redirect_uri())
        flow.fetch_token(code=code)
        credentials = flow.credentials
        if not credentials.refresh_token:
            raise ValueError("Google não forneceu refresh token")
        import requests
        profile = requests.get("https://www.googleapis.com/oauth2/v2/userinfo",
                               headers={"Authorization": f"Bearer {credentials.token}"}, timeout=15)
        profile.raise_for_status()
        email = profile.json().get("email", "")
        await db.radio_drive_oauth.update_one({"key": "global"}, {"$set": {
            "key": "global", "email": email, "token_encrypted": encrypt_secret(credentials.to_json()),
            "connected_at": now_iso(), "updated_at": now_iso(),
        }}, upsert=True)
    except Exception:
        raise HTTPException(400, "Não foi possível concluir a autorização do Google. Verifique o OAuth e tente novamente.")
    return RedirectResponse(f"{frontend}/admin/configuracoes?drive_oauth=connected")


@router.post("/admin/music/drive/oauth/disconnect")
async def drive_oauth_disconnect(user=Depends(superadmin)):
    await db.radio_drive_oauth.delete_one({"key": "global"})
    await audit(user, "google_drive_disconnect", "google_drive_oauth", "global", {})
    return {"ok": True}


def list_children(service, parent_id):
    rows, token = [], None
    while True:
        response = service.files().list(
            q=f"'{parent_id}' in parents and trashed = false",
            pageSize=1000,
            pageToken=token,
            fields="nextPageToken,files(id,name,mimeType,size,mimeType,modifiedTime)",
            orderBy="folder,name",
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        ).execute()
        rows.extend(response.get("files", []))
        token = response.get("nextPageToken")
        if not token:
            return rows


def folder_tree(service, folder_id, depth=0, budget=None):
    budget = budget if budget is not None else [5000]
    if depth > 12 or budget[0] <= 0:
        return []
    result = []
    for item in list_children(service, folder_id):
        budget[0] -= 1
        if budget[0] < 0:
            break
        if item.get("mimeType") == "application/vnd.google-apps.folder":
            result.append({
                "id": item["id"], "name": item["name"], "type": "folder",
                "children": folder_tree(service, item["id"], depth + 1, budget),
            })
        elif item.get("name", "").lower().endswith(".mp3") or item.get("mimeType") == "audio/mpeg":
            result.append({
                "id": item["id"], "name": item["name"], "type": "audio",
                "size": int(item.get("size") or 0), "modified_time": item.get("modifiedTime"),
            })
    return result


def selected_folder_ids(tree, selected):
    found = set()
    def walk(nodes):
        for node in nodes:
            if node.get("type") == "folder":
                found.add(node["id"])
                walk(node.get("children") or [])
    walk(tree)
    unknown = set(selected) - found
    if unknown:
        raise HTTPException(400, "Uma ou mais pastas selecionadas não pertencem à pasta cadastrada.")
    return set(selected)


def collect_mp3s(service, folder_ids):
    files, visited = [], set()
    def walk(folder_id, depth=0):
        if depth > 12 or folder_id in visited:
            return
        visited.add(folder_id)
        for item in list_children(service, folder_id):
            if item.get("mimeType") == "application/vnd.google-apps.folder":
                walk(item["id"], depth + 1)
            elif item.get("name", "").lower().endswith(".mp3") or item.get("mimeType") == "audio/mpeg":
                if item["id"] not in {x["id"] for x in files}:
                    files.append(item)
    for folder_id in folder_ids:
        walk(folder_id)
    return files


def download_mp3(service, file_id):
    request = service.files().get_media(fileId=file_id, supportsAllDrives=True)
    buffer = io.BytesIO()
    downloader = MediaIoBaseDownload(buffer, request, chunksize=1024 * 1024)
    done = False
    while not done:
        _status, done = downloader.next_chunk()
        if buffer.tell() > MAX_MP3_BYTES:
            raise ValueError("Arquivo ultrapassa 30 MB")
    return buffer.getvalue()


@router.get("/admin/music/drive/tree")
async def get_drive_tree(business_id: str, user=Depends(superadmin)):
    config = await db.radio_music_sources.find_one({"business_id": business_id}, {"_id": 0}) or {}
    folder_id = config.get("root_folder_id")
    if not folder_id:
        raise HTTPException(404, "Cadastre primeiro o link da pasta do Google Drive.")
    service = drive_service(await drive_credentials())
    try:
        meta = service.files().get(fileId=folder_id, fields="id,name,mimeType", supportsAllDrives=True).execute()
        if meta.get("mimeType") != "application/vnd.google-apps.folder":
            raise HTTPException(400, "O link informado não corresponde a uma pasta.")
        return {"root": meta, "items": folder_tree(service, folder_id)}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(403, "Não foi possível acessar a pasta. Verifique o compartilhamento com a conta de serviço.")


@router.get("/admin/music/drive/config")
async def get_drive_config(business_id: str, user=Depends(superadmin)):
    config = await db.radio_music_sources.find_one({"business_id": business_id}, {"_id": 0}) or {}
    return {
        "business_id": business_id,
        "source": config.get("source", "vps"),
        "folder_url": config.get("folder_url", ""),
        "selected_folder_ids": config.get("selected_folder_ids", []),
        "track_count": len(config.get("track_ids") or []),
        "last_sync_at": config.get("last_sync_at"),
        "sync_error": config.get("sync_error"),
    }


@router.put("/admin/music/drive/config")
async def save_drive_config(body: dict, business_id: str, user=Depends(superadmin)):
    source = body.get("source", "vps")
    if source not in ("vps", "drive"):
        raise HTTPException(400, "Origem musical inválida.")
    current = await db.radio_music_sources.find_one({"business_id": business_id}, {"_id": 0}) or {}
    update = {"business_id": business_id, "source": source, "updated_at": now_iso()}
    if "folder_url" in body:
        folder_url = str(body.get("folder_url") or "").strip()
        folder_id = extract_folder_id(folder_url) if folder_url else ""
        update.update({"folder_url": folder_url, "root_folder_id": folder_id})
        if folder_id != current.get("root_folder_id"):
            update.update({"selected_folder_ids": [], "track_ids": []})
    if "selected_folder_ids" in body:
        selected = body.get("selected_folder_ids")
        if not isinstance(selected, list) or any(not isinstance(x, str) for x in selected):
            raise HTTPException(400, "Seleção de pastas inválida.")
        update["selected_folder_ids"] = list(dict.fromkeys(selected))
    await db.radio_music_sources.update_one(
        {"business_id": business_id}, {"$set": update}, upsert=True
    )
    await audit(user, "radio_music_source_update", "radio_music_source", business_id,
                {"source": source, "selected_folder_count": len(update.get("selected_folder_ids", current.get("selected_folder_ids", [])))})
    return await get_drive_config(business_id, user)


@router.post("/admin/music/drive/sync")
async def sync_drive_music(business_id: str, user=Depends(superadmin)):
    config = await db.radio_music_sources.find_one({"business_id": business_id}, {"_id": 0})
    if not config or not config.get("root_folder_id"):
        raise HTTPException(400, "Cadastre o link da pasta do Google Drive antes de sincronizar.")
    service = drive_service(await drive_credentials())
    try:
        tree = folder_tree(service, config["root_folder_id"])
        selected = selected_folder_ids(tree, config.get("selected_folder_ids") or [])
        if not selected:
            raise HTTPException(400, "Selecione ao menos uma pasta ou subpasta para a programação.")
        drive_files = collect_mp3s(service, selected)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(403, "Falha ao ler as pastas do Drive. Confira as permissões de compartilhamento.")

    existing = {t.get("drive_file_id"): t for t in await db.tracks.find(
        {"business_id": business_id, "source": "google_drive", "status": {"$ne": "excluida"}}, {"_id": 0}
    ).to_list(10000) if t.get("drive_file_id")}
    accepted, rejected, active_ids = 0, [], []
    for item in drive_files:
        try:
            size = int(item.get("size") or 0)
            if size > MAX_MP3_BYTES:
                raise ValueError("Arquivo ultrapassa 30 MB")
            data = download_mp3(service, item["id"])
            if len(data) > MAX_MP3_BYTES:
                raise ValueError("Arquivo ultrapassa 30 MB")
            audio = MP3(io.BytesIO(data))
            duration = round(float(audio.info.length), 2)
            if duration < 5:
                raise ValueError("Áudio muito curto ou inválido")
            old = existing.get(item["id"])
            if old and old.get("drive_modified_time") == item.get("modifiedTime"):
                active_ids.append(old["id"])
                continue
            stored = await store_file("music", data, "audio/mpeg", "mp3", item["name"],
                                      business_id=business_id, uploaded_by=user["id"])
            title = os.path.splitext(item["name"])[0]
            artist = "Google Drive"
            try:
                tags = ID3(io.BytesIO(data))
                if tags.get("TIT2") and tags.get("TIT2").text:
                    title = str(tags.get("TIT2").text[0])
                if tags.get("TPE1") and tags.get("TPE1").text:
                    artist = str(tags.get("TPE1").text[0])
            except Exception:
                pass
            track_id = new_id()
            await db.tracks.insert_one({
                "id": track_id, "business_id": business_id, "source": "google_drive",
                "drive_file_id": item["id"], "drive_modified_time": item.get("modifiedTime"),
                "title": title[:200], "artist": artist[:200], "genre": "Google Drive",
                "duration": duration, "file_id": stored["id"], "cover_file_id": None,
                "package_id": None, "sha1": stored["sha1"], "source_filename": item["name"],
                "status": "ativa", "play_count": 0, "global_completed_play_count": 0,
                "last_played_at": None, "created_by": user["id"], "created_at": now_iso(),
            })
            active_ids.append(track_id)
            accepted += 1
            if old:
                await db.tracks.update_one({"id": old["id"]}, {"$set": {"status": "excluida", "superseded_at": now_iso()}})
        except Exception as exc:
            rejected.append({"file": item.get("name"), "reason": str(exc)[:180]})
    selected_drive_ids = {x["id"] for x in drive_files}
    for old in existing.values():
        if old.get("drive_file_id") not in selected_drive_ids:
            await db.tracks.update_one({"id": old["id"]}, {"$set": {"status": "retirada", "removed_from_drive_at": now_iso()}})
    await db.radio_music_sources.update_one({"business_id": business_id}, {"$set": {
        "track_ids": active_ids, "last_sync_at": now_iso(), "sync_error": None,
        "updated_at": now_iso(),
    }})
    await audit(user, "radio_drive_music_sync", "radio_music_source", business_id,
                {"accepted": accepted, "rejected": len(rejected), "total": len(drive_files)})
    return {"ok": True, "total": len(drive_files), "new_or_updated": accepted,
            "available_tracks": len(active_ids), "rejected": rejected, "last_sync_at": now_iso()}



async def sync_due_drive_sources():
    """Sincroniza fontes Drive ativas no máximo uma vez por hora pelo cron existente."""
    configs = await db.radio_music_sources.find(
        {"source": "drive", "root_folder_id": {"$ne": ""}}, {"_id": 0}
    ).to_list(500)
    result = {"checked": 0, "synced": 0, "failed": 0}
    now_utc = datetime.now(timezone.utc)
    for config in configs:
        last = config.get("last_sync_at")
        if last:
            try:
                last_dt = datetime.fromisoformat(last.replace("Z", "+00:00"))
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                if (now_utc - last_dt).total_seconds() < 3600:
                    continue
            except (TypeError, ValueError):
                pass
        result["checked"] += 1
        try:
            await sync_drive_music(config["business_id"], {"id": "sistema"})
            result["synced"] += 1
        except Exception as exc:
            result["failed"] += 1
            await db.radio_music_sources.update_one(
                {"business_id": config["business_id"]},
                {"$set": {"sync_error": str(exc)[:300], "last_sync_attempt_at": now_iso()}}
            )
    return result
