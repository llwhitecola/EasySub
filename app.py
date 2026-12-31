"""
EasySub Studio (傻瓜双语字幕工坊) - Native Windows Desktop Application
Powered by pywebview (Edge WebView2) + local Range-capable media server.
"""

from __future__ import annotations

import json
import mimetypes
import multiprocessing
import os
import re
import socket
import sys
import tempfile
import threading
import traceback
import urllib.parse
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

# In PyInstaller --noconsole mode, sys.stdout and sys.stderr are None,
# which can break logging writes unless redirected.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

# Ensure local 127.0.0.1 media/UI server bypasses any Windows system proxy
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("no_proxy", "127.0.0.1,localhost")

try:
    import webview
except ImportError:
    if __name__ == "__main__" and os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None, "无法加载 pywebview。请在项目目录运行 python -m pip install -r requirements.txt 后重试。",
            "EasySub Studio 启动失败", 0x10,
        )
    raise

# Only lightweight pure-Python subtitle parser is imported at startup for instant window launch!
from core.export_naming import (
    DEFAULT_EXPORT_NAMING_STYLE,
    EXPORT_NAMING_STYLES,
    EXPORT_PAIR_LABELS as _EXPORT_PAIR_LABELS,
    build_export_filename,
    normalize_naming_style,
    resolve_export_stem,
    resolve_export_suffix,
    strip_subtitle_stem_tags,
)
from core.subtitles import (
    DEFAULT_PRESETS,
    _find_best_orphan_neighbor,
    clean_credits_and_watermarks,
    clean_sdh_and_hearing_tags,
    detect_foreign_track_lang,
    diagnose_bilingual_issues,
    export_ass,
    export_srt,
    fix_overlapping_timestamps,
    fix_split_orphan_lines,
    format_us_drama_punctuation,
    load_subtitle_file,
    merge_internal_bilingual_lines,
    merge_two_subtitles,
    parse_ass,
    parse_plain_text,
    read_text_auto_encoding,
    reindex_subtitles,
    remaining_overlaps,
    repair_misaligned_bilingual_cues,
    smart_split_long_subtitles,
    split_dual_speaker_and_clean_dashes,
    split_subtitle_cue_in_two,
)

if getattr(sys, "frozen", False):
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    APP_DIR = Path(sys.executable).resolve().parent
    USER_DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "EasySubStudio"
else:
    BUNDLE_DIR = Path(__file__).resolve().parent
    APP_DIR = BUNDLE_DIR
    USER_DATA_DIR = APP_DIR

USER_DATA_DIR.mkdir(parents=True, exist_ok=True)
UI_DIR = BUNDLE_DIR / "ui"
VERSION_PATH = BUNDLE_DIR / "version.txt"  # only inside the exe, written by tools/build_exe.py
SETTINGS_PATH = USER_DATA_DIR / "settings.json"
CUSTOM_PRESETS_PATH = USER_DATA_DIR / "custom_presets.json"
AUTOSAVE_PATH = USER_DATA_DIR / "autosave.json"
AUTOSAVE_PREV_PATH = USER_DATA_DIR / "autosave.prev.json"
WEBVIEW_STORAGE_DIR = USER_DATA_DIR / "webview_cache"
WEBVIEW_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
TEMP_MEDIA_DIR = Path(tempfile.gettempdir()) / "easysub_studio_cache"
TEMP_MEDIA_DIR.mkdir(parents=True, exist_ok=True)

# pywebview 6 moved the dialog constants into an enum and deprecated the old names.
if hasattr(webview, "FileDialog"):
    DIALOG_OPEN, DIALOG_SAVE, DIALOG_FOLDER = webview.FileDialog.OPEN, webview.FileDialog.SAVE, webview.FileDialog.FOLDER
else:
    DIALOG_OPEN, DIALOG_SAVE, DIALOG_FOLDER = webview.OPEN_DIALOG, webview.SAVE_DIALOG, webview.FOLDER_DIALOG

SUBTITLE_EXTS = (".srt", ".ass", ".ssa", ".vtt", ".webvtt", ".txt", ".json")


class AppState:
    def __init__(self) -> None:
        self.server_port: int = 0
        self.window: webview.Window | None = None
        self.video_path: Path | None = None
        self.subtitle_path: Path | None = None
        self.last_export_dir: Path | None = None
        self.playable_path: Path | None = None
        self.waveform: dict[str, Any] | None = None
        self.draft_rotated: bool = False
        self.load_seq: int = 0  # newest load request
        self.media: dict[str, Path] = {}  # id in the /media URL → file
        self.embedded_tracks: list[dict[str, Any]] = []
        self.motion_cancel: threading.Event | None = None
        self.season_stop: threading.Event | None = None
        self.lock = threading.Lock()
        self.task_status: dict[str, Any] = {
            "running": False,
            "message": "",
            "percent": 0,
            "error": "",
            "result": None,
        }

    def is_task_running(self) -> bool:
        with self.lock:
            return bool(self.task_status["running"])

    def try_start_task(
        self, message: str, percent: int = 0, *, season_stop: threading.Event | None = None,
    ) -> bool:
        with self.lock:
            if self.task_status["running"]:
                return False
            self.season_stop = season_stop
            self.task_status = {
                "running": True,
                "message": message,
                "percent": percent,
                "error": "",
                "result": None,
            }
            return True

    def set_task(
        self,
        running: bool,
        message: str = "",
        percent: int = 0,
        error: str = "",
        result: Any = None,
    ) -> None:
        with self.lock:
            if not running:
                self.season_stop = None
            self.task_status = {
                "running": running,
                "message": message,
                "percent": percent,
                "error": error,
                "result": result,
            }

    def get_task(self) -> dict[str, Any]:
        with self.lock:
            data = dict(self.task_status)
            # Clear consumed result once read after completion
            if not data["running"] and data["result"] is not None:
                self.task_status["result"] = None
            return data


STATE = AppState()


_SETTINGS_LOCK = threading.RLock()
_SETTINGS_WARNING = ""
_SECRET_FIELDS = {"llm_key", "tmdb_credential"}
_LEGACY_DROPPED_SETTINGS = {
    "asr_engine", "asr_model_size", "asr_source_lang",
    "asr_api_base", "asr_api_key", "asr_api_model",
}
_SAVED_SECRET = "••••••••"


def _public_settings(settings: dict[str, Any]) -> dict[str, Any]:
    return {
        key: _SAVED_SECRET if key in _SECRET_FIELDS and value else value
        for key, value in settings.items()
        if key not in _LEGACY_DROPPED_SETTINGS
    }


