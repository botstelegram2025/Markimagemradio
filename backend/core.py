import os
import uuid
import base64
import hashlib
import logging
import asyncio
from collections import OrderedDict
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

import bcrypt
import jwt
import requests
from cryptography.fernet import Fernet
from fastapi import HTTPException, Request
from motor.motor_asyncio import AsyncIOMotorClient

client = AsyncIOMotorClient(os.environ["MONGO_URL"], tz_aware=True)
db = client[os.environ["DB_NAME"]]
logger = logging.getLogger("markimagem")
logging.basicConfig(level=logging.INFO)

APP_NAME = "markimagem-radio"
MAX_PLAYLIST_HOURS = 48
TZ = ZoneInfo("America/Sao_Paulo")
NOID = {"_id": 0}
JWT_SECRET = os.environ["JWT_SECRET"]
JWT_ALG = "HS256"

# Cookies usam configuração segura por padrão para produção HTTPS.
# Em desenvolvimento HTTP local, configure COOKIE_SECURE=false e COOKIE_SAMESITE=lax.
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "true").strip().lower() in ("1", "true", "yes", "on")
COOKIE_SAMESITE = os.environ.get("COOKIE_SAMESITE", "none").strip().lower()
if COOKIE_SAMESITE not in ("lax", "strict", "none"):
    raise RuntimeError("COOKIE_SAMESITE deve ser lax, strict ou none")
if COOKIE_SAMESITE == "none" and not COOKIE_SECURE:
    raise RuntimeError("COOKIE_SAMESITE=none exige COOKIE_SECURE=true")

ROLE_SUPER = "superadmin"
ROLE_OPER = "operador"
ROLE_CLIENT = "cliente"
STAFF = (ROLE_SUPER, ROLE_OPER)

AD_STATUSES = ["rascunho", "aguardando_aprovacao", "aprovado", "agendado", "em_veiculacao",
               "pausado", "expirado", "rejeitado", "arquivado"]
AD_PLAYABLE = ("aprovado", "agendado", "em_veiculacao")
SUB_STATUSES = ["teste", "ativa", "pagamento_pendente", "inadimplente", "cancelamento_solicitado",
                "cancelada", "encerrada"]


def now():
    return datetime.now(timezone.utc)


def now_iso():
    return now().isoformat()


def local_now():
    return datetime.now(TZ)


def today_str():
    return local_now().date().isoformat()


def new_id():
    return str(uuid.uuid4())


# ---------- auth ----------
def hash_password(p: str) -> str:
    return bcrypt.hashpw(p.encode(), bcrypt.gensalt()).decode()


def verify_password(p: str, h: str) -> bool:
    try:
        return bcrypt.checkpw(p.encode(), h.encode())
    except ValueError:
        return False


def make_token(user_id: str, kind: str, minutes: int) -> str:
    payload = {"sub": user_id, "type": kind, "exp": now() + timedelta(minutes=minutes)}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)


def set_auth_cookies(response, user_id: str):
    response.set_cookie("access_token", make_token(user_id, "access", 120), httponly=True,
                        secure=COOKIE_SECURE, samesite=COOKIE_SAMESITE, max_age=7200, path="/")
    response.set_cookie("refresh_token", make_token(user_id, "refresh", 60 * 24 * 7), httponly=True,
                        secure=COOKIE_SECURE, samesite=COOKIE_SAMESITE, max_age=604800, path="/")


def public_user(u: dict) -> dict:
    return {k: v for k, v in u.items() if k not in ("password_hash", "_id")}


async def get_current_user(request: Request) -> dict:
    token = request.cookies.get("access_token")
    auth = request.headers.get("Authorization", "")
    if not token and auth.startswith("Bearer "):
        token = auth[7:]
    if not token:
        raise HTTPException(401, "Não autenticado")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "Sessão expirada")
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Token inválido")
    if payload.get("type") != "access":
        raise HTTPException(401, "Token inválido")
    user = await db.users.find_one({"id": payload["sub"]}, NOID)
    if not user or not user.get("active", True):
        raise HTTPException(401, "Usuário inválido ou desativado")
    return public_user(user)


def require_roles(*roles):
    async def dep(request: Request):
        user = await get_current_user(request)
        if user["role"] not in roles:
            raise HTTPException(403, "Acesso negado para este perfil")
        return user
    return dep


async def client_business(user: dict) -> dict:
    if user["role"] != ROLE_CLIENT or not user.get("business_id"):
        raise HTTPException(403, "Disponível apenas para clientes assinantes")
    biz = await db.businesses.find_one({"id": user["business_id"]}, NOID)
    if not biz:
        raise HTTPException(404, "Estabelecimento não encontrado")
    return biz


# ---------- local object storage ----------
from pathlib import Path as _Path

