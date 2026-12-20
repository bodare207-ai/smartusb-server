import random
import uuid
import aiofiles
from pathlib import Path
from fastapi import (FastAPI, UploadFile, File, Form, WebSocket, WebSocketDisconnect,
                     HTTPException, Depends, Header, BackgroundTasks)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel
from database import SessionLocal, VideoItem, Device
from ws_manager import manager

app = FastAPI(title="Smart USB TV Server")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

STAGING = Path("./staging")
STAGING.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")

ALLOWED_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi"}
MAX_UPLOAD = 500 * 1024 * 1024  # 500 MB

# ---------- token config (6 digits, no 1, 2, or 3) ----------
TOKEN_ALPHABET = "0456789"
TOKEN_LENGTH = 6


def _generate_token():
    """Generate a unique 6-digit token using only digits 0, 4, 5, 6, 7, 8, 9."""
    db = SessionLocal()
    try:
        for _ in range(100):
            token = "".join(random.choice(TOKEN_ALPHABET) for _ in range(TOKEN_LENGTH))
            exists = db.query(Device).filter(Device.pairing_token == token).first()
            if not exists:
                return token
        raise HTTPException(500, "Could not generate a unique token")
    finally:
        db.close()


# ------------------------------------------------------------
# Auth
# ------------------------------------------------------------
def auth_device(authorization: str = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Missing bearer token")
    token = authorization[7:].strip()
    db = SessionLocal()
    d = db.query(Device).filter(Device.pairing_token == token).first()
    db.close()
    if not d:
        raise HTTPException(401, "Invalid token")
    return d


# ------------------------------------------------------------
# Models
# ------------------------------------------------------------
class PairRequest(BaseModel):
    name: str


class PairResponse(BaseModel):
    device_id: int
    token: str


class YoutubeAdd(BaseModel):
    url: str
    title: str = "YouTube Video"


class CommandRequest(BaseModel):
    device_id: int
    command: str
    payload: dict = {}


# ------------------------------------------------------------
# Root → dashboard
# ------------------------------------------------------------
@app.get("/")
def root():
    return RedirectResponse(url="/static/index.html")


# ------------------------------------------------------------
# Health + Whoami
# ------------------------------------------------------------
@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/v1/whoami")
def whoami(device = Depends(auth_device)):
    return {"device_id": device.id, "name": device.name}


# ------------------------------------------------------------
# Pair
# ------------------------------------------------------------
@app.post("/api/v1/pair", response_model=PairResponse)
def pair(req: PairRequest):
    token = _generate_token()
    db = SessionLocal()
    d = Device(name=req.name, pairing_token=token)
    db.add(d)
    db.commit()
    db.refresh(d)
    db.close()
    return PairResponse(device_id=d.id, token=token)


# ------------------------------------------------------------
# Upload helpers
# ------------------------------------------------------------
async def _save_upload(file: UploadFile, dest: Path):
    dest.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    async with aiofiles.open(dest, "wb") as f:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_UPLOAD:
                f.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(413, "File too large (max 500 MB)")
            await f.write(chunk)


# ------------------------------------------------------------
# Upload: normal (main folder on TV)
# ------------------------------------------------------------
@app.post("/api/v1/content/upload")
async def upload_local(file: UploadFile = File(...), title: str = Form(""),
                       device = Depends(auth_device)):
    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(400, f"Unsupported file type: {ext}")
    safe = Path(file.filename).name
    dest = STAGING / "any" / safe
    await _save_upload(file, dest)

    db = SessionLocal()
    v = VideoItem(title=title or safe, source_type="LOCAL",
                  server_staging_path=str(dest),
                  usb_relative_path="any/" + safe,
                  status="READY", order_index=999)
    db.add(v)
    db.commit()
    db.refresh(v)
    vid = v.id
    db.close()
    await manager.broadcast_manifest_update()
    return {"video_id": vid, "status": "READY", "source_type": "LOCAL"}


# ------------------------------------------------------------
# Upload: secret (TV vault folder)
# ------------------------------------------------------------
@app.post("/api/v1/content/secret/upload")
async def upload_secret(file: UploadFile = File(...), title: str = Form(""),
                        device = Depends(auth_device)):
    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(400, f"Unsupported file type: {ext}")
    safe = Path(file.filename).name
    dest = STAGING / "secret" / safe
    await _save_upload(file, dest)

    db = SessionLocal()
    v = VideoItem(title=title or safe, source_type="SECRET",
                  server_staging_path=str(dest),
                  usb_relative_path="files/" + safe,
                  status="READY", order_index=999)
    db.add(v)
    db.commit()
    db.refresh(v)
    vid = v.id
    db.close()
    await manager.broadcast_manifest_update()
    return {"video_id": vid, "status": "READY", "source_type": "SECRET"}


# ------------------------------------------------------------
# YouTube (mock — replace with a lawful downloader only for content you own)
# ------------------------------------------------------------
@app.post("/api/v1/content/youtube")
def add_youtube(item: YoutubeAdd, bg: BackgroundTasks, device = Depends(auth_device)):
    db = SessionLocal()
    v = VideoItem(title=item.title, source_type="YOUTUBE", source_url=item.url,
                  status="PENDING", order_index=999)
    db.add(v)
    db.commit()
    db.refresh(v)
    vid = v.id
    db.close()
    bg.add_task(_process_youtube, vid, item.url)
    return {"video_id": vid, "status": "PENDING"}


def _process_youtube(vid, url):
    db = SessionLocal()
    v = db.get(VideoItem, vid)
    if not v:
        db.close()
        return
    try:
        dest = STAGING / "youtube"
        dest.mkdir(parents=True, exist_ok=True)
        f = dest / ("video_" + uuid.uuid4().hex[:8] + ".mp4")
        f.write_bytes(b"")  # replace with real downloader
        v.server_staging_path = str(f)
        v.usb_relative_path = "youtube/" + f.name
        v.status = "READY"
    except Exception as e:
        v.status = "ERROR"
        v.error_message = str(e)
    db.commit()
    db.close()


# ------------------------------------------------------------
# Content library: list + delete
# ------------------------------------------------------------
@app.get("/api/v1/content")
def list_content(device = Depends(auth_device)):
    db = SessionLocal()
    items = db.query(VideoItem).order_by(VideoItem.id.desc()).all()
    db.close()
    return [{
        "id": v.id,
        "title": v.title,
        "sourceType": v.source_type,
        "status": v.status,
        "addedAt": str(v.added_at),
    } for v in items]


@app.delete("/api/v1/content/{video_id}")
async def delete_content(video_id: int, device = Depends(auth_device)):
    db = SessionLocal()
    v = db.get(VideoItem, video_id)
    if not v:
        db.close()
        raise HTTPException(404, "Video not found")
    if v.server_staging_path:
        try:
            Path(v.server_staging_path).unlink(missing_ok=True)
        except Exception:
            pass
    db.delete(v)
    db.commit()
    db.close()
    await manager.broadcast_manifest_update()
    return {"deleted": True}


# ------------------------------------------------------------
# Manifest (TV syncs from this)
# ------------------------------------------------------------
@app.get("/api/v1/sync/manifest")
def manifest(device_id: int = 0, device = Depends(auth_device)):
    db = SessionLocal()
    items = (db.query(VideoItem).filter(VideoItem.status == "READY")
             .order_by(VideoItem.order_index, VideoItem.id).all())
    db.close()
    out = []
    for v in items:
        fn = Path(v.usb_relative_path).name if v.usb_relative_path else ""
        out.append({
            "id": str(v.id),
            "title": v.title,
            "sourceType": v.source_type,
            "usbRelativePath": v.usb_relative_path or "",
            "fileName": fn,
            "durationMs": v.duration_ms,
            "status": v.status,
        })
    return out


# ------------------------------------------------------------
# File download
# ------------------------------------------------------------
@app.get("/api/v1/file/{video_id}")
def download_file(video_id: int, device = Depends(auth_device)):
    db = SessionLocal()
    v = db.get(VideoItem, video_id)
    db.close()
    if not v or not v.server_staging_path:
        raise HTTPException(404, "not staged")
    p = Path(v.server_staging_path)
    if not p.exists() or p.stat().st_size == 0:
        raise HTTPException(404, "missing or empty")
    return FileResponse(p, filename=p.name)


# ------------------------------------------------------------
# Remote control
# ------------------------------------------------------------
@app.post("/api/v1/command")
async def send_command(req: CommandRequest, device = Depends(auth_device)):
    await manager.send_command(req.device_id, {"command": req.command, **req.payload})
    return {"sent": True}


# ------------------------------------------------------------
# WebSocket for TV
# ------------------------------------------------------------
@app.websocket("/ws/tv")
async def tv_ws(ws: WebSocket, token: str):
    db = SessionLocal()
    d = db.query(Device).filter(Device.pairing_token == token).first()
    db.close()
    if not d:
        await ws.close(code=4003)
        return
    await manager.connect(d.id, ws)
    try:
        while True:
            await ws.receive_json()
    except WebSocketDisconnect:
        manager.disconnect(d.id)