def _report_failure(exc: BaseException) -> None:
    # Avoid request bodies, credentials, local file paths and subtitle text in diagnostics.
    import logging
    from logging.handlers import RotatingFileHandler

    try:
        logger = logging.getLogger("easysub.tasks")
        if not logger.handlers:
            handler = RotatingFileHandler(USER_DATA_DIR / "easysub.log", maxBytes=512_000,
                                          backupCount=2, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            logger.addHandler(handler)
            logger.propagate = False
        frames = traceback.extract_tb(exc.__traceback__)
        logger.error("%s %s", type(exc).__name__, " > ".join(
            f"{Path(frame.filename).name}:{frame.lineno} {frame.name}" for frame in frames
        ))
    except OSError:
        traceback.print_exc()


def load_settings(*, for_update: bool = False) -> dict[str, Any]:
    global _SETTINGS_WARNING
    defaults = {
        "trans_provider": "free",
        "trans_foreign_lang": "auto",
        "trans_zh_variant": "zh-CN",
        "trans_preset": "us_drama",
        "trans_agent_mode": True,
        "trans_review_mode": False,
        "trans_memory_enabled": False,
        "trans_memory_id": "",
        "trans_memory_use_terms": True,
        "trans_memory_use_style": True,
        "trans_memory_use_examples": True,
        "trans_memory_use_relationships": True,
        "trans_memory_use_in_review": True,
        "trans_context": "",
        "trans_custom_prompt": "",
        "trans_glossary": "",
        "tmdb_auto_match": True,
        "tmdb_credential": "",
        "llm_base": "https://api.deepseek.com/v1",
        "llm_key": "",
        "llm_model": "deepseek-chat",
        "export_naming_style": DEFAULT_EXPORT_NAMING_STYLE,
        "ui": {},
    }
    with _SETTINGS_LOCK:
        if SETTINGS_PATH.exists():
            try:
                saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8-sig"))
                if not isinstance(saved, dict):
                    raise ValueError("配置格式错误")
                defaults.update(saved)
            except ValueError:
                # Keep a damaged file for recovery before allowing a new configuration.
                from uuid import uuid4
                backup = SETTINGS_PATH.with_name(f"settings.corrupt-{uuid4().hex}.json")
                try:
                    SETTINGS_PATH.replace(backup)
                except OSError:
                    if for_update:
                        raise
                    _SETTINGS_WARNING = "配置损坏且无法备份，已保留原文件，请检查目录权限。"
                else:
                    _SETTINGS_WARNING = f"配置损坏，已备份至 {backup.name}，本次使用默认设置。"
            except OSError:
                if for_update:
                    raise
                _SETTINGS_WARNING = "无法读取配置，已保留原文件，请检查文件权限。"
    if not isinstance(defaults.get("ui"), dict):
        defaults["ui"] = {}
    return defaults


def _memory_db_path() -> Path:
    return USER_DATA_DIR / "translation_memory" / "memory.sqlite3"


def _open_memory_store():
    from core.translation_memory import TranslationMemoryStore

    return TranslationMemoryStore(_memory_db_path())


def _memory_summary(*runs: dict[str, Any]) -> str:
    name = next((r.get("memory_name") for r in runs if r.get("memory_name")), "")
    warning = next((r.get("memory_warning") for r in runs if r.get("memory_warning")), "")
    terms = sum(int(r.get("memory_terms_hit") or 0) for r in runs)
    examples = sum(int(r.get("memory_examples_hit") or 0) for r in runs)
    rels = sum(int(r.get("memory_relationships_hit") or 0) for r in runs)
    parts: list[str] = []
    if name and (not warning or terms or examples or rels):
        hits = [f"术语 {terms} 条", f"相似例句 {examples} 条"]
        if rels:
            hits.append(f"称谓关系 {rels} 条")
        parts.append(f"记忆库「{name}」已启用（命中{'、'.join(hits)}）")
    if warning:
        parts.append(str(warning))
    return "；".join(parts)


def _review_summary(*runs: dict[str, Any]) -> str:
    reviewed = sum(run.get("reviewed", 0) for run in runs)
    revised = sum(run.get("revised", 0) for run in runs)
    skipped = sum(run.get("review_skipped", 0) for run in runs)
    if not reviewed and not skipped:
        return ""
    message = f"已审校 {reviewed} 句，修订 {revised} 句"
    if skipped:
        message += f"，{skipped} 句未完成审校，保留初译"
    return message


def _build_trans_cfg(
    settings: dict[str, Any],
    film_metadata: object = None,
    *,
    media_name: str = "",
    manual_memory_override: bool = False,
) -> dict[str, Any]:
    provider = settings.get("trans_provider", "free")
    story_context = settings.get("trans_context") or ""
    if provider == "llm" and film_metadata:
        from core.tmdb import translation_context

        story_context = "\n\n".join(filter(None, (story_context, translation_context(film_metadata))))
    review_mode = provider == "llm" and settings.get("trans_review_mode") is True
    cfg: dict[str, Any] = {
        "provider": provider,
        "foreign_lang": settings.get("trans_foreign_lang", "auto"),
        "zh_variant": settings.get("trans_zh_variant", "zh-CN"),
        "preset": settings.get("trans_preset", "us_drama"),
        "agent_mode": bool(settings.get("trans_agent_mode", True)),
        "review_mode": review_mode,
        "story_context": story_context,
        "custom_prompt": settings.get("trans_custom_prompt", ""),
        "glossary": settings.get("trans_glossary", ""),
        "llm_base": settings.get("llm_base", ""),
        "llm_key": settings.get("llm_key", ""),
        "llm_model": settings.get("llm_model", ""),
    }
    memory_id = str(settings.get("trans_memory_id") or "").strip()
    if provider == "llm" and settings.get("trans_memory_enabled") is True and memory_id:
        from core.translation_memory import extract_tmdb_identity

        tmdb_id, _kind, series_title = extract_tmdb_identity(film_metadata)
        active_media = (media_name or "").strip() or (STATE.video_path.name if STATE.video_path else "")
        cfg["memory"] = {
            "enabled": True,
            "memory_id": memory_id,
            "db_path": str(_memory_db_path()),
            "use_terms": bool(settings.get("trans_memory_use_terms", True)),
            "use_style": bool(settings.get("trans_memory_use_style", True)),
            "use_examples": bool(settings.get("trans_memory_use_examples", True)),
            "use_relationships": bool(settings.get("trans_memory_use_relationships", True)),
            "use_in_review": review_mode and bool(settings.get("trans_memory_use_in_review", True)),
            "tmdb_id": tmdb_id,
            "series_title": series_title,
            "media_name": active_media,
            "manual_override": bool(manual_memory_override),
        }
    return cfg


def _resolve_export_lang_suffix(
    lang_mode: str,
    subtitles: list[dict[str, Any]],
    settings: dict[str, Any] | None = None,
    naming_style: str | None = None,
) -> str:
    return resolve_export_suffix(lang_mode, subtitles, settings, naming_style=naming_style)


def _resolve_default_export_dir(subtitle_path_hint: str | None = None) -> str:
    candidates: list[Path] = []
    if STATE.video_path:
        candidates.append(STATE.video_path.parent)
    if subtitle_path_hint:
        candidates.append(Path(subtitle_path_hint).parent)
    if STATE.subtitle_path:
        candidates.append(STATE.subtitle_path.parent)
    if STATE.last_export_dir:
        candidates.append(STATE.last_export_dir)
    for folder in candidates:
        try:
            if folder.is_dir():
                return str(folder)
        except OSError:
            continue
    return os.path.expanduser("~")


def load_custom_presets() -> list[dict[str, Any]]:
    if not CUSTOM_PRESETS_PATH.exists():
        return []
    try:
        items = json.loads(CUSTOM_PRESETS_PATH.read_text(encoding="utf-8"))
        if isinstance(items, list):
            for it in items:
                it["is_custom"] = True
            return items
    except Exception:
        pass
    return []


def save_custom_presets_list(items: list[dict[str, Any]]) -> None:
    CUSTOM_PRESETS_PATH.write_text(
        json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def save_settings(new_settings: dict[str, Any]) -> dict[str, Any]:
    # Each bridge call runs on its own thread; read-modify-write has to be one step.
    with _SETTINGS_LOCK:
        merged = load_settings(for_update=True)
        merged.update({k: v for k, v in new_settings.items() if k not in _SECRET_FIELDS or v != _SAVED_SECRET})
        temp = SETTINGS_PATH.with_suffix(".json.tmp")
        try:
            temp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(SETTINGS_PATH)
        finally:
            temp.unlink(missing_ok=True)
    return merged


def _sup_font_warning(missing: set[str]) -> str:
    if not missing:
        return ""
    names = "、".join(f"「{name}」" for name in sorted(missing)[:5])
    suffix = f"等 {len(missing)} 个字体" if len(missing) > 5 else ""
    return f"。本机缺少 {names}{suffix}，已使用系统替代字体。"


_MEDIA_MIME_MAP: dict[str, str] = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".avi": "video/x-msvideo",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
}


class LocalStudioHTTPHandler(SimpleHTTPRequestHandler):
    """Serves UI static files and streams local video files with HTTP/1.1 Range support."""

    protocol_version = "HTTP/1.1"

    # Windows resolves MIME types through the registry, where ".js" is sometimes
    # mapped to text/plain; browsers refuse to run ES modules served that way.
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "text/javascript; charset=utf-8",
        ".svg": "image/svg+xml",
        ".woff2": "font/woff2",
    }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(UI_DIR), **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        # Silence noisy per-chunk console logs
        return

    def do_HEAD(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/media":
            self._serve_media_range(send_body=False)
            return
        super().do_HEAD()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/media":
            self._serve_media_range(send_body=True)
            return
        super().do_GET()

    def _serve_media_range(self, send_body: bool = True) -> None:
        if self.headers.get("Host", "").lower() not in (
            f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"
        ):
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        media_id = (query.get("id") or [""])[0]
        with STATE.lock:
            media_file = STATE.media.get(media_id)
        if not media_file or not media_file.exists():
            self.send_error(HTTPStatus.NOT_FOUND, "No media loaded")
            return

        file_size = media_file.stat().st_size
        ext = media_file.suffix.lower()
        ctype = _MEDIA_MIME_MAP.get(ext) or mimetypes.guess_type(str(media_file))[0] or "video/mp4"

        range_header = self.headers.get("Range")
        start = 0
        end = max(0, file_size - 1)
        status = HTTPStatus.OK

        if range_header:
            m = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
            if m and (m.group(1) or m.group(2)):
                invalid_range = file_size == 0
                if not invalid_range:
                    if m.group(1):
                        start = int(m.group(1))
                    else:
                        # Suffix byte-range-spec: bytes=-500
                        suffix_len = int(m.group(2))
                        if suffix_len <= 0:
                            invalid_range = True
                        else:
                            start = max(0, file_size - suffix_len)
                    if m.group(1) and m.group(2):
                        end = min(file_size - 1, int(m.group(2)))
                    if start >= file_size or start > end:
                        invalid_range = True
                if invalid_range:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{file_size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = HTTPStatus.PARTIAL_CONTENT

        length = max(0, end - start + 1) if file_size > 0 else 0
        try:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            if status == HTTPStatus.PARTIAL_CONTENT:
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()

            if not send_body or length <= 0:
                return

            with media_file.open("rb") as f:
                f.seek(start)
                remaining = length
                chunk_size = 256 * 1024
                while remaining > 0:
                    data = f.read(min(chunk_size, remaining))
                    if not data:
                        break
                    self.wfile.write(data)
                    remaining -= len(data)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass


def system_prefers_dark() -> bool:
    """Windows 'app mode' setting; light when it cannot be read."""
    try:
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return winreg.QueryValueEx(handle, "AppsUseLightTheme")[0] == 0
    except Exception:
        return False


def resolve_theme(settings: dict[str, Any]) -> str:
    pref = (settings.get("ui") or {}).get("theme", "auto")
    if pref in ("light", "dark"):
        return pref
    return "dark" if system_prefers_dark() else "light"


def paint_title_bar(theme: str, caption: str = "") -> bool:
    """Tint the native title bar so it continues the app's backdrop (Windows 11)."""
    if os.name != "nt" or not STATE.window:
        return False
    try:
        import ctypes

        form = getattr(STATE.window, "native", None)
        if form is None:
            return False
        hwnd = ctypes.c_void_p(form.Handle.ToInt64())

        def set_attr(attr: int, value: int) -> None:
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, ctypes.c_uint(attr), ctypes.byref(ctypes.c_int(value)), ctypes.c_uint(4)
            )

        dark = theme == "dark"
        set_attr(20, 1 if dark else 0)  # DWMWA_USE_IMMERSIVE_DARK_MODE
        m = re.fullmatch(r"#([0-9a-fA-F]{2})([0-9a-fA-F]{2})([0-9a-fA-F]{2})", caption or "")
        if m:
            r, g, b = (int(x, 16) for x in m.groups())
            set_attr(35, r | (g << 8) | (b << 16))  # DWMWA_CAPTION_COLOR
            set_attr(36, 0xF2EEEA if dark else 0x3A2620)  # DWMWA_TEXT_COLOR (BGR)
        return True
    except Exception:
        return False


def set_window_icon() -> None:
    """Running from source, Windows would show python.exe's icon."""
    icon_file = BUNDLE_DIR / "icon.ico"
    if os.name != "nt" or not STATE.window or not icon_file.exists():
        return
    try:
        from System import Action
        from System.Drawing import Icon

        form = STATE.window.native
        form.BeginInvoke(Action(lambda: setattr(form, "Icon", Icon(str(icon_file)))))
    except Exception:
        pass


def start_local_server() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), LocalStudioHTTPHandler)
    port = int(server.server_address[1])
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return port


def read_project_styles(path: Path) -> dict[str, Any]:
    """Restore editable project styles and the source ASS style reference."""
    try:
        data = json.loads(read_text_auto_encoding(path))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        key: style for key in ("style", "ass_original_style")
        if isinstance(style := data.get(key), dict)
        and all(isinstance(style.get(lang), dict) for lang in ("zh", "en"))
    }