LOCAL_STORAGE_DIR = _Path(os.environ.get(
    "LOCAL_STORAGE_DIR", "/opt/markimagemradio-novo/storage"
)).resolve()
_storage_ready = False
_cache: "OrderedDict[str, tuple]" = OrderedDict()
_CACHE_MAX = 15


def init_storage(force=False):
    global _storage_ready
    LOCAL_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    if not LOCAL_STORAGE_DIR.is_dir():
        raise RuntimeError("O caminho de armazenamento local não é uma pasta")
    _storage_ready = True
    return str(LOCAL_STORAGE_DIR)


def _local_path(path):
    candidate = (LOCAL_STORAGE_DIR / path).resolve()
    if candidate != LOCAL_STORAGE_DIR and LOCAL_STORAGE_DIR not in candidate.parents:
        raise ValueError("Caminho de arquivo inválido")
    return candidate


def _put(path, data, ct):
    target = _local_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_bytes(data)
    temp.replace(target)
    return {"path": path}


def _get(path):
    target = _local_path(path)
    data = target.read_bytes()
    return data, "application/octet-stream"


async def store_file(kind: str, data: bytes, content_type: str, ext: str, filename: str = "",
                     business_id=None, uploaded_by=None) -> dict:
    fid = new_id()
    owner = business_id or "platform"
    relative_path = f"{APP_NAME}/{kind}/{owner}/{fid}.{ext}"
    await asyncio.to_thread(_put, relative_path, data, content_type)
    doc = {"id": fid, "path": relative_path, "kind": kind, "business_id": business_id,
           "content_type": content_type, "size": len(data), "filename": filename,
           "sha1": hashlib.sha1(data).hexdigest(), "uploaded_by": uploaded_by,
           "is_deleted": False, "created_at": now_iso()}
    await db.files.insert_one(dict(doc))
    _cache_set(fid, (data, content_type))
    return doc


def _cache_set(k, v):
    _cache[k] = v
    _cache.move_to_end(k)
    while len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)


async def read_file(file_doc: dict):
    fid = file_doc["id"]
    if fid in _cache:
        _cache.move_to_end(fid)
        return _cache[fid]
    data, _ct = await asyncio.to_thread(_get, file_doc["path"])
    val = (data, file_doc.get("content_type") or _ct)
    _cache_set(fid, val)
    return val


async def delete_file_if_unreferenced(file_id: str, allowed_kinds=("ad_audio",)) -> dict:
    """Delete an allowed media file only when no surviving application record references it.

    Call after clearing the owning record's file reference. Shared files remain protected.
    The default remains ad_audio so existing callers retain their original safety boundary.
    """
    file_doc = await db.files.find_one({"id": file_id}, {"_id": 0})
    if not file_doc:
        return {"deleted": False, "reason": "missing_record"}

    if file_doc.get("kind") not in set(allowed_kinds):
        return {"deleted": False, "reason": "protected_kind"}

    references = {
        "ads": await db.ads.count_documents({"audio_file_id": file_id}),
        "generated_audio": await db.generated_audio.count_documents({"file_id": file_id}),
        "voice_recordings": await db.voice_recordings.count_documents({"file_id": file_id}),
        "tracks": await db.tracks.count_documents({
            "$or": [{"file_id": file_id}, {"cover_file_id": file_id}]
        }),
        "businesses": await db.businesses.count_documents({"logo_file_id": file_id}),
        "ad_versions": await db.ad_versions.count_documents({
            "$or": [
                {"before.audio_file_id": file_id},
                {"after.audio_file_id": file_id}
            ]
        }),
    }
    if any(references.values()):
        return {"deleted": False, "reason": "shared", "references": references}

    relative_path = file_doc.get("path")
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise ValueError(f"Arquivo {file_id} sem caminho válido")

    target = _local_path(relative_path)
    await asyncio.to_thread(target.unlink, missing_ok=True)

    deleted = await db.files.delete_one({"id": file_id, "path": relative_path})
    if not deleted.deleted_count:
        raise RuntimeError(f"Registro do arquivo {file_id} mudou durante a exclusão")

    _cache.pop(file_id, None)
    return {"deleted": True, "reason": "unreferenced"}


