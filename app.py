"""Local Flask web app for Threads Research Desk.

The web layer delegates all extraction to the tested M0 core. No login, cookies,
CAPTCHA bypass, private endpoints, or fabricated fallback data are used.
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request, send_file

from core.alignment import WordAlignmentService
from core.card_service import CardService
from core.cards import CardSpec
from core.errors import ScrapeError
from core.scraper import rank_posts, scrape_topic
from core.tts import DEFAULT_VOICE, MAX_TEXT_CHARS, VieNeuTTSService, prepare_local_clone_text
from core.voice_samples import prepare_voice_reference
from core.vieneu_cloud import VieNeuCloudTTSService
from core import viet_tat

ROOT = Path(__file__).resolve().parent
ALLOWED_COMMENT_COUNTS = set(range(3, 51, 3))
MAX_LINKS = 20
JOB_TTL_SECONDS = 6 * 60 * 60
DEFAULT_LOCAL_VOICE_ID = "adam-top-top-local-a"
DEFAULT_LOCAL_VOICE_NAME = "Adam Tốp Tốp – Local A"

DEFAULT_APP_SETTINGS = {
    "tts_provider": "local",
    "tts_voice": f"clone:{DEFAULT_LOCAL_VOICE_ID}",
    "tts_prosody_preset": "expressive",
    "video_title": "",
    "video_brand_text": "THREADS DESK",
    "video_scene_label_template": "{type} {current}/{total}",
    "video_frame_rate": 30,
    "video_quality": "balanced",
    "video_card_scale": 100,
    "video_card_x": 0,
    "video_card_y": 0,
    "video_card_radius": 16,
    "video_caption_size": 54,
    "video_caption_y": 220,
    "video_caption_opacity": 78,
    "video_show_scene_label": True,
    "cards_blur_default": True,
    "karaoke_auto_align": True,
    "editor_timeline_zoom": 100,
    "video_image_duration": 4,
}


def _sanitize_app_settings(data: Any) -> dict[str, Any]:
    """Whitelist and clamp persistent, non-secret UI settings."""
    source = data if isinstance(data, dict) else {}
    result = dict(DEFAULT_APP_SETTINGS)
    for key in ("tts_provider", "tts_voice", "video_title", "video_brand_text", "video_scene_label_template", "video_quality"):
        value = source.get(key)
        if isinstance(value, str):
            result[key] = value[: (100 if key in {"tts_voice", "video_title"} else 80 if key == "video_scene_label_template" else 40 if key == "video_brand_text" else 20)]
    if result["tts_provider"] not in {"cloud", "local"}:
        result["tts_provider"] = "cloud"
    if result["video_quality"] not in {"balanced", "high"}:
        result["video_quality"] = "balanced"
    result["tts_prosody_preset"] = str(source.get("tts_prosody_preset") or result["tts_prosody_preset"]).strip().lower()
    if result["tts_prosody_preset"] not in {"expressive", "natural"}:
        result["tts_prosody_preset"] = "expressive"
    bounds = {
        "video_frame_rate": (30, 60), "video_card_scale": (50, 120),
        "video_card_x": (-240, 240), "video_card_y": (-300, 300),
        "video_card_radius": (0, 64), "video_caption_size": (28, 76),
        "video_caption_y": (80, 460), "video_caption_opacity": (0, 100),
        "editor_timeline_zoom": (50, 200), "video_image_duration": (1, 20),
    }
    for key, (low, high) in bounds.items():
        try:
            result[key] = max(low, min(high, int(source.get(key, result[key]))))
        except (TypeError, ValueError, OverflowError):
            pass
    for key in ("video_show_scene_label", "cards_blur_default", "karaoke_auto_align"):
        if isinstance(source.get(key), bool):
            result[key] = source[key]
    return result


def _ensure_bundled_adam_voice_profile(voice_profiles_dir: str | Path) -> bool:
    """Install the approved Sample A reference without replacing user profiles."""
    profile_dir = Path(voice_profiles_dir).resolve()
    bundled_audio = ROOT / "assets" / "voices" / "adam_top_top_local_a.wav"
    if not bundled_audio.is_file():
        return False
    profile_dir.mkdir(parents=True, exist_ok=True)
    audio_name = "adam_top_top_local_a.wav"
    audio_path = profile_dir / audio_name
    if not audio_path.is_file():
        shutil.copy2(bundled_audio, audio_path)

    profiles_path = profile_dir / "profiles.json"
    try:
        payload = json.loads(profiles_path.read_text(encoding="utf-8"))
        profiles = payload.get("profiles", []) if isinstance(payload, dict) else []
    except FileNotFoundError:
        profiles = []
    except (OSError, ValueError, TypeError):
        # Preserve a damaged index for recovery instead of silently replacing it.
        backup_path = profiles_path.with_name("profiles.json.unreadable-backup")
        if not backup_path.exists():
            shutil.copy2(profiles_path, backup_path)
        return False
    if not isinstance(profiles, list):
        profiles = []
    if any(isinstance(item, dict) and item.get("id") == DEFAULT_LOCAL_VOICE_ID for item in profiles):
        return True

    profiles = [item for item in profiles if isinstance(item, dict)]
    profiles.append({
        "id": DEFAULT_LOCAL_VOICE_ID,
        "name": DEFAULT_LOCAL_VOICE_NAME,
        "filename": audio_name,
        "duration_seconds": 8.0,
        "source_duration_seconds": 8.0,
        "reference_start_seconds": 0.0,
        "speech_activity": 1.0,
        "denoise": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    temp_path = profiles_path.with_suffix(".json.tmp")
    temp_path.write_text(json.dumps({"version": 1, "profiles": profiles}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp_path, profiles_path)
    return True


def _read_app_settings(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        data = {}
    return _sanitize_app_settings(data)


def _write_app_settings(path: Path, settings: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(path.suffix + ".tmp")
    temp_path.write_text(json.dumps(_sanitize_app_settings(settings), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp_path, path)


def _write_local_api_key(env_path: Path, api_key: str) -> None:
    """Persist only the provider key in the local .env; never return or log it."""
    env_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        existing = env_path.read_text(encoding="utf-8-sig").splitlines() if env_path.is_file() else []
    except OSError:
        existing = []
    output: list[str] = []
    replaced = False
    for line in existing:
        if line.strip().startswith("VIENEU_API_KEY="):
            if not replaced:
                output.append(f"VIENEU_API_KEY={api_key}")
                replaced = True
        else:
            output.append(line)
    if not replaced:
        output.append(f"VIENEU_API_KEY={api_key}")
    temp_path = env_path.with_suffix(env_path.suffix + ".tmp")
    temp_path.write_text("\n".join(output).rstrip() + "\n", encoding="utf-8")
    try:
        os.chmod(temp_path, 0o600)
    except OSError:
        pass
    os.replace(temp_path, env_path)


def _is_local_request(remote_addr: str | None) -> bool:
    # Settings and credentials are only manageable from the local desktop app.
    if not remote_addr:
        return True  # Flask test client
    try:
        import ipaddress
        return ipaddress.ip_address(remote_addr).is_loopback
    except ValueError:
        return remote_addr == "localhost"


def _load_local_env(path: Path) -> None:
    """Load a simple local .env without overwriting variables set by Windows."""
    if not path.is_file():
        return
    try:
        for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            name = name.strip()
            value = value.strip().strip('"').strip("'")
            if name and name.replace("_", "").isalnum():
                os.environ.setdefault(name, value)
    except OSError:
        # Optional local credentials must never prevent the local app from starting.
        return


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _serialize_rank_result(result, requested_links: int, requested_comments: int) -> dict:
    ranked = []
    for item in result.ranked:
        ranked.append({
            "post": asdict(item.post),
            "comments": [asdict(comment) for comment in item.comments],
            "score": item.score,
            "returned_comments": len(item.comments),
        })
    best = ranked[0] if ranked else None
    return {
        "ranking": ranked,
        "best": best,
        "failed": [
            {"url": url, "code": error.code, "message": error.message}
            for url, error in result.failed
        ],
        "skipped": result.skipped,
        "requested_links": requested_links,
        "read_posts": len(ranked),
        "requested_comments": requested_comments,
        "returned_comments_best": len(best["comments"]) if best else 0,
        "source_replies_best": best["post"]["replies"] if best else 0,
        "score_formula": "likes + 3 × replies",
        "completed_at": _now(),
        "note": (
            "Số bình luận là số trả lời trực tiếp thực sự có trong HTML Threads tải được. "
            "Không đồng nghĩa đã lấy đủ tổng số trả lời hiển thị trên bài."
        ),
    }


def _serialize_search_result(hits: list, best_first: bool) -> dict:
    items = [asdict(hit) for hit in hits]
    if best_first and items:
        items.sort(key=lambda h: h["likes"] + 3 * h["replies"], reverse=True)
    return {
        "hits": items,
        "found": len(items),
        "best": items[0] if items else None,
        "score_formula": "likes + 3 × replies",
        "completed_at": _now(),
    }


class JobManager:
    """One-worker local queue: avoids opening many Chromium instances at once."""

    def __init__(self, rank_fn=rank_posts, search_fn=scrape_topic):
        self.rank_fn = rank_fn
        self.search_fn = search_fn
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="threads-scrape")
        self.lock = threading.RLock()
        self.jobs: dict[str, dict] = {}

    def _prune(self) -> None:
        cutoff = time.time() - JOB_TTL_SECONDS
        expired = [key for key, value in self.jobs.items() if value.get("created_epoch", 0) < cutoff]
        for key in expired:
            self.jobs.pop(key, None)
        # Keep a hard upper bound in case a local browser tab creates many jobs.
        if len(self.jobs) > 100:
            oldest = sorted(self.jobs, key=lambda key: self.jobs[key].get("created_epoch", 0))
            for key in oldest[:len(self.jobs) - 100]:
                self.jobs.pop(key, None)

    def submit_pick(self, links: list[str], max_comments: int, sort: str, min_likes: int, delay: float) -> str:
        return self._submit("pick", {
            "links": links, "max_comments": max_comments, "sort": sort,
            "min_likes": min_likes, "delay": delay,
        })

    def submit_search(self, keyword: str, min_interactions: int, best_first: bool) -> str:
        return self._submit("search", {
            "keyword": keyword, "min_interactions": min_interactions, "best_first": best_first,
        })

    def _submit(self, kind: str, payload: dict) -> str:
        job_id = secrets.token_urlsafe(12)
        job = {
            "id": job_id,
            "kind": kind,
            "status": "queued",
            "created_at": _now(),
            "created_epoch": time.time(),
            "progress": {"phase": "queued", "percent": 0, "completed": 0, "total": 0,
                         "current_url": "", "message": "Đang chờ đến lượt xử lý."},
            "result": None,
            "error": None,
        }
        with self.lock:
            self._prune()
            self.jobs[job_id] = job
        self.executor.submit(self._run, job_id, kind, payload)
        return job_id

    def _update(self, job_id: str, **changes) -> None:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is not None:
                job.update(changes)

    def _progress(self, job_id: str, progress: dict) -> None:
        self._update(job_id, progress=progress)

    def _run(self, job_id: str, kind: str, payload: dict) -> None:
        if kind == "search":
            self._update(job_id, status="running", progress={
                "phase": "searching", "completed": 0, "total": 1,
                "current_url": "", "message": "Đang mở tuyến tìm kiếm công khai của Threads."
            })
        else:
            self._update(job_id, status="running")
        try:
            if kind == "pick":
                result = self.rank_fn(
                    payload["links"], max_comments=payload["max_comments"],
                    sort=payload["sort"], min_likes=payload["min_likes"],
                    delay_s=payload["delay"], progress_callback=lambda p: self._progress(job_id, p),
                )
                serialized = _serialize_rank_result(result, len(payload["links"]), payload["max_comments"])
                status_message = (
                    f"Hoàn tất: đọc được {serialized['read_posts']}/{serialized['requested_links']} bài."
                    if serialized["read_posts"] else "Không đọc được bài nào trong danh sách."
                )
                progress = {
                    "phase": "done", "completed": len(payload["links"]),
                    "total": len(payload["links"]), "current_url": "", "message": status_message,
                }
            else:
                hits = self.search_fn(
                    payload["keyword"], min_interactions=payload["min_interactions"],
                )
                serialized = _serialize_search_result(hits, payload["best_first"])
                progress = {
                    "phase": "done", "completed": 1, "total": 1,
                    "current_url": "", "message": f"Tìm thấy {serialized['found']} bài.",
                }
            self._update(job_id, status="completed", progress=progress, result=serialized, error=None,
                         finished_at=_now())
        except ScrapeError as exc:
            self._update(job_id, status="failed", error={"code": exc.code, "message": exc.message},
                         progress={"phase": "failed", "completed": 0, "total": 0,
                                   "current_url": "", "message": exc.message}, finished_at=_now())
        except Exception as exc:  # noqa: BLE001 - surface a useful local diagnostic
            message = str(exc)
            if "Executable doesn't exist" in message or "playwright install" in message.lower():
                message = "Môi trường hiện tại chưa có Chromium của Playwright. Hãy khôi phục Chromium đã có; ứng dụng không tự tải/cài lại."
            elif "No module named 'playwright'" in message:
                message = "Môi trường hiện tại thiếu Playwright. Hãy dùng .venv sẵn có; launcher không cài thêm dependencies."
            self._update(job_id, status="failed", error={"code": "INTERNAL_ERROR", "message": message},
                         progress={"phase": "failed", "completed": 0, "total": 0,
                                   "current_url": "", "message": message}, finished_at=_now())

    def get(self, job_id: str) -> dict | None:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                return None
            return {k: v for k, v in job.items() if k != "created_epoch"}



def _read_local_api_keys(env_path: Path, fallback: str = "") -> list[str]:
    keys: list[str] = []
    try:
        for line in env_path.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith("VIENEU_API_KEYS="):
                raw = line.split("=", 1)[1].strip().strip('"\'')
                keys.extend(x.strip() for x in raw.split(",") if x.strip())
            elif line.startswith("VIENEU_API_KEY="):
                value = line.split("=", 1)[1].strip().strip('"\'')
                if value: keys.append(value)
    except OSError:
        pass
    if not keys and fallback: keys = [fallback.strip()]
    return list(dict.fromkeys(k for k in keys if k))


def _write_local_api_keys(env_path: Path, keys: list[str]) -> None:
    env_path.parent.mkdir(parents=True, exist_ok=True)
    try: lines = env_path.read_text(encoding="utf-8-sig").splitlines() if env_path.is_file() else []
    except OSError: lines = []
    lines = [line for line in lines if not line.startswith(("VIENEU_API_KEY=", "VIENEU_API_KEYS="))]
    if keys:
        lines.append(f"VIENEU_API_KEYS={','.join(keys)}")
        lines.append(f"VIENEU_API_KEY={keys[0]}")
    temp = env_path.with_suffix(env_path.suffix + ".tmp")
    temp.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    try: os.chmod(temp, 0o600)
    except OSError: pass
    os.replace(temp, env_path)


def _next_vieneu_key(app: Flask) -> str:
    keys = app.config.get("VIENEU_CLOUD_API_KEYS") or _read_local_api_keys(Path(app.config.get("ENV_FILE_PATH", ROOT / ".env")), app.config.get("VIENEU_CLOUD_API_KEY") or os.environ.get("VIENEU_API_KEY", ""))
    if not keys: return ""
    lock = app.extensions.setdefault("vieneu_key_rotation_lock", threading.Lock())
    with lock:
        index = app.extensions.get("vieneu_key_rotation_index", 0)
        app.extensions["vieneu_key_rotation_index"] = (index + 1) % len(keys)
    return keys[index % len(keys)]


def create_app(config: dict | None = None) -> Flask:
    _load_local_env(ROOT / ".env")
    app = Flask(__name__)
    app.config.update(
        JSON_SORT_KEYS=False,
        # Cho phép upload audio local để nhận diện Karaoke; route tự giới hạn 100 MB/file.
        MAX_CONTENT_LENGTH=512 * 1024 * 1024,
        RANK_POSTS_FN=rank_posts,
        SCRAPE_TOPIC_FN=scrape_topic,
        VIENEU_TTS_SERVICE=None,
        VIENEU_CLOUD_TTS_SERVICE=None,
        VIENEU_CLOUD_API_KEY=None,
        VIENEU_ENGINE_FACTORY=None,
        CARD_RENDERER=None,
        CARD_IMAGE_FETCHER=None,
        CARD_OUTPUT_DIR=ROOT / "research_data" / "generated_cards",
        WORD_ALIGNMENT_SERVICE=None,
        WORD_ALIGNMENT_MODEL_SIZE="small",
        ALIGNMENT_UPLOAD_DIR=ROOT / "research_data" / "alignment_uploads",
        VOICE_PROFILES_DIR=ROOT / "research_data" / "voice_profiles",
        ABBREVIATIONS_PATH=ROOT / "core" / "viet_tat.json",
        APP_SETTINGS_PATH=ROOT / "research_data" / "app_settings.json",
        ENV_FILE_PATH=ROOT / ".env",
    )
    if config:
        app.config.update(config)
    default_voice_dir = (ROOT / "research_data" / "voice_profiles").resolve()
    configured_voice_dir = Path(app.config["VOICE_PROFILES_DIR"]).resolve()
    bundled_voice_ready = False
    if not app.config.get("TESTING") and configured_voice_dir == default_voice_dir:
        bundled_voice_ready = _ensure_bundled_adam_voice_profile(configured_voice_dir)
    app_settings_path = Path(app.config["APP_SETTINGS_PATH"])
    app_settings = _read_app_settings(app_settings_path)
    # Migrate older installations that had no explicit voice choice to Sample A.
    # A previously selected custom/Cloud voice is left untouched.
    if bundled_voice_ready and not str(app_settings.get("tts_voice") or "").strip():
        app_settings["tts_provider"] = "local"
        app_settings["tts_voice"] = f"clone:{DEFAULT_LOCAL_VOICE_ID}"
        _write_app_settings(app_settings_path, app_settings)
    app.extensions["app_settings"] = app_settings
    manager = JobManager(app.config["RANK_POSTS_FN"], app.config["SCRAPE_TOPIC_FN"])
    tts_service = app.config.get("VIENEU_TTS_SERVICE") or VieNeuTTSService(
        ROOT / "research_data" / "generated_audio",
        engine_factory=app.config.get("VIENEU_ENGINE_FACTORY"),
        voice_profiles_dir=app.config.get("VOICE_PROFILES_DIR", ROOT / "research_data" / "voice_profiles"),
    )
    card_kwargs = {}
    if app.config.get("CARD_IMAGE_FETCHER"):
        card_kwargs["fetch_image"] = app.config["CARD_IMAGE_FETCHER"]
    if app.config.get("CARD_IMAGE_OCR"):
        card_kwargs["ocr_reader"] = app.config["CARD_IMAGE_OCR"]
    card_service = CardService(app.config["CARD_OUTPUT_DIR"], executor=manager.executor,
                               renderer=app.config.get("CARD_RENDERER"), **card_kwargs)
    app.extensions["job_manager"] = manager
    app.extensions["card_service"] = card_service
    app.extensions["vieneu_tts"] = tts_service
    cloud_tts_service = app.config.get("VIENEU_CLOUD_TTS_SERVICE") or VieNeuCloudTTSService(
        ROOT / "research_data" / "generated_audio",
        key_provider=lambda: _next_vieneu_key(app),
    )
    app.extensions["vieneu_cloud_tts"] = cloud_tts_service
    alignment_service = app.config.get("WORD_ALIGNMENT_SERVICE") or WordAlignmentService(
        ROOT / "research_data" / "whisper_models",
        model_size=app.config.get("WORD_ALIGNMENT_MODEL_SIZE", "small"),
    )
    app.extensions["word_alignment"] = alignment_service

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.after_request
    def prevent_stale_local_ui(response):
        # Local installs are frequently updated in-place. Do not let the browser keep an old
        # app.js that has UI controls absent from the currently served HTML.
        if request.path == '/' or request.path.startswith('/static/'):
            response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
            response.headers['Pragma'] = 'no-cache'
            response.headers['Expires'] = '0'
        return response

    @app.errorhandler(413)
    def request_too_large(_error):
        return jsonify({"error": {"code": "UPLOAD_TOO_LARGE", "message": "File upload vượt quá giới hạn cho phép (tối đa 100 MB cho file giọng đọc)."}}), 413

    @app.get("/health")
    def health():
        return jsonify({"ok": True, "app": "threads-research-desk", "milestone": "M2 + VieNeu Auto TTS + Karaoke"})

    @app.get("/api/status")
    def api_status():
        return jsonify({
            "milestone": "M2 + VieNeu Auto TTS + Karaoke",
            "ui_ready": True,
            "ui_scraping_enabled": True,
            "m0_core_ready": True,
            "max_links": MAX_LINKS,
            "comment_choices": sorted(ALLOWED_COMMENT_COUNTS),
            "login_required": False,
            "topic_search": {
                "status": "best_effort_public_route",
                "detail": "Tìm kiếm không đăng nhập đã từng trả LOGIN_WALL trong lần kiểm thử M0; endpoint sẽ báo đúng trạng thái hiện tại.",
            },
            "pick": {"status": "available", "max_links": MAX_LINKS},
            "tts": tts_service.status(),
            "word_alignment": {"available": True, "engine": "faster-whisper", "model": app.config.get("WORD_ALIGNMENT_MODEL_SIZE", "small")},
        })

    @app.get("/api/tts/status")
    def tts_status():
        return jsonify(tts_service.status())

    @app.get("/api/tts/local-voices")
    def list_local_voice_profiles():
        if not _is_local_request(request.remote_addr):
            return jsonify({"error": {"code": "LOCAL_ONLY", "message": "Hồ sơ giọng chỉ được truy cập từ máy đang chạy ứng dụng."}}), 403
        return jsonify({"voices": tts_service.list_voice_profiles(), "mode": "local-cloning"})

    @app.post("/api/tts/local-voices")
    def upload_local_voice_profile():
        """Store an authorized voice reference locally, trimming long samples to a clean 8-second excerpt."""
        if not _is_local_request(request.remote_addr):
            return jsonify({"error": {"code": "LOCAL_ONLY", "message": "Chỉ cho phép thêm mẫu giọng từ máy đang chạy ứng dụng."}}), 403
        name = str(request.form.get("name") or "").strip()
        upload = request.files.get("audio")
        if not name:
            return jsonify({"error": {"code": "VOICE_NAME_REQUIRED", "message": "Nhập tên hồ sơ giọng."}}), 400
        if upload is None or not upload.filename:
            return jsonify({"error": {"code": "VOICE_SAMPLE_REQUIRED", "message": "Chọn file mẫu giọng trước."}}), 400
        suffix = Path(upload.filename).suffix.lower()
        supported_suffixes = {".wav", ".flac", ".ogg", ".mp3", ".m4a", ".aac", ".webm"}
        if suffix not in supported_suffixes:
            return jsonify({"error": {"code": "UNSUPPORTED_VOICE_SAMPLE", "message": "Định dạng hỗ trợ: WAV, FLAC, OGG, MP3, M4A, AAC hoặc WEBM."}}), 400

        profile_dir = Path(app.config["VOICE_PROFILES_DIR"]).resolve()
        profile_dir.mkdir(parents=True, exist_ok=True)
        token = secrets.token_hex(12)
        upload_path = profile_dir / f"upload-{token}{suffix}"
        sample_path = profile_dir / f"reference-{token}.wav"
        try:
            upload.save(upload_path)
            if not upload_path.is_file() or upload_path.stat().st_size <= 0:
                raise ValueError("File mẫu giọng trống hoặc tải lên chưa hoàn tất.")
            if upload_path.stat().st_size > 100 * 1024 * 1024:
                raise ValueError("File mẫu giọng tối đa 100 MB.")
            reference = prepare_voice_reference(upload_path, sample_path, return_details=True)
            upload_path.unlink(missing_ok=True)
            # A VieNeu-generated reference is already clean. Denoising it again
            # can alter subtle timbre/formants, so allow the uploader to opt out.
            denoise_reference = str(request.form.get("denoise", "true")).strip().casefold() not in {"0", "false", "off", "no"}
            profile = tts_service.add_voice_profile(
                name, sample_path, reference["reference_duration_seconds"],
                denoise=denoise_reference,
                source_duration_seconds=reference["source_duration_seconds"],
                reference_start_seconds=reference["reference_start_seconds"],
                speech_activity=reference["speech_activity"],
            )
            denoise_note = "Có khử nhiễu mẫu" if denoise_reference else "Giữ nguyên âm sắc mẫu sạch (không khử nhiễu)"
            return jsonify({
                "ok": True, "voice": profile,
                "message": (
                    f"Đã lưu mẫu giọng '{profile['name']}' ({reference['reference_duration_seconds']:.1f} giây). "
                    + (f"Đã tự chọn đoạn nói rõ nhất tại {reference['reference_start_seconds']:.1f}s từ file {reference['source_duration_seconds']:.1f} giây. " if reference["source_duration_seconds"] > 8.0 else "")
                    + f"{denoise_note}. Mẫu được xử lý hoàn toàn trên máy này."
                ),
                **reference,
                "denoise": denoise_reference,
            }), 201
        except ValueError as exc:
            upload_path.unlink(missing_ok=True)
            sample_path.unlink(missing_ok=True)
            return jsonify({"error": {"code": "INVALID_VOICE_SAMPLE", "message": str(exc)}}), 400
        except Exception as exc:
            upload_path.unlink(missing_ok=True)
            sample_path.unlink(missing_ok=True)
            return jsonify({"error": {"code": "VOICE_PROFILE_SAVE_FAILED", "message": str(exc) or "Không lưu được hồ sơ giọng."}}), 500

    @app.get("/api/tts/local-voices/<profile_id>/audio")
    def preview_local_voice_sample(profile_id: str):
        if not _is_local_request(request.remote_addr):
            return jsonify({"error": {"code": "LOCAL_ONLY", "message": "Mẫu giọng chỉ được phát trên máy đang chạy ứng dụng."}}), 403
        path = tts_service.voice_profile_audio_path(profile_id)
        if path is None:
            return jsonify({"error": {"code": "VOICE_PROFILE_NOT_FOUND", "message": "Không tìm thấy mẫu giọng."}}), 404
        return send_file(path, mimetype="audio/wav" if path.suffix.lower() == ".wav" else None, conditional=True)

    @app.delete("/api/tts/local-voices/<profile_id>")
    def delete_local_voice_profile(profile_id: str):
        if not _is_local_request(request.remote_addr):
            return jsonify({"error": {"code": "LOCAL_ONLY", "message": "Chỉ cho phép xóa hồ sơ giọng từ máy đang chạy ứng dụng."}}), 403
        if not tts_service.remove_voice_profile(profile_id):
            return jsonify({"error": {"code": "VOICE_PROFILE_NOT_FOUND", "message": "Không tìm thấy hồ sơ giọng cần xóa."}}), 404
        settings_path = Path(app.config["APP_SETTINGS_PATH"])
        settings = _read_app_settings(settings_path)
        if settings.get("tts_voice") == f"clone:{profile_id}":
            settings["tts_voice"] = ""
            _write_app_settings(settings_path, settings)
            app.extensions["app_settings"] = settings
        return jsonify({"ok": True, "message": "Đã xóa hồ sơ giọng cục bộ."})

    @app.post("/api/video/convert-mp4")
    def convert_video_to_mp4():
        if not _is_local_request(request.remote_addr):
            return jsonify({"error": {"code": "LOCAL_ONLY", "message": "Chỉ cho phép chuyển video trên máy đang chạy ứng dụng."}}), 403
        upload = request.files.get("file")
        if not upload:
            return jsonify({"error": {"code": "MISSING_FILE", "message": "Chưa nhận được video WebM để chuyển đổi."}}), 400
        try:
            try:
                import imageio_ffmpeg
                ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
            except Exception:
                ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                return jsonify({"error": {"code": "FFMPEG_NOT_FOUND", "message": "Chưa có FFmpeg. Hãy chạy lại CAI_DAT_VA_CHAY.bat để cài gói imageio-ffmpeg."}}), 503
            fps_raw = request.form.get("fps", "30")
            try:
                fps = int(fps_raw)
            except (TypeError, ValueError):
                fps = 30
            if fps not in {24, 30, 60}:
                fps = 30
            target_duration = None
            duration_raw = request.form.get("duration")
            if duration_raw not in (None, ""):
                try:
                    target_duration = float(duration_raw)
                except (TypeError, ValueError):
                    return jsonify({"error": {"code": "INVALID_TARGET_DURATION", "message": "Thời lượng timeline gửi sang FFmpeg không hợp lệ."}}), 400
                if not math.isfinite(target_duration) or target_duration <= 0 or target_duration > 4 * 60 * 60:
                    return jsonify({"error": {"code": "INVALID_TARGET_DURATION", "message": "Thời lượng video phải lớn hơn 0 và không vượt quá 4 giờ."}}), 400

            def media_duration(path: Path) -> float | None:
                probe = subprocess.run(
                    [ffmpeg, "-hide_banner", "-i", str(path)],
                    capture_output=True, text=True, timeout=90, check=False,
                )
                match = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", probe.stderr or "")
                if not match:
                    return None
                hours, minutes, seconds = match.groups()
                return int(hours) * 3600 + int(minutes) * 60 + float(seconds)

            with tempfile.TemporaryDirectory(prefix="threadsdesk-mp4-") as temp_dir:
                source = Path(temp_dir) / "source.webm"
                target = Path(temp_dir) / "output.mp4"
                upload.save(source)
                if not source.stat().st_size:
                    return jsonify({"error": {"code": "EMPTY_VIDEO", "message": "File video tải lên đang rỗng."}}), 400
                source_duration = media_duration(source)
                if target_duration and source_duration and source_duration < target_duration - max(0.15, 2 / fps):
                    return jsonify({"error": {"code": "MP4_SOURCE_SHORT", "message": f"Bản xem trước nguồn chỉ dài {source_duration:.2f}s, ngắn hơn mốc cần xuất {target_duration:.2f}s. Đã dừng để không cắt mất nội dung."}}), 422
                # Preserve the relative presentation timestamps of the two input
                # streams. Never apply STARTPTS independently to audio and video:
                # WebM may legitimately start one track later than the other.
                # -copyts/-start_at_zero apply one common origin to the whole file.
                # async=1 is intentionally avoided because it can stretch/compress
                # audio to chase timestamps and introduce drift during transcoding.
                video_filter = f"fps={fps}:round=near,format=yuv420p"
                audio_filter = "aresample=48000:async=0"
                command = [
                    ffmpeg, "-y", "-hide_banner", "-copyts", "-start_at_zero",
                    "-i", str(source),
                    "-map", "0:v:0", "-map", "0:a:0?",
                    "-vf", video_filter,
                    "-af", audio_filter,
                ]
                if target_duration:
                    # -t trims the muxed output against one common zero point.
                    # Do not trim/zero each filtered stream independently.
                    command.extend(["-t", f"{target_duration:.6f}"])
                command.extend([
                    # Faster encode while preserving the previous CRF quality target.
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                    "-movflags", "+faststart", str(target),
                ])
                result = subprocess.run(command, capture_output=True, text=True, timeout=1200, check=False)
                if result.returncode != 0 or not target.is_file() or not target.stat().st_size:
                    detail = (result.stderr or "FFmpeg không tạo được MP4.")[-1200:]
                    return jsonify({"error": {"code": "MP4_CONVERSION_FAILED", "message": detail}}), 500

                output_duration = media_duration(target)

                def first_stream_pts(path: Path, media: str) -> float | None:
                    """Read first decoded presentation timestamp without rebasing tracks."""
                    args = [ffmpeg, "-hide_banner", "-loglevel", "info", "-copyts",
                            "-i", str(path), "-map", f"0:{media}:0"]
                    if media == "v":
                        args.extend(["-vf", "showinfo", "-an", "-frames:v", "1", "-f", "null", "-"])
                    else:
                        args.extend(["-af", "ashowinfo", "-vn", "-frames:a", "1", "-f", "null", "-"])
                    probe = subprocess.run(args, capture_output=True, text=True, timeout=90, check=False)
                    matches = re.findall(r"pts_time:([+-]?(?:\d+(?:\.\d*)?|\.\d+))", probe.stderr or "")
                    if matches:
                        value = float(matches[0])
                        return value if math.isfinite(value) else None
                    # An optional audio stream may genuinely be absent; decoding
                    # errors for a present stream are not silently ignored.
                    if media == "a" and re.search(r"matches no streams|does not contain any stream", probe.stderr or "", re.I):
                        return None
                    raise RuntimeError(f"Không đọc được timestamp luồng {'âm thanh' if media == 'a' else 'hình ảnh'}: {(probe.stderr or '')[-500:]}")

                source_video_pts = first_stream_pts(source, "v")
                output_video_pts = first_stream_pts(target, "v")
                if source_video_pts is None or output_video_pts is None:
                    return jsonify({"error": {"code": "MP4_VIDEO_TIMESTAMP_VERIFY_FAILED", "message": "Không xác minh được timestamp khung hình trước/sau chuyển MP4."}}), 500
                source_audio_pts = first_stream_pts(source, "a")
                output_audio_pts = first_stream_pts(target, "a") if source_audio_pts is not None else None
                if source_audio_pts is not None:
                    if output_audio_pts is None:
                        return jsonify({"error": {"code": "MP4_AUDIO_TIMESTAMP_MISSING", "message": "File MP4 bị mất luồng âm thanh sau chuyển đổi."}}), 500
                    source_av_offset = source_audio_pts - source_video_pts
                    output_av_offset = output_audio_pts - output_video_pts
                    sync_error = abs(output_av_offset - source_av_offset)
                    sync_tolerance = max(0.045, 1.5 / fps)
                    if sync_error > sync_tolerance:
                        return jsonify({"error": {"code": "MP4_AV_SYNC_MISMATCH", "message": f"FFmpeg làm thay đổi độ lệch A/V {sync_error * 1000:.0f} ms (cho phép {sync_tolerance * 1000:.0f} ms). Đã hủy MP4 để tránh lệch tiếng."}}), 500

                decoded = subprocess.run(
                    [ffmpeg, "-hide_banner", "-i", str(target), "-map", "0:v:0", "-f", "null", "-"],
                    capture_output=True, text=True, timeout=600, check=False,
                )
                if decoded.returncode != 0:
                    detail = (decoded.stderr or "Không giải mã kiểm tra được MP4 sau khi xuất.")[-1000:]
                    return jsonify({"error": {"code": "MP4_VERIFY_FAILED", "message": detail}}), 500
                frame_matches = re.findall(r"frame=\s*(\d+)", decoded.stderr or "")
                frame_count = int(frame_matches[-1]) if frame_matches else 0
                video_span = max(0.0, (target_duration or output_duration or source_duration or 0) - max(0.0, output_video_pts))
                expected_frames = max(1, int(math.ceil(video_span * fps - 1e-7)))
                if frame_count < max(2, int(expected_frames * 0.95)):
                    return jsonify({"error": {"code": "MP4_FRAME_DROP", "message": f"MP4 chỉ có {frame_count}/{expected_frames} khung hình ở {fps} FPS. Đã hủy file lỗi; hãy dựng lại bản xem trước và giữ tab ThreadsCity ở phía trước."}}), 500
                if target_duration and output_duration and abs(output_duration - target_duration) > max(0.12, 2 / fps):
                    return jsonify({"error": {"code": "MP4_DURATION_MISMATCH", "message": f"MP4 sau khi căn thời lượng vẫn lệch bản xem trước ({output_duration:.2f}s so với {target_duration:.2f}s). Đã hủy file để không tạo bản khác timeline."}}), 500
                if not target_duration and source_duration and output_duration and output_duration < source_duration - max(0.25, 2 / fps):
                    return jsonify({"error": {"code": "MP4_TRUNCATED", "message": f"MP4 ngắn hơn nguồn ({output_duration:.2f}s so với {source_duration:.2f}s). Đã hủy file bị cắt."}}), 500

                payload = target.read_bytes()
                response = send_file(io.BytesIO(payload), mimetype="video/mp4", as_attachment=True,
                                     download_name="threads-video.mp4", max_age=0)
                response.headers["X-Video-FPS"] = str(fps)
                response.headers["X-Video-Frame-Count"] = str(frame_count)
                response.headers["X-Video-Duration"] = f"{output_duration or 0:.3f}"
                response.headers["X-Video-AV-Offset-Source"] = (
                    f"{(source_audio_pts - source_video_pts):.6f}" if source_audio_pts is not None else "none"
                )
                response.headers["X-Video-AV-Offset-Output"] = (
                    f"{(output_audio_pts - output_video_pts):.6f}" if output_audio_pts is not None else "none"
                )
                return response
        except subprocess.TimeoutExpired:
            return jsonify({"error": {"code": "MP4_CONVERSION_TIMEOUT", "message": "Chuyển MP4 quá thời gian cho phép. Hãy giảm độ dài hoặc chất lượng video."}}), 504
        except Exception as exc:
            return jsonify({"error": {"code": "MP4_CONVERSION_FAILED", "message": str(exc) or "Không chuyển được MP4."}}), 500

    @app.get("/api/abbreviations/export")
    def export_abbreviations():
        rules, _warning = viet_tat.load_rules(app.config["ABBREVIATIONS_PATH"])
        payload = json.dumps({"version": 1, "rules": rules}, ensure_ascii=False, indent=2).encode("utf-8")
        return send_file(io.BytesIO(payload), mimetype="application/json", as_attachment=True,
                         download_name="threadsdesk_chuan_hoa_chu_viet_tat.json")

    @app.post("/api/abbreviations/import")
    def import_abbreviations():
        upload = request.files.get("file")
        if not upload:
            return jsonify({"error": {"code": "MISSING_FILE", "message": "Chọn file JSON cấu hình chuẩn hóa chữ viết tắt."}}), 400
        try:
            payload = json.loads(upload.read(1024 * 1024 + 1).decode("utf-8-sig"))
            rules = viet_tat.validate_rules(payload.get("rules") if isinstance(payload, dict) else payload)
            saved = viet_tat.save_rules(rules, app.config["ABBREVIATIONS_PATH"])
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            return jsonify({"error": {"code": "INVALID_ABBREVIATION_FILE", "message": f"File cấu hình không hợp lệ: {exc}"}}), 400
        except OSError as exc:
            return jsonify({"error": {"code": "ABBREVIATION_SAVE_FAILED", "message": str(exc)}}), 500
        return jsonify({"ok": True, "saved": len(saved), "rules": saved, "message": f"Đã nhập {len(saved)} quy tắc chuẩn hóa."})

    @app.get("/api/settings")
    def get_app_settings():
        if not _is_local_request(request.remote_addr):
            return jsonify({"error": {"code": "LOCAL_ONLY", "message": "Cài đặt chỉ được truy cập từ máy đang chạy ứng dụng."}}), 403
        settings = _read_app_settings(Path(app.config["APP_SETTINGS_PATH"]))
        keys = _read_local_api_keys(Path(app.config["ENV_FILE_PATH"]), app.config.get("VIENEU_CLOUD_API_KEY") or os.environ.get("VIENEU_API_KEY", ""))
        key = keys[0] if keys else ""
        masked = f"••••••••{key[-4:]}" if key else ""
        return jsonify({"settings": settings, "api_key_configured": bool(keys), "api_key_count": len(keys), "api_key_masked": masked})

    @app.put("/api/settings")
    def update_app_settings():
        if not _is_local_request(request.remote_addr):
            return jsonify({"error": {"code": "LOCAL_ONLY", "message": "Cài đặt chỉ được thay đổi từ máy đang chạy ứng dụng."}}), 403
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": {"code": "BAD_REQUEST", "message": "Dữ liệu cài đặt không hợp lệ."}}), 400
        current = _read_app_settings(Path(app.config["APP_SETTINGS_PATH"]))
        incoming = data.get("settings", {})
        if not isinstance(incoming, dict):
            return jsonify({"error": {"code": "BAD_SETTINGS", "message": "settings phải là một đối tượng."}}), 400
        merged = _sanitize_app_settings({**current, **incoming})
        try:
            _write_app_settings(Path(app.config["APP_SETTINGS_PATH"]), merged)
        except OSError as exc:
            return jsonify({"error": {"code": "SETTINGS_SAVE_FAILED", "message": f"Không thể lưu cài đặt: {exc}"}}), 500
        app.extensions["app_settings"] = merged

        if data.get("clear_api_keys") is True:
            try:
                _write_local_api_keys(Path(app.config["ENV_FILE_PATH"]), [])
            except OSError as exc:
                return jsonify({"error": {"code": "API_KEY_SAVE_FAILED", "message": str(exc)}}), 500
            app.config["VIENEU_CLOUD_API_KEY"] = ""
            app.config["VIENEU_CLOUD_API_KEYS"] = []
            os.environ.pop("VIENEU_API_KEY", None)
            os.environ.pop("VIENEU_API_KEYS", None)
        elif "api_keys" in data or "api_key" in data:
            raw_keys = data.get("api_keys") if "api_keys" in data else data.get("api_key", "")
            if isinstance(raw_keys, str):
                keys = [line.strip() for line in raw_keys.replace(",", "\n").splitlines() if line.strip()]
            elif isinstance(raw_keys, list) and all(isinstance(k, str) for k in raw_keys):
                keys = [k.strip() for k in raw_keys if k.strip()]
            else:
                return jsonify({"error": {"code": "BAD_API_KEY", "message": "Danh sách API key không hợp lệ."}}), 400
            if len(keys) > 50 or any(len(k) > 512 or any(ch in k for ch in "\r\n\0") for k in keys):
                return jsonify({"error": {"code": "BAD_API_KEY", "message": "Tối đa 50 API key; mỗi key tối đa 512 ký tự."}}), 400
            keys = list(dict.fromkeys(keys))
            try:
                _write_local_api_keys(Path(app.config["ENV_FILE_PATH"]), keys)
            except OSError as exc:
                return jsonify({"error": {"code": "API_KEY_SAVE_FAILED", "message": str(exc)}}), 500
            app.config["VIENEU_CLOUD_API_KEYS"] = keys
            app.config["VIENEU_CLOUD_API_KEY"] = keys[0] if keys else ""
            if keys:
                os.environ["VIENEU_API_KEY"] = keys[0]
                os.environ["VIENEU_API_KEYS"] = ",".join(keys)
            else:
                os.environ.pop("VIENEU_API_KEY", None)
                os.environ.pop("VIENEU_API_KEYS", None)
            with cloud_tts_service._lock:
                cloud_tts_service._voices_cache = None
        keys = _read_local_api_keys(Path(app.config["ENV_FILE_PATH"]), app.config.get("VIENEU_CLOUD_API_KEY") or os.environ.get("VIENEU_API_KEY", ""))
        key = keys[0] if keys else ""
        return jsonify({"ok": True, "settings": merged, "api_key_configured": bool(keys), "api_key_count": len(keys),
                        "api_key_masked": (f"••••••••{key[-4:]}" if key else ""),
                        "message": "Đã lưu cấu hình trên máy này. API key được giữ riêng trong file .env."})

    @app.post("/api/settings/test-vieneu")
    def test_vieneu_settings():
        if not _is_local_request(request.remote_addr):
            return jsonify({"error": {"code": "LOCAL_ONLY", "message": "Chỉ kiểm tra kết nối từ máy đang chạy ứng dụng."}}), 403
        if not cloud_tts_service.status().get("configured"):
            return jsonify({"ok": False, "error": {"code": "VIENEU_API_KEY_MISSING", "message": "Chưa có API key. Hãy nhập và lưu key trong Cài đặt trước."}}), 400
        try:
            voices = cloud_tts_service.list_voices(force=True)
        except Exception as exc:
            return jsonify({"ok": False, "error": {"code": "VIENEU_TEST_FAILED", "message": str(exc)}}), 502
        preferred = next((v for v in voices if "adam" in f"{v.get('id','')} {v.get('name','')}".casefold()
                          and ("tốp tốp" in f"{v.get('id','')} {v.get('name','')}".casefold()
                               or "top top" in f"{v.get('id','')} {v.get('name','')}".casefold())), None)
        return jsonify({"ok": True, "voice_count": len(voices),
                        "adam_available": bool(preferred),
                        "adam_voice": preferred.get("name") if preferred else None,
                        "message": f"Kết nối VieNeu thành công. Đã đọc {len(voices)} giọng trong danh mục."})

    @app.get("/api/tts/cloud/status")
    def tts_cloud_status():
        return jsonify(cloud_tts_service.status())

    @app.get("/api/tts/cloud/voices")
    def tts_cloud_voices():
        try:
            voices = cloud_tts_service.list_voices(force=request.args.get("refresh") == "1")
        except Exception as exc:
            return jsonify({"error": {"code": "VIENEU_CLOUD_VOICES_FAILED", "message": str(exc)}}), 502
        preferred = next((voice for voice in voices
                          if "adam" in f"{voice.get('id', '')} {voice.get('name', '')}".casefold()
                          and ("tốp tốp" in f"{voice.get('id', '')} {voice.get('name', '')}".casefold()
                               or "top top" in f"{voice.get('id', '')} {voice.get('name', '')}".casefold())), None)
        default_voice = preferred["id"] if preferred else (voices[0]["id"] if voices else "")
        return jsonify({"engine": "v4", "voices": voices, "default_voice": default_voice})

    @app.get("/api/tts/abbreviations")
    def get_tts_abbreviations():
        rules, warning = viet_tat.load_rules(app.config["ABBREVIATIONS_PATH"])
        return jsonify({"rules": rules, "warning": warning,
                        "max_rules": viet_tat.MAX_RULES,
                        "max_pattern_length": viet_tat.MAX_PATTERN_LENGTH,
                        "max_replacement_length": viet_tat.MAX_REPLACEMENT_LENGTH})

    @app.put("/api/tts/abbreviations")
    def update_tts_abbreviations():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or "rules" not in data:
            return jsonify({"error": {"code": "BAD_REQUEST", "message": "Dữ liệu cần có trường rules dạng danh sách."}}), 400
        try:
            rules = viet_tat.save_rules(data["rules"], app.config["ABBREVIATIONS_PATH"])
        except ValueError as exc:
            return jsonify({"error": {"code": "INVALID_ABBREVIATION_RULES", "message": str(exc)}}), 400
        except OSError as exc:
            return jsonify({"error": {"code": "ABBREVIATION_SAVE_FAILED", "message": f"Không thể ghi file từ điển: {exc}"}}), 500
        return jsonify({"ok": True, "saved": len(rules), "rules": rules,
                        "message": f"Đã lưu {len(rules)} quy tắc chuẩn hóa chữ viết tắt."})

    @app.post("/api/tts/abbreviations/reset")
    def reset_tts_abbreviations():
        try:
            rules = viet_tat.save_rules(viet_tat.DEFAULT_RULES, app.config["ABBREVIATIONS_PATH"])
        except OSError as exc:
            return jsonify({"error": {"code": "ABBREVIATION_SAVE_FAILED", "message": f"Không thể ghi file từ điển: {exc}"}}), 500
        return jsonify({"ok": True, "rules": rules,
                        "message": "Đã khôi phục bộ quy tắc viết tắt mặc định."})

    @app.post("/api/tts/abbreviations/preview")
    def preview_tts_abbreviations():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not isinstance(data.get("text"), str):
            return jsonify({"error": {"code": "BAD_REQUEST", "message": "Cần gửi text dạng chuỗi để xem trước."}}), 400
        text = data["text"]
        if len(text) > MAX_TEXT_CHARS:
            return jsonify({"error": {"code": "TEXT_TOO_LONG", "message": f"Văn bản xem trước tối đa {MAX_TEXT_CHARS} ký tự."}}), 400
        if "rules" in data:
            try:
                rules = viet_tat.validate_rules(data["rules"])
            except ValueError as exc:
                return jsonify({"error": {"code": "INVALID_ABBREVIATION_RULES", "message": str(exc)}}), 400
        else:
            rules, _warning = viet_tat.load_rules(app.config["ABBREVIATIONS_PATH"])
        normalized, warning = viet_tat.normalize_for_speech(text, rules=rules)
        return jsonify({"original_text": text, "normalized_text": normalized, "warning": warning})

    @app.post("/api/tts/initialize")
    def tts_initialize():
        current = tts_service.status()
        if not current["available"]:
            return jsonify({
                "error": {
                    "code": "VIENEU_NOT_INSTALLED",
                    "message": "SDK VieNeu-TTS cục bộ chưa có trong môi trường này. Cloud V4 vẫn dùng được khi VIENEU_API_KEY đã cấu hình; không tự cài thêm thư viện.",
                },
                "tts": current,
            }), 503
        return jsonify(tts_service.start_initialize()), 202

    @app.post("/api/tts/jobs")
    def create_tts_job():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": {"code": "BAD_REQUEST", "message": "Nội dung gửi lên phải là JSON."}}), 400
        text = data.get("text")
        if not isinstance(text, str) or not text.strip():
            return jsonify({"error": {"code": "EMPTY_TEXT", "message": "Nhập nội dung cần chuyển thành giọng nói."}}), 400
        text = text.strip()
        if len(text) > MAX_TEXT_CHARS:
            return jsonify({"error": {"code": "TEXT_TOO_LONG", "message": f"Mỗi lần sinh giọng tối đa {MAX_TEXT_CHARS} ký tự. Hãy tách nội dung thành các phân cảnh."}}), 400
        voice = data.get("voice", DEFAULT_VOICE)
        if not isinstance(voice, str) or not voice.strip() or len(voice.strip()) > 100:
            return jsonify({"error": {"code": "BAD_VOICE", "message": "Tên giọng đọc không hợp lệ."}}), 400
        provider = str(data.get("provider") or "local").strip().lower()
        if provider not in {"local", "cloud"}:
            return jsonify({"error": {"code": "BAD_TTS_PROVIDER", "message": "Nhà cung cấp giọng đọc không hợp lệ."}}), 400
        # Normalize only the speech copy; the original post/card text remains unchanged.
        spoken_text, normalize_warning = viet_tat.normalize_for_speech(text, path=app.config["ABBREVIATIONS_PATH"])
        if not spoken_text.strip():
            return jsonify({"error": {"code": "EMPTY_SPEECH_TEXT",
                                      "message": "Văn bản chỉ có emoji hoặc ký tự cảm xúc; không còn nội dung để đọc."}}), 400
        if provider == "cloud":
            try:
                job_id = cloud_tts_service.submit_synthesis(spoken_text, voice.strip())
            except Exception as exc:
                return jsonify({"error": {"code": "VIENEU_CLOUD_NOT_READY", "message": str(exc)}}), 503
        else:
            # For local cloned profiles, make a punctuation-only speech copy so
            # scraped prose without a final stop does not end with a flat cadence.
            if voice.strip().startswith("clone:"):
                spoken_text = prepare_local_clone_text(spoken_text)
            current = tts_service.status()
            if not current["available"]:
                return jsonify({
                    "error": {"code": "VIENEU_NOT_INSTALLED", "message": "VieNeu-TTS cục bộ chưa có sẵn trong môi trường hiện tại."}
                }), 503
            try:
                current_settings = _read_app_settings(Path(app.config["APP_SETTINGS_PATH"]))
                prosody_preset = current_settings.get("tts_prosody_preset", "expressive")
                job_id = tts_service.submit_synthesis(
                    spoken_text, voice.strip(), prosody_preset=prosody_preset
                )
            except ValueError as exc:
                return jsonify({"error": {"code": "INVALID_LOCAL_VOICE", "message": str(exc)}}), 400
            except Exception as exc:
                return jsonify({"error": {"code": "LOCAL_TTS_SUBMIT_FAILED", "message": str(exc) or "Không gửi được tác vụ Local TTS."}}), 503
        return jsonify({
            "job_id": job_id, "status": "queued",
            "spoken_text": spoken_text, "normalize_warning": normalize_warning,
        }), 202

    @app.get("/api/tts/jobs/<job_id>")
    def tts_job_status(job_id: str):
        job = cloud_tts_service.get_job(job_id) or tts_service.get_job(job_id)
        if job is None:
            return jsonify({"error": {"code": "TTS_JOB_NOT_FOUND", "message": "Không tìm thấy tác vụ tạo giọng đọc."}}), 404
        return jsonify(job)

    @app.post("/api/tts/jobs/<job_id>/alignment")
    def create_tts_alignment(job_id: str):
        cloud_job = cloud_tts_service.get_job(job_id)
        job = cloud_job or tts_service.get_job(job_id)
        if job is None:
            return jsonify({"error": {"code": "TTS_JOB_NOT_FOUND", "message": "Không tìm thấy tác vụ tạo giọng đọc."}}), 404
        if job.get("status") != "completed":
            return jsonify({"error": {"code": "TTS_NOT_READY", "message": "Cần tạo xong WAV trước khi căn thời gian."}}), 409
        audio_path = cloud_tts_service.audio_path_for(job_id) if cloud_job else tts_service.audio_path_for(job_id)
        if audio_path is None:
            return jsonify({"error": {"code": "TTS_AUDIO_MISSING", "message": "Không tìm thấy file WAV để căn thời gian."}}), 404
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": {"code": "BAD_REQUEST", "message": "Nội dung gửi lên phải là JSON."}}), 400
        text = data.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_CHARS:
            return jsonify({"error": {"code": "BAD_ALIGNMENT_TEXT", "message": f"Văn bản căn thời gian phải có 1 đến {MAX_TEXT_CHARS} ký tự."}}), 400
        alignment_id = alignment_service.submit(audio_path, text.strip())
        return jsonify({"alignment_id": alignment_id, "status": "queued"}), 202

    @app.post("/api/tts/alignment-uploads")
    def create_uploaded_audio_alignment():
        """Transcribe a user-selected audio file; no script text is required."""
        audio_file = request.files.get("audio")
        if audio_file is None or not audio_file.filename:
            return jsonify({"error": {"code": "AUDIO_REQUIRED", "message": "Chọn file giọng đọc trước khi nhận diện."}}), 400
        suffix = Path(audio_file.filename).suffix.lower()
        allowed = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac", ".webm"}
        if suffix not in allowed:
            return jsonify({"error": {"code": "UNSUPPORTED_AUDIO", "message": "Định dạng hỗ trợ: WAV, MP3, M4A, AAC, OGG, FLAC hoặc WEBM."}}), 400
        upload_dir = Path(app.config["ALIGNMENT_UPLOAD_DIR"]).resolve()
        upload_dir.mkdir(parents=True, exist_ok=True)
        audio_path = upload_dir / f"{secrets.token_hex(16)}{suffix}"
        try:
            audio_file.save(audio_path)
            size = audio_path.stat().st_size
            if size <= 0:
                audio_path.unlink(missing_ok=True)
                return jsonify({"error": {"code": "EMPTY_AUDIO", "message": "File giọng đọc đang trống."}}), 400
            if size > 100 * 1024 * 1024:
                audio_path.unlink(missing_ok=True)
                return jsonify({"error": {"code": "AUDIO_TOO_LARGE", "message": "Mỗi file giọng đọc tối đa 100 MB."}}), 413
            alignment_id = alignment_service.submit(audio_path, "", delete_after=True)
            return jsonify({"alignment_id": alignment_id, "status": "queued", "message": "Đã nhận file. Đang tự nhận diện lời nói bằng Whisper."}), 202
        except Exception as exc:
            audio_path.unlink(missing_ok=True)
            return jsonify({"error": {"code": "AUDIO_UPLOAD_FAILED", "message": str(exc) or "Không thể xử lý file âm thanh."}}), 500

    @app.get("/api/tts/alignments/<alignment_id>")
    def tts_alignment_status(alignment_id: str):
        alignment = alignment_service.get(alignment_id)
        if alignment is None:
            return jsonify({"error": {"code": "ALIGNMENT_NOT_FOUND", "message": "Không tìm thấy tác vụ căn thời gian Karaoke."}}), 404
        return jsonify(alignment)

    @app.get("/api/tts/jobs/<job_id>/audio")
    def tts_job_audio(job_id: str):
        cloud_job = cloud_tts_service.get_job(job_id)
        job = cloud_job or tts_service.get_job(job_id)
        if job is None:
            return jsonify({"error": {"code": "TTS_JOB_NOT_FOUND", "message": "Không tìm thấy tác vụ tạo giọng đọc."}}), 404
        if job["status"] != "completed":
            return jsonify({"error": {"code": "TTS_NOT_READY", "message": "Âm thanh chưa được tạo xong."}}), 409
        path = cloud_tts_service.audio_path_for(job_id) if cloud_job else tts_service.audio_path_for(job_id)
        if path is None:
            return jsonify({"error": {"code": "TTS_AUDIO_MISSING", "message": "Không tìm thấy file WAV đã tạo."}}), 404
        return send_file(
            path,
            mimetype="audio/wav",
            as_attachment=request.args.get("download") == "1",
            download_name="vieneu-tts.wav",
            conditional=True,
        )

    @app.post("/api/jobs/pick")
    def create_pick_job():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": {"code": "BAD_REQUEST", "message": "Nội dung gửi lên phải là JSON."}}), 400
        links = data.get("links")
        if not isinstance(links, list) or not all(isinstance(link, str) for link in links):
            return jsonify({"error": {"code": "BAD_REQUEST", "message": "links phải là danh sách chuỗi URL."}}), 400
        links = [link.strip() for link in links if link.strip()]
        if not links:
            return jsonify({"error": {"code": "BAD_REQUEST", "message": "Hãy nhập ít nhất một link Threads."}}), 400
        if len(links) > MAX_LINKS:
            return jsonify({"error": {"code": "TOO_MANY_LINKS", "message": f"Mỗi lượt tối đa {MAX_LINKS} link."}}), 400
        max_comments = _safe_int(data.get("max_comments"), 9)
        if max_comments not in ALLOWED_COMMENT_COUNTS:
            return jsonify({"error": {"code": "BAD_COMMENT_COUNT", "message": "Số bình luận phải từ 3 đến 50, theo bước 3."}}), 400
        sort = data.get("sort", "likes")
        if sort not in ("likes", "newest"):
            return jsonify({"error": {"code": "BAD_SORT", "message": "Kiểu sắp xếp không hợp lệ."}}), 400
        min_likes = _safe_int(data.get("min_likes"), 0)
        if min_likes < 0 or min_likes > 1_000_000_000:
            return jsonify({"error": {"code": "BAD_FILTER", "message": "Ngưỡng lượt thích không hợp lệ."}}), 400
        try:
            delay = float(data.get("delay", 2.0))
        except (TypeError, ValueError):
            delay = 2.0
        if not 0 <= delay <= 10:
            return jsonify({"error": {"code": "BAD_DELAY", "message": "Thời gian nghỉ phải từ 0 đến 10 giây."}}), 400
        job_id = manager.submit_pick(links, max_comments, sort, min_likes, delay)
        return jsonify({"job_id": job_id, "status": "queued"}), 202

    @app.post("/api/jobs/search")
    def create_search_job():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": {"code": "BAD_REQUEST", "message": "Nội dung gửi lên phải là JSON."}}), 400
        keyword = data.get("keyword")
        if not isinstance(keyword, str) or not keyword.strip() or len(keyword.strip()) > 120:
            return jsonify({"error": {"code": "BAD_KEYWORD", "message": "Nhập chủ đề từ 1 đến 120 ký tự."}}), 400
        min_interactions = _safe_int(data.get("min_interactions"), 0)
        if min_interactions < 0:
            return jsonify({"error": {"code": "BAD_FILTER", "message": "Ngưỡng tương tác không hợp lệ."}}), 400
        best_first = bool(data.get("best_first", True))
        job_id = manager.submit_search(keyword.strip(), min_interactions, best_first)
        return jsonify({"job_id": job_id, "status": "queued"}), 202

    @app.get("/api/jobs/<job_id>")
    def job_status(job_id: str):
        job = manager.get(job_id)
        if job is None:
            return jsonify({"error": {"code": "JOB_NOT_FOUND", "message": "Không tìm thấy tác vụ hoặc tác vụ đã hết hạn."}}), 404
        return jsonify(job)

    def _card_error(code: str, message: str, status: int):
        return jsonify({"error": {"code": code, "message": message}}), status

    @app.post("/api/jobs/<job_id>/cards")
    def create_cards(job_id: str):
        job = manager.get(job_id)
        if job is None:
            return _card_error("JOB_NOT_FOUND", "Không tìm thấy tác vụ hoặc tác vụ đã hết hạn.", 404)
        ranking = ((job.get("result") or {}).get("ranking") or []) if job["status"] == "completed" else []
        if job["kind"] != "pick" or not ranking:
            return _card_error("NOT_READY", "Cần một lượt cào bài đã hoàn tất và có bài để dựng thẻ.", 409)
        data = request.get_json(silent=True)
        data = data if isinstance(data, dict) else {}
        pick = data.get("pick", 0)
        comments_wanted = data.get("comments", 5)
        blur = data.get("blur", True)
        read_image_text = data.get("read_image_text", True)
        if isinstance(pick, bool) or not isinstance(pick, int) or not 0 <= pick < len(ranking):
            return _card_error("BAD_PICK", "Bài được chọn không tồn tại trong kết quả.", 400)
        if isinstance(comments_wanted, bool) or not isinstance(comments_wanted, int) or not 0 <= comments_wanted <= 9:
            return _card_error("BAD_COMMENT_COUNT", "Số bình luận làm thẻ phải từ 0 đến 9.", 400)
        if not isinstance(blur, bool):
            return _card_error("BAD_BLUR", "blur phải là true hoặc false.", 400)
        if not isinstance(read_image_text, bool):
            return _card_error("BAD_OCR_OPTION", "read_image_text phải là true hoặc false.", 400)
        chosen = ranking[pick]
        specs = [CardSpec.from_record(chosen["post"], is_post=True)]
        for comment in chosen.get("comments", [])[:comments_wanted]:
            spec = CardSpec.from_record(comment, is_post=False)
            if spec.text.strip() or spec.image_url or spec.image_urls:
                specs.append(spec)
        specs = [s for s in specs if s.text.strip() or s.image_url or s.image_urls]
        if not specs:
            return _card_error("NO_CONTENT", "Bài và bình luận không có nội dung để dựng thẻ.", 400)
        card_job_id = card_service.submit(specs, blur, read_image_text=read_image_text)
        return jsonify({"card_job_id": card_job_id, **card_service.get_job(card_job_id)}), 202

    @app.get("/api/cards/<card_job_id>")
    def card_job_status(card_job_id: str):
        data = card_service.get_job(card_job_id)
        if data is None:
            return _card_error("CARD_JOB_NOT_FOUND", "Không tìm thấy tác vụ dựng thẻ.", 404)
        return jsonify(data)

    @app.get("/api/cards/<card_job_id>/<int:index>.png")
    def card_png(card_job_id: str, index: int):
        path, state = card_service.png_path(card_job_id, index)
        if state == "job":
            return _card_error("CARD_JOB_NOT_FOUND", "Không tìm thấy tác vụ dựng thẻ.", 404)
        if state == "index":
            return _card_error("CARD_NOT_FOUND", "Không có thẻ này.", 404)
        if path is None:
            return _card_error("CARD_NOT_READY", "Thẻ chưa dựng xong hoặc đang dựng lại.", 409)
        response = send_file(path, mimetype="image/png", as_attachment=request.args.get("download") == "1",
                             download_name=f"the-bai-{index + 1}.png")
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/cards/<card_job_id>/<int:index>/media/<int:media_index>.png")
    def card_media_png(card_job_id: str, index: int, media_index: int):
        path, state = card_service.media_png_path(card_job_id, index, media_index)
        if state == "job":
            return _card_error("CARD_JOB_NOT_FOUND", "Không tìm thấy tác vụ dựng thẻ.", 404)
        if state == "index":
            return _card_error("CARD_NOT_FOUND", "Không có thẻ này.", 404)
        if state == "media_index":
            return _card_error("MEDIA_NOT_FOUND", "Không có ảnh đính kèm này trong phân cảnh.", 404)
        if path is None:
            return _card_error("CARD_NOT_READY", "Ảnh trong phân cảnh chưa dựng xong.", 409)
        response = send_file(path, mimetype="image/png", as_attachment=False)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/cards/<card_job_id>/<int:index>/blur")
    def card_set_blur(card_job_id: str, index: int):
        data = request.get_json(silent=True)
        blur = data.get("blur") if isinstance(data, dict) else None
        if card_service.get_job(card_job_id) is None:
            return _card_error("CARD_JOB_NOT_FOUND", "Không tìm thấy tác vụ dựng thẻ.", 404)
        if not isinstance(blur, bool):
            return _card_error("BAD_BLUR", "blur phải là true hoặc false.", 400)
        try:
            card = card_service.set_blur(card_job_id, index, blur)
        except IndexError:
            return _card_error("CARD_NOT_FOUND", "Không có thẻ này.", 404)
        return jsonify({"card": card}), 202

    @app.get("/api/jobs/<job_id>/export")
    def export_job(job_id: str):
        job = manager.get(job_id)
        if job is None:
            return jsonify({"error": {"code": "JOB_NOT_FOUND", "message": "Không tìm thấy tác vụ."}}), 404
        if job["status"] != "completed" or not job.get("result"):
            return jsonify({"error": {"code": "NOT_READY", "message": "Tác vụ chưa có kết quả để xuất."}}), 409
        fmt = request.args.get("format", "json").lower()
        result = job["result"]
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        if fmt == "json":
            content = json.dumps(result, ensure_ascii=False, indent=2)
            return Response(content, mimetype="application/json; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="threads-{stamp}.json"'})
        if fmt == "csv":
            buffer = io.StringIO(newline="")
            writer = csv.writer(buffer)
            writer.writerow(["record_type", "rank", "url", "username", "text", "likes", "replies", "score", "posted_at"])
            if job["kind"] == "search":
                for rank, hit in enumerate(result.get("hits", []), 1):
                    writer.writerow(["search_result", rank, hit.get("url"), hit.get("username"), hit.get("excerpt"),
                                     hit.get("likes"), hit.get("replies"),
                                     hit.get("likes", 0) + 3 * hit.get("replies", 0), hit.get("posted_at")])
            else:
                for rank, item in enumerate(result.get("ranking", []), 1):
                    post = item["post"]
                    writer.writerow(["post", rank, post.get("url"), post.get("username"), post.get("text"),
                                     post.get("likes"), post.get("replies"), item.get("score"), post.get("posted_at")])
                    for comment in item.get("comments", []):
                        writer.writerow(["comment", rank, post.get("url"), comment.get("username"), comment.get("text"),
                                         comment.get("likes"), comment.get("replies"), "", comment.get("posted_at")])
            content = "\ufeff" + buffer.getvalue()
            return Response(content, mimetype="text/csv; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="threads-{stamp}.csv"'})
        if fmt == "txt":
            lines = ["THREADS RESEARCH DESK", f"Công thức điểm: {result.get('score_formula')}", ""]
            if job["kind"] == "search":
                for rank, hit in enumerate(result.get("hits", []), 1):
                    score = hit.get("likes", 0) + 3 * hit.get("replies", 0)
                    lines.extend([f"#{rank} @{hit.get('username')} — {score} điểm",
                                  f"URL: {hit.get('url')}",
                                  f"Tương tác: {hit.get('likes')} lượt thích · {hit.get('replies')} trả lời",
                                  hit.get("excerpt") or "", ""])
            else:
                for rank, item in enumerate(result.get("ranking", []), 1):
                    post = item["post"]
                    lines.extend([f"#{rank} @{post.get('username')} — {item.get('score')} điểm",
                                  f"URL: {post.get('url')}",
                                  f"Tương tác: {post.get('likes')} lượt thích · {post.get('replies')} trả lời",
                                  post.get("text") or "", "Bình luận trực tiếp lấy được:"])
                    for index, comment in enumerate(item.get("comments", []), 1):
                        lines.append(f"  {index}. @{comment.get('username')} ({comment.get('likes')} tim): {comment.get('text')}")
                    lines.append("")
                if result.get("failed"):
                    lines.append("LINK LỖI:")
                    for failed in result["failed"]:
                        lines.append(f"- {failed['url']} [{failed['code']}] {failed['message']}")
            return Response("\n".join(lines), mimetype="text/plain; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="threads-{stamp}.txt"'})
        return jsonify({"error": {"code": "BAD_EXPORT_FORMAT", "message": "Định dạng hỗ trợ: json, csv, txt."}}), 400

    return app


app = create_app()

if __name__ == "__main__":
    # Local-only by default; the web UI should not be exposed to the public network.
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