class DesktopBridgeApi:
    """Exposed to JavaScript via window.pywebview.api.*"""

    def get_initial_bootstrap(self) -> dict[str, Any]:
        STATE.draft_rotated = False  # a fresh UI offers (and later rotates) the newest draft
        autosave_meta = None
        if AUTOSAVE_PATH.exists():
            try:
                draft = json.loads(AUTOSAVE_PATH.read_text(encoding="utf-8"))
                subs = draft.get("subtitles") or []
                if len(subs) > 0:
                    autosave_meta = {
                        "saved_at": draft.get("saved_at", ""),
                        "count": len(subs),
                        "video_name": draft.get("video_name", ""),
                    }
            except Exception:
                pass

        memories_meta: list[dict[str, Any]] = []
        if _memory_db_path().exists():
            try:
                with _open_memory_store() as store:
                    memories_meta = store.list_memories()
            except Exception:
                memories_meta = []

        return {
            "presets": DEFAULT_PRESETS + load_custom_presets(),
            "settings": _public_settings(load_settings()),
            "settings_warning": _SETTINGS_WARNING,
            "app_dir": str(APP_DIR),
            "version": VERSION_PATH.read_text(encoding="utf-8").strip() if VERSION_PATH.exists() else "",
            "autosave_meta": autosave_meta,
            "memories": memories_meta,
        }

    def save_custom_preset(
        self, name: str, style: dict[str, Any]
    ) -> dict[str, Any]:
        import time

        clean_name = (name or "").strip() or "我的自定义样式"
        custom_list = load_custom_presets()
        new_preset = dict(style)
        new_preset["id"] = f"custom_{int(time.time() * 1000)}"
        new_preset["name"] = clean_name
        new_preset["desc"] = f"自定义收藏 · {style.get('zh', {}).get('font', '')} + {style.get('en', {}).get('font', '')}"
        new_preset["is_custom"] = True
        custom_list.append(new_preset)
        save_custom_presets_list(custom_list)
        return {
            "ok": True,
            "new_id": new_preset["id"],
            "presets": DEFAULT_PRESETS + custom_list,
        }

    def delete_custom_preset(self, preset_id: str) -> dict[str, Any]:
        custom_list = [p for p in load_custom_presets() if p.get("id") != preset_id]
        save_custom_presets_list(custom_list)
        return {"ok": True, "presets": DEFAULT_PRESETS + custom_list}

    def save_autosave_draft(self, payload: dict[str, Any]) -> dict[str, Any]:
        from datetime import datetime

        try:
            data = {
                "saved_at": datetime.now().strftime("%m-%d %H:%M:%S"),
                "video_path": str(STATE.video_path) if STATE.video_path else "",
                "video_name": payload.get("video_name", ""),
                "subtitle_file_name": payload.get("subtitle_file_name", ""),
                "subtitle_path": payload.get("subtitle_path", ""),
                "style": payload.get("style"),
                "ass_original_style": payload.get("ass_original_style"),
                "subtitles": payload.get("subtitles") or [],
            }
            # The first save of a session moves the previous session's draft aside,
            # so it can still be restored after new work has been saved.
            if not STATE.draft_rotated:
                STATE.draft_rotated = True
                if AUTOSAVE_PATH.exists():
                    os.replace(AUTOSAVE_PATH, AUTOSAVE_PREV_PATH)
            AUTOSAVE_PATH.write_text(
                json.dumps(data, ensure_ascii=False), encoding="utf-8"
            )
            return {"ok": True, "saved_at": data["saved_at"]}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def load_autosave_draft(self) -> dict[str, Any]:
        draft_file = AUTOSAVE_PREV_PATH if STATE.draft_rotated else AUTOSAVE_PATH
        if not draft_file.exists():
            return {"ok": False, "error": "未找到自动保存草稿"}
        try:
            data = json.loads(draft_file.read_text(encoding="utf-8"))
            return {"ok": True, "draft": data}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def clear_autosave_draft(self) -> dict[str, Any]:
        try:
            if AUTOSAVE_PATH.exists():
                AUTOSAVE_PATH.unlink()
        except Exception:
            pass
        return {"ok": True}

    def clean_us_drama_punctuation(
        self, subtitles: list[dict[str, Any]], split_dual_speaker: bool = True
    ) -> dict[str, Any]:
        return format_us_drama_punctuation(
            subtitles, split_dual_speaker=split_dual_speaker, waveform=STATE.waveform
        )

    def split_cue_item(
        self,
        cue: dict[str, Any],
        waveform_hint: dict[str, Any] | None = None,
        prev_cue: dict[str, Any] | None = None,
        next_cue: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        parts, meta = split_subtitle_cue_in_two(
            cue,
            waveform_hint=waveform_hint or STATE.waveform,
            prev_cue=prev_cue,
            next_cue=next_cue,
            return_meta=True,
        )
        return {"ok": True, "parts": parts, **meta}

    def split_long_cues_batch(
        self, subtitles: list[dict[str, Any]]
    ) -> dict[str, Any]:
        out, stats = smart_split_long_subtitles(
            subtitles, waveform=STATE.waveform, use_fast_anchor_hints=False
        )
        return {"ok": True, "subtitles": out, **stats}

    def diagnose_subtitle_issues(
        self, subtitles: list[dict[str, Any]]
    ) -> dict[str, Any]:
        return diagnose_bilingual_issues(subtitles)

    def smart_fix_single_orphan_or_translate(
        self,
        subtitles: list[dict[str, Any]],
        row_idx: int,
        film_metadata: object = None,
        media_name: str = "",
        manual_memory_override: bool = False,
    ) -> dict[str, Any]:
        """
        If row_idx is a 1-to-2 split-sentence orphan overlapping its neighbor (like row #19 + #20),
        semantically split the neighbor's long text into both rows and repair overlapping timestamps!
        Otherwise fall back to normal single-row AI translation.
        """
        from core.media_ai import TranslationStats, translate_single_cue_with_context, translate_texts_list

        if row_idx < 0 or row_idx >= len(subtitles):
            return {"ok": False, "error": "行号超出范围"}

        settings = load_settings()
        trans_cfg = _build_trans_cfg(
            settings, film_metadata, media_name=media_name, manual_memory_override=manual_memory_override,
        )

        nb, _ = _find_best_orphan_neighbor(subtitles, row_idx)
        if nb >= 0:
            fi, si = (row_idx, nb) if row_idx < nb else (nb, row_idx)
            pair_slice = [dict(subtitles[fi]), dict(subtitles[si])]
            try:
                fixed_pair, cnt = fix_split_orphan_lines(
                    pair_slice,
                    mode="ai_split",
                    translator_fn=lambda txts, d: translate_texts_list(txts, d, trans_cfg),
                )
                if cnt > 0 and len(fixed_pair) == 2:
                    updated = [dict(x) for x in subtitles]
                    fixed_pair[0]["id"] = fi + 1
                    fixed_pair[1]["id"] = si + 1
                    updated[fi] = fixed_pair[0]
                    updated[si] = fixed_pair[1]
                    return {
                        "ok": True,
                        "mode": "split_neighbor",
                        "affected_indices": [fi, si],
                        "subtitles": updated,
                        "message": f"已智能识别上下句断句关联，自动从第 #{nb + 1} 句切分对应译文并消除时间重叠！",
                    }
            except Exception:
                pass

        cue = subtitles[row_idx]
        has_en = bool((cue.get("en") or "").strip())
        has_zh = bool((cue.get("zh") or "").strip())
        if not has_en and not has_zh:
            return {"ok": False, "error": "请先输入中文或外语任意一栏"}
        direction = "en_to_zh" if (has_en and not has_zh) else ("zh_to_en" if (has_zh and not has_en) else "en_to_zh")
        try:
            stats: TranslationStats = {}
            out_txt = translate_single_cue_with_context(
                subtitles, row_idx, direction=direction, config=trans_cfg, stats=stats
            )
            if not out_txt:
                return {"ok": False, "error": "未收到完整译文，请重试"}
            updated = [dict(x) for x in subtitles]
            if direction == "en_to_zh":
                updated[row_idx]["zh"] = out_txt
            else:
                updated[row_idx]["en"] = out_txt
            engine_tag = "AI 翻译 Agent (结合上下文)" if trans_cfg["provider"] == "llm" else "神经网络翻译"
            message = f"{engine_tag} 单句补全完成"
            if summary := _review_summary(stats):
                message += f"，{summary}"
            if mem_summary := _memory_summary(stats):
                message += f"，{mem_summary}"
            return {"ok": True, "mode": "single_trans", "subtitles": updated, "message": message}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def start_smart_bilingual_autofix(
        self, subtitles: list[dict[str, Any]], options: dict[str, Any]
    ) -> dict[str, Any]:
        """
        One-click Foolproof Bilingual Subtitle Fixer Wizard:
          - clean_sdh: Strip sound effects and speaker labels, then remove empty SDH rows
          - orphan_mode: 'merge' (combine into 1 sentence) | 'ai_split' (split long sentence into 2 short cues) | 'none'
          - fix_overlaps: Clamp overlapping bottom timestamps
          - fill_missing_ai: AI-translate remaining untranslated single-language rows
          - skip_foreign_notes: Skip '(哈克南语)...' alien/foreign-annotated rows when AI-translating
        """
        if not STATE.try_start_task("正在扫描并精修双语字幕…", 3):
            return {"ok": False, "error": "已有后台任务正在运行中，请稍候…"}

        def worker() -> None:
            try:
                from core.media_ai import (
                    TranslationServiceError, TranslationStats, translate_subtitles, translate_texts_list,
                )

                STATE.set_task(True, "正在扫描并精修双语字幕…", 10)
                work = [dict(x) for x in subtitles]
                summary_parts: list[str] = []

                settings = load_settings()
                trans_cfg = _build_trans_cfg(
                    settings,
                    options.get("film_metadata"),
                    media_name=str(options.get("media_name") or ""),
                    manual_memory_override=bool(options.get("manual_memory_override", False)),
                )

                # 0. Optionally clean fansub staff credit / watermark rows
                if options.get("clean_credits", False):
                    work, cred_cnt = clean_credits_and_watermarks(work)
                    if cred_cnt > 0:
                        summary_parts.append(f"清理制作组署名水词 {cred_cnt} 条")

                # 1. Clean SDH sound-effect tags first so '(grunts)' rows don't interfere with orphan pairing!
                if options.get("clean_sdh", True):
                    STATE.set_task(True, "正在清理音效提示与说话人标签…", 25)
                    work, sdh_st = clean_sdh_and_hearing_tags(
                        work, remove_empty_rows=True, clean_inline=True
                    )
                    if sdh_st["removed_rows"] or sdh_st["cleaned_inline"]:
                        summary_parts.append(
                            f"清理纯标注 {sdh_st['removed_rows']} 行、行内标注 {sdh_st['cleaned_inline']} 行"
                        )

                # 1.5 Split >=1.4s dual-speaker cues ('- A - B') & strip single-speaker orphan '-'
                if options.get("split_dual_speaker", True):
                    work, dash_st = split_dual_speaker_and_clean_dashes(
                        work, split_dual=True, waveform=STATE.waveform
                    )
                    if dash_st["split_count"] > 0:
                        summary_parts.append(f"拆分双人同轴对话 {dash_st['split_count']} 处")
                    if dash_st["orphan_dash_cleaned"] > 0:
                        summary_parts.append(f"清除单句冗余破折号 {dash_st['orphan_dash_cleaned']} 处")

                # 1.8 Detect and realign locally shifted/misaligned bilingual pairs BEFORE orphan-merging
                # so shifted chains ending in a single-language orphan align 1-to-1 instead of gluing wrongly!
                online = options.get("online_anchors") is True
                STATE.set_task(
                    True,
                    "正在使用在线翻译核对并纠偏中英错位…" if online else "正在扫描并纠偏中英语义错位…",
                    46,
                )
                work, align_st = repair_misaligned_bilingual_cues(
                    work,
                    use_translation_hints=online,
                )
                if align_st["repaired_cues"] > 0:
                    summary_parts.append(f"语义纠偏中英错位 {align_st['repaired_cues']} 处")

                # 2. Fix 1-to-2 split-sentence orphans (merge or AI semantic split)
                orphan_mode = options.get("orphan_mode", "merge")
                if orphan_mode in ("merge", "ai_split"):
                    STATE.set_task(
                        True,
                        "正在合并断句孤行…" if orphan_mode == "merge" else "正在通过 AI 语义切分补齐断句孤行…",
                        54,
                    )
                    work, fixed_orphans = fix_split_orphan_lines(
                        work,
                        mode=orphan_mode,
                        translator_fn=(
                            (lambda txts, d: translate_texts_list(txts, d, trans_cfg))
                            if orphan_mode == "ai_split"
                            else None
                        ),
                    )
                    if fixed_orphans > 0:
                        action_lbl = "吸附合并断句孤行" if orphan_mode == "merge" else "AI 切分对齐断句孤行"
                        summary_parts.append(f"{action_lbl} {fixed_orphans} 处")

                if align_st["remaining_suspect_count"] > 0 and not online:
                    summary_parts.append(
                        f"检测到 {align_st['remaining_suspect_count']} 句疑似错位（可勾选「在线词义对齐」翻译核对）"
                    )

                # 2.5 Intelligently split overlong sentences (linguistic + waveform + anchor + inversion protection)
                if options.get("split_long_cues", True):
                    STATE.set_task(True, "正在使用 Google 在线词义对齐…" if online else "正在本地分割长句…", 62)
                    work, long_st = smart_split_long_subtitles(
                        work,
                        split_dual=bool(options.get("split_dual_speaker", True)),
                        waveform=STATE.waveform,
                        use_fast_anchor_hints=online,
                    )
                    if long_st["split_count"] > 0:
                        summary_parts.append(f"智能分割长句 {long_st['split_count']} 处")
                    protected_cnt = long_st["inverted_protected"] + long_st["fast_protected"]
                    if protected_cnt > 0:
                        summary_parts.append(f"保留倒装或时间不足的长句 {protected_cnt} 句")
                    if long_st["boundary_protected"]:
                        summary_parts.append(f"保留未找到可靠断点或未启用拆分的长句 {long_st['boundary_protected']} 句")

                # 3. Repair remaining overlapping timestamps and restore chronological order
                if options.get("fix_overlaps", True):
                    work, ov_cnt = fix_overlapping_timestamps(work)
                    if ov_cnt > 0:
                        summary_parts.append(f"消除时间轴重叠 {ov_cnt} 处")
                    work.sort(key=lambda r: (int(r.get("start_ms", 0)), int(r.get("end_ms", 0))))
                    reindex_subtitles(work)
                    if residual := remaining_overlaps(work):
                        summary_parts.append(f"仍有 {residual} 处时间轴重叠，请手动检查")

                # 4. Optional AI batch fill for remaining missing translations
                if options.get("fill_missing_ai", False):
                    skip_foreign = bool(options.get("skip_foreign_notes", True))
                    to_chinese: TranslationStats = {}
                    to_foreign: TranslationStats = {}
                    STATE.set_task(True, "正在调用 AI 自动补全剩余缺失译文…", 72)
                    work = translate_subtitles(
                        work,
                        direction="en_to_zh",
                        overwrite_existing=False,
                        config=trans_cfg,
                        progress=lambda msg, pct: STATE.set_task(True, msg, min(88, pct)),
                        skip_foreign_notes=skip_foreign,
                        stats=to_chinese,
                    )
                    if not to_chinese.get("service_error"):
                        try:
                            work = translate_subtitles(
                                work,
                                direction="zh_to_en",
                                overwrite_existing=False,
                                config=trans_cfg,
                                progress=lambda msg, pct: STATE.set_task(True, msg, min(97, pct)),
                                skip_foreign_notes=skip_foreign,
                                stats=to_foreign,
                            )
                        except TranslationServiceError as exc:
                            if not to_chinese.get("translated"):
                                raise
                            to_foreign["service_error"] = str(exc)
                    filled = to_chinese["translated"] + to_foreign.get("translated", 0)
                    missing = to_chinese["missing"] + to_foreign.get("missing", 0)
                    if filled > 0:
                        summary_parts.append(f"AI 补全漏译 {filled} 句")
                    if summary := _review_summary(to_chinese, to_foreign):
                        summary_parts.append(summary)
                    if mem_summary := _memory_summary(to_chinese, to_foreign):
                        summary_parts.append(mem_summary)
                    if missing:
                        summary_parts.append(f"仍有 {missing} 句未收到完整译文")
                    service_error = to_chinese.get("service_error") or to_foreign.get("service_error")
                    if service_error:
                        summary_parts.append(service_error)

                msg = (
                    "一键精修完成：" + "，".join(summary_parts) + "！（可按 Ctrl+Z 撤销）"
                    if summary_parts
                    else "检查完毕：当前双语字幕已非常整洁，无需额外修复！"
                )
                STATE.set_task(False, msg, 100, result={"subtitles": work})
            except Exception as exc:
                _report_failure(exc)
                STATE.set_task(False, "", 0, error=str(exc))

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True}

    def update_user_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        merged = save_settings(settings or {})
        return {"ok": True, "settings": _public_settings(merged)}

    def reveal_api_key(self, field: str) -> dict[str, Any]:
        # Used only by the existing eye buttons, never during bootstrap or autosave.
        if field != "llm_key":
            return {"ok": False}
        return {"ok": True, "value": load_settings().get(field, "")}

    def lookup_tmdb_media(
        self, name: str, from_file: bool = True, credential: str = "", series_only: bool = False,
    ) -> dict[str, Any]:
        from core.tmdb import TmdbError, configured_credential, search_media

        if credential == _SAVED_SECRET:
            credential = load_settings().get("tmdb_credential", "")
        credential = configured_credential(credential)
        if not credential:
            return {"ok": False, "needs_credential": True}
        try:
            return {"ok": True, **search_media(credential, name, filename=from_file, series_only=series_only)}
        except TmdbError as exc:
            return {"ok": False, "error": str(exc)}

    def load_tmdb_metadata(
        self, candidate: dict[str, Any], credential: str = "", whole_season: bool = False,
    ) -> dict[str, Any]:
        from core.tmdb import TmdbError, configured_credential, load_metadata

        try:
            if credential == _SAVED_SECRET:
                credential = load_settings().get("tmdb_credential", "")
            metadata = load_metadata(configured_credential(credential), candidate, whole_season=whole_season)
            return {"ok": True, "metadata": metadata}
        except TmdbError as exc:
            return {"ok": False, "error": str(exc)}

    def test_llm_connection(self, settings: dict[str, Any]) -> dict[str, Any]:
        from core.media_ai import test_llm_api_connection

        merged = save_settings(settings or {})
        return test_llm_api_connection(
            api_base=merged.get("llm_base", ""),
            api_key=merged.get("llm_key", ""),
            model=merged.get("llm_model", ""),
        )

    def get_agent_preset_prompts(self) -> dict[str, Any]:
        from core.media_ai import TRANSLATION_AGENT_PRESETS

        return {"ok": True, "presets": TRANSLATION_AGENT_PRESETS}

    def set_window_theme(self, theme: str, caption: str = "") -> dict[str, Any]:
        return {"ok": paint_title_bar(theme, caption)}

    def get_task_status(self) -> dict[str, Any]:
        return STATE.get_task()

    def track_visual_annotation(self, request: dict[str, Any]) -> dict[str, Any]:
        from core.motion import TrackingCancelled, track_motion

        with STATE.lock:
            path = STATE.media.get(str(request.get("media_id", "")))
            if path is None or path != STATE.playable_path:
                return {"ok": False, "error": "视频已经换了，请重新框选"}
            if STATE.motion_cancel is not None:
                return {"ok": False, "error": "正在追踪，请稍候"}
            cancel = STATE.motion_cancel = threading.Event()
        try:
            result = track_motion(
                path,
                int(request["start_ms"]),
                int(request["end_ms"]),
                [float(v) for v in request["box"]],
                [int(v) for v in request["video_size"]],
                cancelled=lambda: cancel.is_set() or STATE.playable_path != path,
            )
            if cancel.is_set() or STATE.playable_path != path:
                return {"ok": False, "cancelled": True}
            return {"ok": True, **result}
        except TrackingCancelled:
            return {"ok": False, "cancelled": True}
        except ImportError:
            return {"ok": False, "error": "无法加载 OpenCV 追踪组件，请检查程序依赖"}
        except Exception as exc:
            return {"ok": False, "error": f"追踪失败：{exc}"}
        finally:
            with STATE.lock:
                STATE.motion_cancel = None

    def cancel_visual_annotation(self) -> dict[str, Any]:
        with STATE.lock:
            if STATE.motion_cancel is not None:
                STATE.motion_cancel.set()
        return {"ok": True}

    def choose_video_file(self) -> dict[str, Any]:
        """Only show the dialog, so the UI can display progress while the file is prepared."""
        if not STATE.window:
            return {"ok": False}
        file_types = (
            "音视频文件 (*.mp4;*.mkv;*.mov;*.avi;*.webm;*.m4v;*.flv;*.mp3;*.wav;*.m4a)",
            "所有文件 (*.*)",
        )
        selected = STATE.window.create_file_dialog(
            DIALOG_OPEN, allow_multiple=False, file_types=file_types
        )
        if not selected:
            return {"ok": False, "cancelled": True}
        return {"ok": True, "path": str(selected[0])}

    def pick_video_file(self) -> dict[str, Any]:
        picked = self.choose_video_file()
        return self.load_video_by_path(picked["path"]) if picked.get("ok") else picked

    def load_video_by_path(self, raw_path: str) -> dict[str, Any]:
        from core.media_ai import ensure_playable_video, probe_media_duration

        path = Path(raw_path)
        if not path.is_file():
            return {"ok": False, "error": f"找不到文件: {raw_path}"}

        # Preparing a large file takes a while; a newer request makes this one obsolete.
        with STATE.lock:
            STATE.load_seq += 1
            seq = STATE.load_seq
        try:
            playable = ensure_playable_video(path, TEMP_MEDIA_DIR)
        except FileNotFoundError:
            # ffmpeg is not installed: the file itself may still play in the preview.
            playable = path
        except Exception as exc:
            return {"ok": False, "error": f"打开文件失败: {exc}"}
        with STATE.lock:
            if seq != STATE.load_seq:
                return {"ok": False, "superseded": True}
            STATE.video_path = path
            STATE.playable_path = playable
            STATE.waveform = None
            STATE.embedded_tracks = []
            STATE.media[str(seq)] = playable
            for old in [k for k in STATE.media if int(k) < seq - 2]:
                del STATE.media[old]
        duration_sec = probe_media_duration(playable)

        # Look for matching same-name subtitle file automatically if present!
        auto_sub_path = None
        for ext in (".ass", ".srt", ".vtt", ".webvtt"):
            candidate = path.with_suffix(ext)
            if candidate.exists():
                auto_sub_path = str(candidate)
                break

        media_url = (
            f"http://127.0.0.1:{STATE.server_port}/media?id={seq}&v={playable.stat().st_mtime_ns}"
        )
        return {
            "ok": True,
            "video_name": path.name,
            "video_stem": path.stem,
            "video_path": str(path),
            "media_url": media_url,
            "duration_ms": int(round(duration_sec * 1000)),
            "matching_subtitle_path": auto_sub_path,
        }

    def get_video_waveform(self) -> dict[str, Any]:
        from core.media_ai import extract_waveform_peaks

        with STATE.lock:
            seq = STATE.load_seq
            target = STATE.video_path or STATE.playable_path
        if not target or not target.exists():
            return {"ok": False, "peaks": []}
        wf = extract_waveform_peaks(target, peaks_per_sec=25)
        with STATE.lock:
            if seq != STATE.load_seq:
                return {"ok": False, "superseded": True, "peaks": []}
            STATE.waveform = wf
        wf["ok"] = True
        return wf

    def get_embedded_subtitles(self) -> dict[str, Any]:
        import shutil
        from core.media_ai import extract_all_subtitle_tracks, pick_default_embedded_track

        with STATE.lock:
            seq = STATE.load_seq
            target = STATE.video_path
        if not target or not target.exists():
            return {"ok": False, "tracks": []}

        tracks_root = TEMP_MEDIA_DIR / "sub_tracks"
        out_dir = tracks_root / f"load_{seq}"
        if out_dir.exists():
            shutil.rmtree(out_dir, ignore_errors=True)
        tracks = extract_all_subtitle_tracks(target, out_dir)
        with STATE.lock:
            if seq != STATE.load_seq:
                shutil.rmtree(out_dir, ignore_errors=True)
                return {"ok": False, "superseded": True, "tracks": []}
            STATE.embedded_tracks = tracks

        # Prune stale extracted track folders from earlier video loads
        if tracks_root.exists():
            for child in tracks_root.iterdir():
                if child.is_dir() and child.name.startswith("load_"):
                    try:
                        old_seq = int(child.name.split("_", 1)[1])
                    except ValueError:
                        continue
                    if old_seq < seq - 2:
                        shutil.rmtree(child, ignore_errors=True)

        default_track = pick_default_embedded_track(tracks)
        public_tracks = [
            {
                "sub_index": t["sub_index"],
                "stream_index": t["stream_index"],
                "codec": t["codec"],
                "format": t["format"],
                "language": t["language"],
                "lang_name": t["lang_name"],
                "title": t["title"],
                "default": t["default"],
                "forced": t["forced"],
                "extractable": t["extractable"],
                "extracted": t["extracted"],
                "label": t["label"],
                "reason": t["reason"],
            }
            for t in tracks
        ]
        return {
            "ok": True,
            "video_name": target.name,
            "tracks": public_tracks,
            "extracted_count": sum(1 for t in tracks if t.get("extracted")),
            "default_sub_index": default_track["sub_index"] if default_track else None,
        }

    def load_embedded_subtitle(
        self,
        sub_index: int,
        action: str = "replace",
        align_mode: str = "time",
        current_subtitles: list[dict[str, Any]] | None = None,
        time_base: str = "union",
        tolerance_ms: int = 800,
    ) -> dict[str, Any]:
        with STATE.lock:
            track = next(
                (t for t in STATE.embedded_tracks if t.get("sub_index") == int(sub_index)),
                None,
            )
        if not track or not track.get("extracted") or not track.get("file_path"):
            return {"ok": False, "error": "该内嵌字幕轨道不可用或尚未提取，请重新打开视频。"}
        prev_sub_path = STATE.subtitle_path
        res = self.load_subtitle_by_path(
            track["file_path"],
            action=action,
            lang_hint="auto",
            align_mode=align_mode,
            current_subtitles=current_subtitles,
            time_base=time_base,
            tolerance_ms=tolerance_ms,
        )
        # Keep export directory tied to the video rather than TEMP_MEDIA_DIR.
        STATE.subtitle_path = prev_sub_path if action == "merge" else None
        if res.get("ok"):
            res["file_name"] = ""
            res["file_path"] = ""
            res["track_label"] = track["label"]
            res["sub_index"] = track["sub_index"]
        return res

    def pick_subtitle_file(
        self,
        action: str = "replace",
        lang_hint: str = "auto",
        align_mode: str = "time",
        current_subtitles: list[dict[str, Any]] | None = None,
        time_base: str = "union",
        tolerance_ms: int = 800,
    ) -> dict[str, Any]:
        """
        action: 'replace' | 'merge'
        """
        if not STATE.window:
            return {"ok": False}
        file_types = (
            "字幕与文本文件 (*.srt;*.ass;*.ssa;*.vtt;*.webvtt;*.txt;*.json)",
            "所有文件 (*.*)",
        )
        selected = STATE.window.create_file_dialog(
            DIALOG_OPEN, allow_multiple=False, file_types=file_types
        )
        if not selected:
            return {"ok": False, "cancelled": True}
        return self.load_subtitle_by_path(
            selected[0],
            action=action,
            lang_hint=lang_hint,
            align_mode=align_mode,
            current_subtitles=current_subtitles,
            time_base=time_base,
            tolerance_ms=tolerance_ms,
        )

    def load_subtitle_by_path(
        self,
        raw_path: str,
        action: str = "replace",
        lang_hint: str = "auto",
        align_mode: str = "time",
        current_subtitles: list[dict[str, Any]] | None = None,
        time_base: str = "union",
        tolerance_ms: int = 800,
    ) -> dict[str, Any]:
        try:
            path = Path(raw_path)
            ext = path.suffix.lower()
            ass_original_style: dict[str, Any] = {}
            warnings: list[str] = []
            if ext in (".ass", ".ssa"):
                loaded = parse_ass(read_text_auto_encoding(path), lang_hint,
                                   original_style=ass_original_style if action == "replace" else None,
                                   warnings=warnings)
            else:
                loaded = load_subtitle_file(path, lang_hint=lang_hint)
            warning = f"{warnings[0]} 共跳过 {len(warnings)} 行。" if warnings else ""
            if warning and not loaded:
                return {"ok": False, "error": warning}

            def _dominant_mono_lang(cues: list[dict[str, Any]]) -> str:
                zh_only = en_only = both = 0
                for c in cues:
                    if c.get("pos") in ("top", "top_right") or c.get("motion") or c.get("credit"):
                        continue
                    z = (c.get("zh") or "").strip()
                    e = (c.get("en") or "").strip()
                    if z and e:
                        both += 1
                    elif z:
                        zh_only += 1
                    elif e:
                        en_only += 1
                total = zh_only + en_only + both
                if not total or both > total * 0.15:
                    return ""
                if zh_only >= total * 0.70 and zh_only > 0:
                    return "zh"
                if en_only >= total * 0.70 and en_only > 0:
                    return "en"
                return ""

            should_merge = False
            if current_subtitles and loaded:
                if action == "merge":
                    should_merge = True
                elif action == "auto_merge" and ext != ".json":
                    cur_lang = _dominant_mono_lang(current_subtitles)
                    new_lang = _dominant_mono_lang(loaded)
                    if cur_lang and new_lang and cur_lang != new_lang:
                        should_merge = True
            elif action == "merge" and current_subtitles:
                should_merge = True

            if should_merge:
                merged, stats = merge_two_subtitles(
                    current_subtitles,
                    loaded,
                    secondary_lang=lang_hint,
                    align_mode=align_mode,
                    time_base=time_base,
                    tolerance_ms=int(tolerance_ms),
                    return_stats=True,
                )
                if STATE.subtitle_path is None:
                    STATE.subtitle_path = path
                return {
                    "ok": True,
                    "merged": True,
                    "file_name": path.name,
                    "file_path": str(path),
                    "file_stem": strip_subtitle_stem_tags(path.name),
                    "subtitles": merged,
                    "warning": warning,
                    "count": len(merged),
                    "matched_count": stats["matched_count"],
                    "unmatched_secondary": stats["unmatched_secondary"],
                    "detected_offset_ms": stats.get("detected_offset_ms", 0),
                    "detected_warp_mode": stats.get("detected_warp_mode", "none"),
                    "detected_drift_ms": stats.get("detected_drift_ms", 0),
                    "detected_fps_ratio": stats.get("detected_fps_ratio", 1.0),
                    "repaired_mismatch_count": stats.get("repaired_mismatch_count", 0),
                    "suspect_mismatch_count": stats.get("suspect_mismatch_count", 0),
                }
            STATE.subtitle_path = path
            result = {
                "ok": True,
                "file_name": path.name,
                "file_path": str(path),
                "file_stem": strip_subtitle_stem_tags(path.name),
                "subtitles": loaded,
                "warning": warning,
                "count": len(loaded),
            }
            if ext == ".json":
                result.update(read_project_styles(path))
            elif ass_original_style:
                result["ass_original_style"] = ass_original_style
            return result
        except Exception as exc:
            return {"ok": False, "error": f"解析字幕文件失败: {exc}"}

    def merge_table_bilingual_rows(
        self,
        subtitles: list[dict[str, Any]],
        tolerance_ms: int = 200,
        time_base: str = "union",
        match_mode: str = "tolerance",
        preview_only: bool = False,
    ) -> dict[str, Any]:
        """Smartly pair & merge separate CN and EN rows inside the current subtitle table."""
        try:
            return merge_internal_bilingual_lines(
                subtitles=subtitles,
                tolerance_ms=int(tolerance_ms),
                time_base=time_base,
                match_mode=match_mode,
                preview_only=bool(preview_only),
            )
        except Exception as exc:
            return {"ok": False, "error": f"合并失败: {exc}"}

    def import_pasted_script(
        self,
        raw_text: str,
        mode: str = "auto_pair",
        merge_into_current: bool = False,
        current_subtitles: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        try:
            parsed = parse_plain_text(raw_text, mode=mode)
            if merge_into_current and current_subtitles:
                sec_lang = "zh" if mode == "zh_only" else ("en" if mode == "en_only" else "auto")
                merged = merge_two_subtitles(
                    current_subtitles, parsed, secondary_lang=sec_lang, align_mode="index"
                )
                return {"ok": True, "subtitles": merged, "count": len(merged)}
            STATE.subtitle_path = None
            return {"ok": True, "subtitles": parsed, "count": len(parsed)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def pick_season_subtitles(self) -> dict[str, Any]:
        from core.season_translate import prepare_season_batch

        if not STATE.window:
            return {"ok": False}
        selected = STATE.window.create_file_dialog(
            DIALOG_OPEN, allow_multiple=True,
            file_types=("字幕文件 (*.srt;*.ass;*.ssa;*.vtt;*.webvtt)",),
        )
        if not selected:
            return {"ok": False, "cancelled": True}
        try:
            return {"ok": True, **prepare_season_batch(list(selected))}
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    def pick_season_output_dir(self, current_dir: str) -> dict[str, Any]:
        if not STATE.window:
            return {"ok": False}
        selected = STATE.window.create_file_dialog(DIALOG_FOLDER, directory=current_dir, allow_multiple=False)
        return {"ok": True, "directory": selected[0]} if selected else {"ok": False, "cancelled": True}

    def stop_season_translation(self) -> dict[str, Any]:
        with STATE.lock:
            if STATE.season_stop is None:
                return {"ok": False}
            STATE.season_stop.set()
        return {"ok": True}

    def start_season_translation(
        self, paths: list[str], output_dir: str, options: dict[str, Any],
    ) -> dict[str, Any]:
        from core.season_translate import prepare_season_batch, translate_season

        try:
            batch = prepare_season_batch(paths)
            directory = Path(output_dir or batch["output_dir"]).resolve()
            if not directory.is_dir():
                raise ValueError("输出文件夹不存在，请重新选择。")
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

        direction = options.get("direction", "en_to_zh")
        if direction not in ("en_to_zh", "zh_to_en"):
            return {"ok": False, "error": "请选择有效的翻译方向。"}
        settings = save_settings(options.get("settings") or {})
        metadata = options.get("film_metadata")
        if settings.get("trans_provider") != "llm" or not isinstance(metadata, dict):
            metadata = {}
        elif not isinstance(metadata.get("episodes"), dict):
            return {"ok": False, "error": "请关联 TMDB 的整季资料。"}
        elif batch["season"] is not None and metadata.get("season") != batch["season"]:
            return {"ok": False, "error": "TMDB 季号和字幕文件名不一致，请重新关联。"}

        stop = threading.Event()
        if not STATE.try_start_task("正在准备整季字幕…", 3, season_stop=stop):
            return {"ok": False, "error": "已有任务正在运行，请等它完成。"}

        def worker() -> None:
            try:
                season_media_name = batch.get("lookup_name") or (batch["files"][0]["name"] if batch["files"] else "")
                manual_mem_override = bool(options.get("manual_memory_override", False))
                result = translate_season(
                    batch["files"], directory, direction=direction, overwrite=bool(options.get("overwrite")),
                    metadata=metadata,
                    config_for=lambda info: _build_trans_cfg(
                        settings, info, media_name=season_media_name, manual_memory_override=manual_mem_override,
                    ),
                    progress=lambda msg, pct: STATE.set_task(True, msg, pct), stop=stop,
                )
                counts = {name: sum(row["status"] == name for row in result["files"])
                          for name in ("done", "partial", "skipped", "failed")}
                remaining = result["total"] - len(result["files"])
                ending = "整季翻译已停止" if result["stopped"] and remaining else "整季翻译结束"
                message = f"{ending}，完成 {counts['done']} 集"
                for key, label in (("partial", "待补译"), ("skipped", "跳过"), ("failed", "失败")):
                    if counts[key]:
                        message += f"，{label} {counts[key]} 集"
                if remaining:
                    message += f"，未处理 {remaining} 集"
                if summary := _review_summary(*result["files"]):
                    message += f"。{summary}"
                if result.get("memory_summary") and (mem_summary := _memory_summary(result["memory_summary"])):
                    message += f"。{mem_summary}"
                if result["files"] and (service_error := result["files"][-1].get("service_error")):
                    message += f"。{service_error}"
                STATE.set_task(False, message, 100, result=result)
            except Exception as exc:
                STATE.set_task(False, "整季翻译失败", 100, error=str(exc))

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True}

    def start_ai_workflow(
        self,
        workflow_type: str,
        current_subtitles: list[dict[str, Any]],
        options: dict[str, Any],
    ) -> dict[str, Any]:
        """
        workflow_type:
          - 'translate_only': Translate existing subtitles (en->zh or zh->en)
        """
        # Always persist user settings FIRST so API Keys/Agent prompts are never lost.
        settings = save_settings(options.get("settings") or {})

        if workflow_type != "translate_only":
            return {"ok": False, "error": "当前仅支持字幕翻译任务。"}

        if STATE.is_task_running():
            return {"ok": False, "error": "已有 AI 任务正在运行中，请稍候…"}

        if not STATE.try_start_task("正在启动 AI 翻译助手…", 3):
            return {"ok": False, "error": "已有 AI 任务正在运行中，请稍候…"}

        def worker() -> None:
            try:
                from core.media_ai import TranslationStats, translate_subtitles

                STATE.set_task(True, "正在启动 AI 翻译助手…", 5)
                subs = list(current_subtitles)
                translation_stats: TranslationStats = {}

                direction = options.get("direction", "en_to_zh")
                overwrite = bool(options.get("overwrite", False))
                trans_cfg = _build_trans_cfg(
                    settings,
                    options.get("film_metadata"),
                    media_name=str(options.get("media_name") or ""),
                    manual_memory_override=bool(options.get("manual_memory_override", False)),
                )
                subs = translate_subtitles(
                    subs,
                    direction=direction,
                    overwrite_existing=overwrite,
                    config=trans_cfg,
                    progress=lambda msg, pct: STATE.set_task(True, msg, pct),
                    stats=translation_stats,
                )

                message = f"AI 翻译完成，共 {len(subs)} 句字幕"
                if translation_stats:
                    message += f"，已翻译 {translation_stats['translated']} 句"
                if summary := _review_summary(translation_stats):
                    message += f"，{summary}"
                if mem_summary := _memory_summary(translation_stats):
                    message += f"，{mem_summary}"
                if translation_stats.get("missing"):
                    message += f"，仍有 {translation_stats['missing']} 句未收到完整译文"
                if translation_stats.get("service_error"):
                    message += f"。{translation_stats['service_error']}"
                STATE.set_task(
                    False,
                    message,
                    100,
                    result={"subtitles": subs},
                )
            except Exception as exc:
                _report_failure(exc)
                STATE.set_task(False, "", 0, error=str(exc))

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True}

    def translate_single_row(
        self, text: str, direction: str = "en_to_zh"
    ) -> dict[str, Any]:
        from core.media_ai import translate_subtitles

        settings = load_settings()
        dummy = [
            {
                "id": 1,
                "start_ms": 0,
                "end_ms": 2000,
                "en": text if direction == "en_to_zh" else "",
                "zh": text if direction == "zh_to_en" else "",
            }
        ]
        try:
            res = translate_subtitles(
                dummy,
                direction=direction,
                overwrite_existing=True,
                config=_build_trans_cfg(settings),
            )
            target_field = "zh" if direction == "en_to_zh" else "en"
            translated = res[0].get(target_field, "")
            if not translated:
                return {"ok": False, "error": "未收到完整译文，请重试"}
            return {"ok": True, "translated": translated}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ---------- Translation Memory (Prior-Season Learning) ----------

    def list_translation_memories(self) -> dict[str, Any]:
        try:
            with _open_memory_store() as store:
                return {"ok": True, "memories": store.list_memories(), "warning": store.warning}
        except Exception as exc:
            _report_failure(exc)
            return {"ok": False, "error": f"读取翻译记忆库列表失败：{exc}", "memories": []}

    def get_translation_memory_detail(
        self,
        memory_id: str,
        query: str = "",
        term_status: str = "all",
        example_filter: str = "all",
        limit: int = 80,
        offset: int = 0,
    ) -> dict[str, Any]:
        try:
            with _open_memory_store() as store:
                detail = store.get_memory_detail(
                    memory_id,
                    query=query,
                    term_status=term_status,
                    example_filter=example_filter,
                    limit=limit,
                    offset=offset,
                )
                return {"ok": True, **detail}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def create_translation_memory(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = payload or {}
        try:
            with _open_memory_store() as store:
                mem = store.create_memory(
                    name=str(data.get("name") or ""),
                    series_title=str(data.get("series_title") or ""),
                    tmdb_id=data.get("tmdb_id") if isinstance(data.get("tmdb_id"), int) else None,
                    tmdb_kind=str(data.get("tmdb_kind") or "tv"),
                    season_hint=data.get("season_hint") if isinstance(data.get("season_hint"), int) else None,
                    foreign_lang=str(data.get("foreign_lang") or ""),
                    zh_variant=str(data.get("zh_variant") or "zh-CN"),
                )
                return {"ok": True, "memory": mem, "memories": store.list_memories()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def update_translation_memory(self, memory_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with _open_memory_store() as store:
                mem = store.update_memory(memory_id, payload or {})
                return {"ok": True, "memory": mem, "memories": store.list_memories()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def delete_translation_memory(self, memory_id: str) -> dict[str, Any]:
        try:
            with _open_memory_store() as store:
                deleted = store.delete_memory(memory_id)
                memories = store.list_memories()
            cur = load_settings()
            if cur.get("trans_memory_id") == memory_id:
                save_settings({"trans_memory_id": "", "trans_memory_enabled": False})
            return {"ok": True, "deleted": deleted, "memories": memories}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def check_memory_series_match(self, memory_id: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        ctx = context or {}
        try:
            from core.translation_memory import extract_tmdb_identity

            tmdb_id, _kind, series_title = extract_tmdb_identity(ctx.get("film_metadata"))
            if not tmdb_id and isinstance(ctx.get("tmdb_id"), int):
                tmdb_id = ctx["tmdb_id"]
            if not series_title:
                series_title = str(ctx.get("series_title") or "")
            media_name = str(ctx.get("media_name") or "") or (STATE.video_path.name if STATE.video_path else "")
            with _open_memory_store() as store:
                res = store.check_series_compatibility(
                    memory_id,
                    tmdb_id=tmdb_id,
                    series_title=series_title,
                    media_name=media_name,
                    manual_override=bool(ctx.get("manual_override", False)),
                )
                return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "compatible": False, "message": str(exc)}

    def pick_memory_import_files(self, memory_id: str) -> dict[str, Any]:
        if not STATE.window:
            return {"ok": False}
        selected = STATE.window.create_file_dialog(
            DIALOG_OPEN,
            allow_multiple=True,
            file_types=("参考字幕文件 (*.srt;*.ass;*.ssa;*.vtt;*.webvtt)",),
        )
        if not selected:
            return {"ok": False, "cancelled": True}
        return self.preview_memory_import_paths(memory_id, list(selected))

    def preview_memory_import_paths(
        self,
        memory_id: str,
        paths: list[str],
        manual_pairs: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        try:
            with _open_memory_store() as store:
                plan = store.plan_import_files(memory_id, list(paths or []), manual_pairs=manual_pairs)
                return {"ok": True, **plan}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def stop_memory_task(self) -> dict[str, Any]:
        return self.stop_season_translation()

    def start_memory_import(self, memory_id: str, plan_items: list[dict[str, Any]]) -> dict[str, Any]:
        if not memory_id:
            return {"ok": False, "error": "请先选择或新建一个翻译记忆库。"}
        if not isinstance(plan_items, list) or not plan_items:
            return {"ok": False, "error": "没有待导入的字幕文件。"}
        stop = threading.Event()
        if not STATE.try_start_task("正在本地导入参考字幕…", 3, season_stop=stop):
            return {"ok": False, "error": "已有后台任务正在运行中，请稍候…"}

        def worker() -> None:
            try:
                with _open_memory_store() as store:
                    res = store.import_planned_items(
                        memory_id,
                        plan_items,
                        progress=lambda msg, pct: STATE.set_task(True, msg, pct),
                        stop=stop,
                    )
                    memories = store.list_memories()
                parts = [f"导入 {res['imported_files']} 项"]
                if res["added_active"]:
                    parts.append(f"新增有效对白 {res['added_active']} 条")
                if res["added_pending"]:
                    parts.append(f"待核对 {res['added_pending']} 条")
                if res["skipped_files"]:
                    parts.append(f"跳过 {res['skipped_files']} 项")
                if res["failed_files"]:
                    parts.append(f"失败 {res['failed_files']} 项")
                prefix = "参考字幕导入已停止：" if res["stopped"] else "参考字幕本地导入完成："
                msg = prefix + "，".join(parts)
                STATE.set_task(
                    False,
                    msg,
                    100,
                    result={"kind": "memory_import", "memories": memories, **res},
                )
            except Exception as exc:
                _report_failure(exc)
                STATE.set_task(False, "", 0, error=f"导入参考字幕失败：{exc}")

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True}

    def estimate_memory_analysis(self, memory_id: str, settings: dict[str, Any] | None = None) -> dict[str, Any]:
        merged = load_settings()
        if isinstance(settings, dict):
            merged.update({k: v for k, v in settings.items() if k not in _SECRET_FIELDS or v != _SAVED_SECRET})
        trans_cfg = _build_trans_cfg(merged)
        try:
            if trans_cfg.get("provider") == "llm":
                from core.media_ai import _llm_settings

                _llm_settings(trans_cfg)
            with _open_memory_store() as store:
                est = store.estimate_memory_analysis(memory_id, trans_cfg)
                return {"ok": True, **est}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def start_memory_analysis(self, memory_id: str, settings: dict[str, Any] | None = None) -> dict[str, Any]:
        merged = save_settings(settings or {}) if settings else load_settings()
        trans_cfg = _build_trans_cfg(merged)
        if trans_cfg.get("provider") != "llm":
            return {"ok": False, "error": "免配置免费引擎不支持 AI 分析学习，请先切换为 AI 影视精翻 Agent。"}
        stop = threading.Event()
        if not STATE.try_start_task("正在启动前季字幕 AI 分析学习…", 3, season_stop=stop):
            return {"ok": False, "error": "已有后台任务正在运行中，请稍候…"}

        def worker() -> None:
            try:
                with _open_memory_store() as store:
                    res = store.analyze_memory_with_llm(
                        memory_id,
                        trans_cfg,
                        progress=lambda msg, pct: STATE.set_task(True, msg, pct),
                        stop=stop,
                    )
                    memories = store.list_memories()
                parts = [f"完成 {res['completed_batches']}/{res['total_batches']} 批"]
                if res["saved_terms"]:
                    parts.append(f"建议术语 {res['saved_terms']} 条")
                if res["saved_conflicts"]:
                    parts.append(f"发现冲突译名 {res['saved_conflicts']} 条")
                if res["saved_relationships"]:
                    parts.append(f"人物关系 {res['saved_relationships']} 条")
                if res["failed_batches"]:
                    parts.append(f"失败 {res['failed_batches']} 批（已保留已完成结果）")
                prefix = "AI 分析学习已停止：" if res["stopped"] else "AI 分析学习完成："
                msg = prefix + "，".join(parts)
                STATE.set_task(
                    False,
                    msg,
                    100,
                    result={"kind": "memory_analysis", "memories": memories, **res},
                )
            except Exception as exc:
                _report_failure(exc)
                STATE.set_task(False, "", 0, error=str(exc))

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True}

    def upsert_memory_term(self, memory_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        data = payload or {}
        try:
            with _open_memory_store() as store:
                mem = store.upsert_term(
                    memory_id,
                    source_term=str(data.get("source_term") or ""),
                    target_term=str(data.get("target_term") or ""),
                    category=str(data.get("category") or "term"),
                    aliases=data.get("aliases") if isinstance(data.get("aliases"), list) else None,
                    context_note=str(data.get("context_note") or ""),
                    status=str(data.get("status") or "confirmed"),
                    origin="manual",
                    is_ambiguous=bool(data.get("is_ambiguous", False)),
                    term_id=int(data["term_id"]) if data.get("term_id") is not None else None,
                )
                return {"ok": True, "memory": mem, "memories": store.list_memories()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def update_memory_term_status(
        self, memory_id: str, term_id: int, status: str, target_term: str | None = None
    ) -> dict[str, Any]:
        try:
            with _open_memory_store() as store:
                mem = store.update_term_status(memory_id, int(term_id), status, target_term=target_term)
                return {"ok": True, "memory": mem, "memories": store.list_memories()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def delete_memory_term(self, memory_id: str, term_id: int) -> dict[str, Any]:
        try:
            with _open_memory_store() as store:
                mem = store.delete_term(memory_id, int(term_id))
                return {"ok": True, "memory": mem, "memories": store.list_memories()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def upsert_memory_relationship(self, memory_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        data = payload or {}
        try:
            with _open_memory_store() as store:
                mem = store.upsert_relationship(
                    memory_id,
                    speaker=str(data.get("speaker") or ""),
                    addressee=str(data.get("addressee") or ""),
                    address_term=str(data.get("address_term") or ""),
                    relation=str(data.get("relation") or ""),
                    politeness=str(data.get("politeness") or ""),
                    scene_note=str(data.get("scene_note") or ""),
                    status=str(data.get("status") or "confirmed"),
                    origin="manual",
                    rel_id=int(data["rel_id"]) if data.get("rel_id") is not None else None,
                )
                return {"ok": True, "memory": mem, "memories": store.list_memories()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def delete_memory_relationship(self, memory_id: str, rel_id: int) -> dict[str, Any]:
        try:
            with _open_memory_store() as store:
                mem = store.delete_relationship(memory_id, int(rel_id))
                return {"ok": True, "memory": mem, "memories": store.list_memories()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def update_memory_example_status(self, memory_id: str, example_id: int, review_status: str) -> dict[str, Any]:
        try:
            with _open_memory_store() as store:
                mem = store.update_example_status(memory_id, int(example_id), review_status)
                return {"ok": True, "memory": mem, "memories": store.list_memories()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def preview_export_names(
        self,
        lang_mode: str,
        subtitles: list[dict[str, Any]],
        custom_stem: str = "",
        naming_style: str | None = None,
        resolution: str = "1080p",
        subtitle_name: str | None = None,
        subtitle_path: str | None = None,
        tmdb_metadata: dict[str, Any] | None = None,
        default_stem: str = "",
    ) -> dict[str, Any]:
        settings = load_settings()
        eff_style = normalize_naming_style(
            naming_style if naming_style is not None else settings.get("export_naming_style")
        )
        sub_path = STATE.subtitle_path if subtitle_path is None else (subtitle_path or None)
        sub_name = "" if subtitle_name is None else subtitle_name
        auto_stem, auto_source = resolve_export_stem(
            video_path=STATE.video_path,
            subtitle_path=sub_path,
            subtitle_name=sub_name,
            tmdb_metadata=tmdb_metadata,
            default_stem=default_stem,
        )
        stem, source = resolve_export_stem(
            custom_stem=custom_stem,
            video_path=STATE.video_path,
            subtitle_path=sub_path,
            subtitle_name=sub_name,
            tmdb_metadata=tmdb_metadata,
            default_stem=default_stem,
        )
        suffix = _resolve_export_lang_suffix(lang_mode, subtitles, settings, naming_style=eff_style)
        style_suffixes = {
            st: _resolve_export_lang_suffix(lang_mode, subtitles, settings, naming_style=st)
            for st in EXPORT_NAMING_STYLES
        }
        return {
            "ok": True,
            "auto_stem": auto_stem,
            "auto_source": auto_source,
            "stem": stem,
            "source": source,
            "naming_style": eff_style,
            "suffix": suffix,
            "style_suffixes": style_suffixes,
            "files": {
                "ass": build_export_filename(stem, "ass", suffix, naming_style=eff_style),
                "srt": build_export_filename(stem, "srt", suffix, naming_style=eff_style),
                "sup": build_export_filename(stem, "sup", suffix, naming_style=eff_style, resolution=resolution),
                "project": build_export_filename(stem, "project", "", naming_style=eff_style),
            },
        }

    def export_subtitle_dialog(
        self,
        fmt: str,
        lang_mode: str,
        subtitles: list[dict[str, Any]],
        style: dict[str, Any],
        default_stem: str = "",
        ink: list[Any] | None = None,
        ass_original_style: dict[str, Any] | None = None,
        naming_style: str | None = None,
        custom_stem: str = "",
        subtitle_name: str | None = None,
        subtitle_path: str | None = None,
        tmdb_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        fmt: 'ass' | 'srt' | 'project'
        lang_mode: 'bilingual' | 'zh_only' | 'en_only'
        """
        if not STATE.window:
            return {"ok": False}

        settings = load_settings()
        eff_style = normalize_naming_style(
            naming_style if naming_style is not None else settings.get("export_naming_style")
        )
        suffix_label = _resolve_export_lang_suffix(lang_mode, subtitles, settings, naming_style=eff_style)
        sub_path = STATE.subtitle_path if subtitle_path is None else (subtitle_path or None)
        sub_name = "" if subtitle_name is None else subtitle_name
        stem, _ = resolve_export_stem(
            custom_stem=custom_stem,
            video_path=STATE.video_path,
            subtitle_path=sub_path,
            subtitle_name=sub_name,
            tmdb_metadata=tmdb_metadata,
            default_stem=default_stem,
        )
        default_dir = _resolve_default_export_dir(str(sub_path) if sub_path else None)

        if fmt == "ass":
            ext = ".ass"
            ftypes = ("ASS 特效双语字幕 (*.ass)", "所有文件 (*.*)")
            suggested = build_export_filename(stem, "ass", suffix_label, naming_style=eff_style)
        elif fmt == "srt":
            ext = ".srt"
            ftypes = ("SRT 通用字幕 (*.srt)", "所有文件 (*.*)")
            suggested = build_export_filename(stem, "srt", suffix_label, naming_style=eff_style)
        else:
            ext = ".ebsub.json"
            ftypes = ("EasySub 项目工程 (*.json)", "所有文件 (*.*)")
            suggested = build_export_filename(stem, "project", "", naming_style=eff_style)

        save_target = STATE.window.create_file_dialog(
            DIALOG_SAVE,
            directory=default_dir,
            save_filename=suggested,
            file_types=ftypes,
        )
        if not save_target:
            return {"ok": False, "cancelled": True}

        out_path = Path(save_target if isinstance(save_target, str) else save_target[0])
        if out_path.suffix.lower() not in (".ass", ".srt", ".json"):
            out_path = Path(str(out_path) + ext)

        try:
            if fmt == "ass":
                content = export_ass(subtitles, style=style, lang_mode=lang_mode, title=stem, ink=ink)
                # UTF-8 with BOM ensures 100% Chinese compatibility in PotPlayer, MPC-HC, Aegisub & Windows
                out_path.write_text(content, encoding="utf-8-sig")
            elif fmt == "srt":
                content = export_srt(
                    subtitles, order=style.get("order", "zh_top"), lang_mode=lang_mode
                )
                out_path.write_text(content, encoding="utf-8-sig")
            else:
                payload = {"style": style, "subtitles": subtitles}
                if ass_original_style:
                    payload["ass_original_style"] = ass_original_style
                out_path.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            STATE.last_export_dir = out_path.parent
            return {"ok": True, "saved_path": str(out_path)}
        except Exception as exc:
            return {"ok": False, "error": f"导出保存失败: {exc}"}

    def pick_vsfiltermod_dll(self) -> dict[str, Any]:
        if not STATE.window:
            return {"ok": False}
        selected = STATE.window.create_file_dialog(
            DIALOG_OPEN,
            allow_multiple=False,
            file_types=("VSFilterMod 插件 (*.dll)",),
        )
        if not selected:
            return {"ok": False, "cancelled": True}
        try:
            from core.sup_export import validate_vsfiltermod_dll

            path = str(validate_vsfiltermod_dll(selected if isinstance(selected, str) else selected[0]))
            save_settings({"sup_vsfiltermod_dll": path})
            return {"ok": True, "path": path}
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    def export_current_to_sup_dialog(
        self,
        lang_mode: str,
        subtitles: list[dict[str, Any]],
        style: dict[str, Any],
        resolution: str = "1080p",
        fps: str = "23.976",
        default_stem: str = "",
        ink: list[Any] | None = None,
        renderer: str = "libass",
        naming_style: str | None = None,
        custom_stem: str = "",
        subtitle_name: str | None = None,
        subtitle_path: str | None = None,
        tmdb_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Export current editor subtitles + style directly into a Blu-ray PGS .sup file."""
        if not STATE.window:
            return {"ok": False}
        if STATE.is_task_running():
            return {"ok": False, "error": "后台已有任务正在运行中，请稍候…"}
        if not subtitles:
            return {"ok": False, "error": "当前字幕列表为空，请先输入或导入字幕！"}
        if any(row.get("motion") and (
            (lang_mode != "en_only" and row.get("zh")) or (lang_mode != "zh_only" and row.get("en"))
        ) for row in subtitles):
            return {"ok": False, "error": "跟随标注的动态位置请使用 ASS 导出"}
        settings = load_settings()
        dll = settings.get("sup_vsfiltermod_dll") if renderer == "vsfiltermod" else None

        eff_style = normalize_naming_style(
            naming_style if naming_style is not None else settings.get("export_naming_style")
        )
        suffix_label = _resolve_export_lang_suffix(lang_mode, subtitles, settings, naming_style=eff_style)
        sub_path = STATE.subtitle_path if subtitle_path is None else (subtitle_path or None)
        sub_name = "" if subtitle_name is None else subtitle_name
        stem, _ = resolve_export_stem(
            custom_stem=custom_stem,
            video_path=STATE.video_path,
            subtitle_path=sub_path,
            subtitle_name=sub_name,
            tmdb_metadata=tmdb_metadata,
            default_stem=default_stem,
        )
        default_dir = _resolve_default_export_dir(str(sub_path) if sub_path else None)
        suggested = build_export_filename(
            stem, "sup", suffix_label, naming_style=eff_style, resolution=resolution
        )

        save_target = STATE.window.create_file_dialog(
            DIALOG_SAVE,
            directory=default_dir,
            save_filename=suggested,
            file_types=("蓝光原盘图形字幕 (*.sup)", "所有文件 (*.*)"),
        )
        if not save_target:
            return {"ok": False, "cancelled": True}

        out_path = Path(save_target if isinstance(save_target, str) else save_target[0])
        if out_path.suffix.lower() != ".sup":
            out_path = Path(str(out_path) + ".sup")
        STATE.last_export_dir = out_path.parent
        if not STATE.try_start_task("正在启动蓝光 PGS (.sup) 图形字幕压制引擎…", 2):
            return {"ok": False, "error": "后台已有任务正在运行中，请稍候…"}

        def worker() -> None:
            try:
                from core.sup_export import export_editor_subtitles_to_sup

                STATE.set_task(True, "正在启动蓝光 PGS (.sup) 图形字幕压制引擎…", 4)
                res = export_editor_subtitles_to_sup(
                    subtitles=subtitles,
                    style=style,
                    lang_mode=lang_mode,
                    out_sup_path=out_path,
                    resolution=resolution,
                    fps=fps,
                    title=stem,
                    progress=lambda msg, pct: STATE.set_task(True, msg, pct),
                    ink=ink,
                    renderer=renderer,
                    vsfiltermod_dll=dll,
                )
                message = f"SUP 导出完成！({res['events_written']} 幕, {res['file_size_mb']} MB) ➔ {out_path.name}"
                STATE.set_task(
                    False,
                    message + _sup_font_warning(set(res["missing_fonts"])),
                    100,
                    result={"sup_done": True, "saved_path": str(out_path), "details": res},
                )
            except Exception as exc:
                _report_failure(exc)
                STATE.set_task(False, "", 0, error=f"SUP 压制失败: {exc}")

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True}

    def pick_and_convert_ass_to_sup(
        self,
        resolution: str = "1080p",
        fps: str = "23.976",
        renderer: str = "libass",
    ) -> dict[str, Any]:
        """Pick 1 or multiple local .ass/.ssa files and convert them directly into .sup files!"""
        if not STATE.window:
            return {"ok": False}
        if STATE.is_task_running():
            return {"ok": False, "error": "后台已有任务正在运行中，请稍候…"}
        dll = load_settings().get("sup_vsfiltermod_dll") if renderer == "vsfiltermod" else None

        selected = STATE.window.create_file_dialog(
            DIALOG_OPEN,
            allow_multiple=True,
            file_types=("ASS 特效字幕 (*.ass;*.ssa)", "所有文件 (*.*)"),
        )
        if not selected:
            return {"ok": False, "cancelled": True}

        ass_files = [Path(p) for p in selected]

        # If single file picked, let user confirm/choose output .sup path; if batch, save alongside each .ass!
        single_out_path: Path | None = None
        if len(ass_files) == 1:
            src = ass_files[0]
            save_target = STATE.window.create_file_dialog(
                DIALOG_SAVE,
                directory=str(src.parent),
                save_filename=f"{src.stem}.sup",
                file_types=("蓝光原盘图形字幕 (*.sup)", "所有文件 (*.*)"),
            )
            if not save_target:
                return {"ok": False, "cancelled": True}
            single_out_path = Path(
                save_target if isinstance(save_target, str) else save_target[0]
            )
            if single_out_path.suffix.lower() != ".sup":
                single_out_path = Path(str(single_out_path) + ".sup")
        if not STATE.try_start_task("正在读取 ASS 文件…", 2):
            return {"ok": False, "error": "后台已有任务正在运行中，请稍候…"}

        def worker() -> None:
            try:
                from core.sup_export import convert_ass_file_to_sup

                total_files = len(ass_files)
                converted_paths: list[str] = []
                missing_fonts: set[str] = set()
                for idx, src_ass in enumerate(ass_files):
                    target_sup = (
                        single_out_path
                        if (total_files == 1 and single_out_path is not None)
                        else src_ass.with_suffix(".sup")
                    )

                    def sub_prog(msg: str, pct: int, i: int = idx, name: str = src_ass.name) -> None:
                        overall = int(((i * 100) + pct) / total_files)
                        prefix = f"[{i + 1}/{total_files}] {name} · " if total_files > 1 else ""
                        STATE.set_task(True, prefix + msg, max(3, min(99, overall)))

                    res = convert_ass_file_to_sup(
                        ass_path=src_ass,
                        out_sup_path=target_sup,
                        resolution=resolution,
                        fps=fps,
                        progress=sub_prog,
                        renderer=renderer,
                        vsfiltermod_dll=dll,
                    )
                    converted_paths.append(res["saved_path"])
                    missing_fonts.update(res["missing_fonts"])

                summary = (
                    f"已成功转换生成：{Path(converted_paths[0]).name}"
                    if total_files == 1
                    else f"批量转换完成！共成功生成 {total_files} 个蓝光 .SUP 文件"
                )
                STATE.set_task(
                    False,
                    summary + _sup_font_warning(missing_fonts),
                    100,
                    result={
                        "sup_done": True, "converted_paths": converted_paths,
                        "missing_fonts": sorted(missing_fonts),
                    },
                )
            except Exception as exc:
                _report_failure(exc)
                STATE.set_task(False, "", 0, error=f"ASS 转 SUP 失败: {exc}")

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "started": True, "file_count": len(ass_files)}


def bind_drag_and_drop(window: webview.Window, api: DesktopBridgeApi) -> None:
    """Bind native file drag-and-drop onto WebView2 window so users can drag MP4/SRT straight in!"""
    try:
        from webview.dom import DOMEventHandler

        def on_drop(e: dict[str, Any]) -> None:
            files = e.get("dataTransfer", {}).get("files", [])
            paths = [f.get("pywebviewFullPath") or f.get("path") for f in files]
            paths = [p for p in paths if p]
            # Queue first media file, then all dropped subtitle files in order so dragging
            # two single-language subtitles at once loads the first and auto-merges the second.
            media = next((p for p in paths if Path(p).suffix.lower() not in SUBTITLE_EXTS), None)
            subtitles_dropped = [p for p in paths if Path(p).suffix.lower() in SUBTITLE_EXTS]
            if media:
                window.evaluate_js(f"window.onNativeFileDropped('video', {json.dumps(media)})")
            for full_path in subtitles_dropped:
                window.evaluate_js(f"window.onNativeFileDropped('subtitle', {json.dumps(full_path)})")

        window.dom.document.events.dragover += DOMEventHandler(
            lambda e: None, prevent_default=True
        )
        window.dom.document.events.drop += DOMEventHandler(
            on_drop, prevent_default=True, stop_propagation=True
        )
    except Exception:
        pass

    # Warm up numpy / httpx / PIL in background AFTER window is visible so first click is instant
    def _warm_heavy_modules() -> None:
        import time

        time.sleep(1.2)
        try:
            import core.media_ai  # noqa: F401
            import core.sup_export  # noqa: F401
        except Exception:
            pass

    threading.Thread(target=_warm_heavy_modules, daemon=True).start()


def main() -> None:
    port = start_local_server()
    STATE.server_port = port
    api = DesktopBridgeApi()
    theme = resolve_theme(load_settings())

    window = webview.create_window(
        title="EasySub Studio · 傻瓜双语字幕工坊",
        url=f"http://127.0.0.1:{port}/index.html?theme={theme}",
        js_api=api,
        width=1440,
        height=900,
        min_size=(1120, 720),
        background_color="#131A2B" if theme == "dark" else "#E8EEFB",
        text_select=True,
    )
    STATE.window = window

    def on_shown(*_: Any) -> None:
        set_window_icon()
        paint_title_bar(theme, "#131A2B" if theme == "dark" else "#DFE6F8")

    window.events.shown += on_shown
    webview.start(
        func=lambda: bind_drag_and_drop(window, api),
        debug=False,
        storage_path=str(WEBVIEW_STORAGE_DIR),
    )


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if os.name == "nt":
        try:
            import ctypes

            # Own taskbar identity instead of being grouped under python.exe
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("EasySub.Studio")
        except Exception:
            pass
    try:
        main()
    except Exception as exc:
        _report_failure(exc)
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None, f"启动失败（{type(exc).__name__}），请检查 {USER_DATA_DIR / 'easysub.log'}",
                "EasySub Studio", 0x10,
            )
        raise