async def audit_local_storage(sample_limit: int = 20) -> dict:
    """Read-only audit of Mongo file records against the configured local storage."""
    result = {
        "storage_root": str(LOCAL_STORAGE_DIR),
        "storage_root_exists": LOCAL_STORAGE_DIR.is_dir(),
        "records_total": 0,
        "records_deleted": 0,
        "records_checked": 0,
        "files_present": 0,
        "files_missing": 0,
        "invalid_paths": 0,
        "size_mismatch": 0,
        "bytes_present": 0,
        "sample_missing": [],
        "sample_invalid": [],
        "sample_size_mismatch": [],
    }
    recorded_paths = set()

    async for doc in db.files.find({}, {"id": 1, "path": 1, "size": 1, "is_deleted": 1}):
        result["records_total"] += 1
        fid = doc.get("id")
        try:
            relative_path = doc.get("path")
            if not isinstance(relative_path, str) or not relative_path.strip():
                raise ValueError("Caminho ausente")
            target = _local_path(relative_path)
            recorded_paths.add(target)
        except (TypeError, ValueError, OSError) as exc:
            if not doc.get("is_deleted"):
                result["invalid_paths"] += 1
                if len(result["sample_invalid"]) < sample_limit:
                    result["sample_invalid"].append({"file_id": fid, "reason": str(exc)})
            if doc.get("is_deleted"):
                result["records_deleted"] += 1
            continue

        if doc.get("is_deleted"):
            result["records_deleted"] += 1
            continue

        result["records_checked"] += 1

        try:
            stat = target.stat()
            if not target.is_file():
                raise FileNotFoundError
        except (FileNotFoundError, NotADirectoryError, OSError):
            result["files_missing"] += 1
            if len(result["sample_missing"]) < sample_limit:
                result["sample_missing"].append({"file_id": fid})
            continue

        result["files_present"] += 1
        result["bytes_present"] += stat.st_size
        expected_size = doc.get("size")
        if expected_size is not None and int(expected_size) != stat.st_size:
            result["size_mismatch"] += 1
            if len(result["sample_size_mismatch"]) < sample_limit:
                result["sample_size_mismatch"].append({
                    "file_id": fid,
                    "expected_bytes": int(expected_size),
                    "actual_bytes": stat.st_size,
                })

    # Report files present on disk but not registered in Mongo. This is diagnostic
    # only: no files are moved or deleted by this audit.
    result["untracked_disk_files"] = 0
    result["sample_untracked_disk_files"] = []
    if LOCAL_STORAGE_DIR.is_dir():
        for disk_path in LOCAL_STORAGE_DIR.rglob("*"):
            if not disk_path.is_file():
                continue
            if disk_path.name.endswith(".tmp"):
                continue
            if disk_path.resolve() not in recorded_paths:
                result["untracked_disk_files"] += 1
                if len(result["sample_untracked_disk_files"]) < sample_limit:
                    result["sample_untracked_disk_files"].append(
                        str(disk_path.relative_to(LOCAL_STORAGE_DIR))
                    )

    result["ok"] = (
        result["storage_root_exists"]
        and result["files_missing"] == 0
        and result["invalid_paths"] == 0
        and result["size_mismatch"] == 0
    )
    return result


# ---------- settings (secrets encrypted at rest) ----------
_fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(JWT_SECRET.encode()).digest()))
SECRET_KEYS = ("mp_access_token", "mp_webhook_secret", "elevenlabs_api_key", "openai_api_key")
DEFAULT_SETTINGS = {
    "platform_name": "MarkImagem Rádio Web",
    "support_email": "markimagem2014@gmail.com",
    "support_phone": "",
    "mp_mode": "teste",
    "mp_access_token": "",
    "mp_public_key": "",
    "mp_webhook_secret": "",
    "elevenlabs_api_key": "",
    "openai_api_key": "",
    "elevenlabs_model": "eleven_multilingual_v2",
    "openai_tts_model": "tts-1-hd",
    "default_voice": "openai:onyx",
    "radio_clock_enabled": False,
    "radio_clock_voice": "",
    "radio_clock_sound": "classic",
    "radio_clock_volume": 25,
    "tts_monthly_char_limit_per_client": 20000,
    "grace_days": 5,
    "suspend_radio_when_overdue": True,
    "expiry_alert_days": 3,
    "email_enabled": False,
    "playlist_max_hours": MAX_PLAYLIST_HOURS,
}


async def get_settings(secrets=False) -> dict:
    doc = await db.system_settings.find_one({"key": "general"}, NOID) or {}
    s = {**DEFAULT_SETTINGS, **doc.get("values", {})}
    try:
        playlist_hours = float(s.get("playlist_max_hours", MAX_PLAYLIST_HOURS))
        if not 1 <= playlist_hours <= MAX_PLAYLIST_HOURS or not playlist_hours.is_integer():
            raise ValueError
        s["playlist_max_hours"] = int(playlist_hours)
    except (TypeError, ValueError, OverflowError):
        s["playlist_max_hours"] = MAX_PLAYLIST_HOURS
    for k in SECRET_KEYS:
        v = s.get(k) or ""
        if v:
            try:
                v = _fernet.decrypt(v.encode()).decode()
            except Exception:
                v = ""
        s[k] = v if secrets else (("••••" + v[-4:]) if v else "")
    return s


async def save_settings(patch: dict):
    doc = await db.system_settings.find_one({"key": "general"}, NOID) or {"values": {}}
    values = doc.get("values", {})
    for k, v in patch.items():
        if k not in DEFAULT_SETTINGS:
            continue
        if k == "playlist_max_hours":
            try:
                hours = float(v)
            except (TypeError, ValueError, OverflowError):
                raise HTTPException(400, "A duração da playlist deve ser um número inteiro entre 1 e 48 horas.")
            if not 1 <= hours <= MAX_PLAYLIST_HOURS or not hours.is_integer():
                raise HTTPException(400, "A duração máxima da playlist é de 48 horas.")
            v = int(hours)
        if k == "radio_clock_volume":
            try:
                v = int(v)
            except (TypeError, ValueError, OverflowError):
                raise HTTPException(400, "O volume do relógio deve ser um número entre 0 e 100.")
            if not 0 <= v <= 100:
                raise HTTPException(400, "O volume do relógio deve ser um número entre 0 e 100.")
        if k == "radio_clock_sound" and v not in ("classic", "none"):
            raise HTTPException(400, "Selecione um efeito sonoro válido para o relógio.")
        if k == "radio_clock_voice" and v and not str(v).startswith("profile:"):
            raise HTTPException(400, "O relógio falado deve utilizar uma voz clonada cadastrada.")
        if k in SECRET_KEYS:
            if v is None or str(v).startswith("••••"):
                continue
            values[k] = _fernet.encrypt(v.encode()).decode() if v else ""
        else:
            values[k] = v
    await db.system_settings.update_one({"key": "general"}, {"$set": {"values": values, "updated_at": now_iso()}},
                                        upsert=True)


# ---------- audit / notifications / errors ----------
async def audit(user, action: str, entity: str, entity_id=None, details=None, business_id=None):
    await db.audit_logs.insert_one({
        "id": new_id(), "user_id": (user or {}).get("id"), "user_email": (user or {}).get("email", "sistema"),
        "action": action, "entity": entity, "entity_id": entity_id, "details": details or {},
        "business_id": business_id, "created_at": now_iso()})


async def log_error(source: str, message: str, details=None, business_id=None):
    logger.error(f"[{source}] {message}")
    await db.error_logs.insert_one({"id": new_id(), "source": source, "message": message[:2000],
                                    "details": details or {}, "business_id": business_id,
                                    "created_at": now_iso()})


async def notify(title: str, message: str, business_id=None, role=None, user_id=None, link=None, kind="info"):
    q = {}
    if user_id:
        q = {"id": user_id}
    elif business_id:
        q = {"business_id": business_id}
    elif role:
        q = {"role": {"$in": list(role) if isinstance(role, (list, tuple)) else [role]}}
    users = await db.users.find(q, {"id": 1, "_id": 0}).to_list(500)
    docs = [{"id": new_id(), "user_id": u["id"], "business_id": business_id, "title": title, "message": message,
             "link": link, "kind": kind, "read": False, "created_at": now_iso()} for u in users]
    if docs:
        await db.notifications.insert_many(docs)


# ---------- subscriptions / ads helpers ----------
async def subscription_access(business_id: str):
    sub = await db.subscriptions.find_one({"business_id": business_id}, NOID, sort=[("created_at", -1)])
    if not sub:
        return False, None, "Nenhuma assinatura contratada"
    st = sub["status"]
    if st in ("teste", "ativa", "cancelamento_solicitado"):
        return True, sub, ""
    if st == "inadimplente":
        s = await get_settings()
        since = sub.get("overdue_since") or sub.get("updated_at") or now_iso()
        if not s["suspend_radio_when_overdue"] or \
                datetime.fromisoformat(since) + timedelta(days=int(s["grace_days"])) > now():
            return True, sub, "Pagamento em atraso — período de tolerância"
        return False, sub, "Assinatura suspensa por inadimplência"
    if st == "pagamento_pendente":
        return False, sub, "Aguardando confirmação do pagamento"
    return False, sub, "Assinatura inativa"


def ad_is_eligible(ad: dict, dt=None) -> bool:
    dt = dt or local_now()
    d = dt.date().isoformat()
    if ad.get("status") not in AD_PLAYABLE or not ad.get("audio_file_id"):
        return False
    if ad.get("start_date") and d < ad["start_date"]:
        return False
    if ad.get("end_date") and d > ad["end_date"]:
        return False
    days = ad.get("days") or []
    if days and dt.weekday() not in days:
        return False
    hs, he = ad.get("hour_start"), ad.get("hour_end")
    hm = dt.strftime("%H:%M")
    if hs and hm < hs:
        return False
    if he and hm > he:
        return False
    return True
