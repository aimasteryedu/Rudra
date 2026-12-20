"""RUDRA-AI Unified Hub Backend.

Interconnects:
  1. RUDRA-AI Desktop Automation Engine & Brain (powered by Freefall 0.3.0 core, all features intact)
  2. Rudra EYE v0.4.0 Live 3D Globe & MCP Server (all features intact)
  3. Smart Intent Router (auto-operates Rudra EYE like Google Maps on mobile,
     or RUDRA-AI desktop automation, or hybrid 24/7 scheduled workflows)
  4. Persistent SQLite 24/7 Automation Queue & Scheduler (runs headless on Linux VPS)
  5. Remote Node Pairing & Mobile PWA Relay (QR code pairing + LAN/VPS access)

Security:
  - Session token protects all desktop/hub API requests
  - Pairing tokens expire after 10 minutes and issue scoped device bearer tokens
  - API keys use Windows DPAPI encryption (or in-memory session) and are NEVER written plaintext
  - Secrets are scrubbed from logs, SSE events, history, and API errors
"""
from __future__ import annotations

from http.cookies import SimpleCookie

from rudra_workspace import CLIENTS, WorkspaceHub

import base64
import ctypes
import hashlib
import ctypes.wintypes as wintypes
import datetime as dt
import io
import ipaddress
import json
import mimetypes
import os
import queue
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import tempfile
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

_speech_lock = threading.Lock()


def piper_audio(text):
    if not text.strip() or not _speech_lock.acquire(blocking=False):
        raise ValueError("Empty text or speech busy")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "voice.wav"
            subprocess.run([os.getenv("RUDRA_PIPER_BIN", "piper"), "-m",
                            os.environ["RUDRA_PIPER_MODEL"], "-f", str(wav)],
                           input=text[:2000].encode("utf-8"), stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=40, check=True,
                           env={**os.environ, "PYTHONUTF8": "1"})
            if not 44 < wav.stat().st_size <= 12 * 1024 * 1024:
                raise ValueError("Invalid voice size")
            data = wav.read_bytes()
            if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
                raise ValueError("Invalid WAV")
            return data
    finally:
        _speech_lock.release()


# ---------- Paths & Platform ----------

IS_WINDOWS = sys.platform == "win32"
RUDRA_DIR = Path(__file__).resolve().parent
UI_DIR = RUDRA_DIR / "ui"
ASSETS_DIR = RUDRA_DIR / "assets"
RUDRA_EYE_DIR = (Path(sys.executable).parent if getattr(sys, "frozen", False) else RUDRA_DIR) / "rudra-eye"

HOME = Path.home()
DATA_DIR = Path(os.environ.get("RUDRA_DATA_DIR", str(HOME / ".rudra-ai")))
DB_PATH = DATA_DIR / "rudra.db"
VAULT_PATH = DATA_DIR / "rudra-vault.json"
STUDIO_LOG = DATA_DIR / "rudra.log"

# Freefall 0.3.0 paths (Windows MSI default, or Linux/PATH fallback)
FREEFALL_ROOT = Path(os.environ.get("FREEFALL_ROOT", str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Freefall")))
if IS_WINDOWS:
    BRAIN_PYTHON = FREEFALL_ROOT / "brain" / "python" / "python.exe"
    WINDOWS_CLIENT = FREEFALL_ROOT / "bin" / "freefall-windows.exe"
else:
    BRAIN_PYTHON = Path(shutil.which("python3") or sys.executable)
    WINDOWS_CLIENT = Path(shutil.which("freefall-linux") or "")

FREEFALL_DATA_DIR = HOME / ".freefall"
FREEFALL_CONFIG_DIR = HOME / ".config" / "freefall"
FREEFALL_CONFIG_PATH = FREEFALL_CONFIG_DIR / "config.toml"
FREEFALL_CONSENT_PATH = FREEFALL_DATA_DIR / "client-consent.json"

FREELMAPI_DEFAULT_BASE_URL = "http://127.0.0.1:31415/v1"
FREELMAPI_SETTINGS_PATH = DATA_DIR / "freellmapi.json"
CUSTOM_PROVIDERS_PATH = DATA_DIR / "custom-providers.json"
CUSTOM_KEY_ENV_RE = re.compile(r"^RUDRA_CUSTOM_[A-Z0-9_]{3,48}_API_KEY$")
DEFAULT_ANTHROPIC_BASE_URL = "https://api.anthropic.com/v1"
DEFAULT_OPENAI_COMPAT_BASE_URL = "http://localhost:8000/v1"
DEFAULT_ANTHROPIC_KEY_ENVS = ["ANTHROPIC_API_KEY", "CLAUDE_API_KEY"]
DEFAULT_OPENAI_COMPAT_KEY_ENVS = ["OPENAI_COMPATIBLE_API_KEY"]


def is_custom_key_env(env_name: str) -> bool:
    return bool(CUSTOM_KEY_ENV_RE.match(str(env_name or "")))


def _custom_is_loopback(host: str | None) -> bool:
    if not host:
        return False
    name = str(host).strip("[]").lower().rstrip(".")
    if name == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def custom_profile_kind(raw: Any) -> str:
    k = str(raw or "").strip().lower().replace("_", "-")
    if k in ("anthropic", "anthropic-compatible", "claude", "claude-compatible"):
        return "anthropic"
    return "openai"


def custom_profile_vendor(profile: dict[str, Any]) -> str:
    return "anthropic" if custom_profile_kind(profile.get("kind")) == "anthropic" else "openai-compatible"


def custom_profile_spec(profile: dict[str, Any]) -> str:
    return f"{custom_profile_vendor(profile)}:{str(profile.get('model') or '').strip()}"


def custom_key_env_for_id(pid: str) -> str:
    safe = re.sub(r"[^A-Z0-9]+", "_", str(pid or "").upper()).strip("_")
    if not safe:
        safe = secrets.token_hex(4).upper()
    return f"RUDRA_CUSTOM_{safe[:40]}_API_KEY"


def normalize_custom_base_url(kind: str, url: Any) -> tuple[str, str]:
    """Validate a custom endpoint URL without accepting embedded credentials."""
    raw = str(url or "").strip().rstrip("/")
    if not raw:
        return "", "Base URL is required."
    if any(c in raw for c in ("\r", "\n", "\t", " ")):
        return "", "Base URL must not contain spaces or newlines."
    if not re.match(r"^https?://", raw, re.I):
        first = raw.split("/", 1)[0]
        host_part = first[1:].split("]", 1)[0] if first.startswith("[") else first.split(":", 1)[0]
        raw = ("http://" if _custom_is_loopback(host_part) else "https://") + raw
    try:
        parts = urllib.parse.urlsplit(raw)
        host = parts.hostname
        _ = parts.port
    except ValueError:
        return "", "Base URL is not a valid URL."
    if not host or parts.scheme not in ("http", "https"):
        return "", "Base URL must start with http:// or https://."
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return "", "Base URL must not contain credentials; save the API key in the vault instead."
    allow_cleartext = os.environ.get("FREEFALL_ALLOW_CLEARTEXT_BASE_URL") == "1"
    if parts.scheme == "http" and not _custom_is_loopback(host) and not allow_cleartext:
        return "", "Remote custom endpoints must use https://. Cleartext http:// is allowed only for loopback (localhost/127.0.0.1/::1), or for a trusted LAN with FREEFALL_ALLOW_CLEARTEXT_BASE_URL=1 set before launching RUDRA-AI."
    path = parts.path.rstrip("/")
    kind_n = custom_profile_kind(kind)
    if kind_n == "anthropic":
        for suffix in ("/messages", "/models"):
            if path.endswith(suffix):
                path = path[: -len(suffix)].rstrip("/")
    else:
        for suffix in ("/chat/completions", "/models"):
            if path.endswith(suffix):
                path = path[: -len(suffix)].rstrip("/")
    if not path:
        path = "/v1"
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, "", "")), ""

RUDRA_EYE_PORT = int(os.environ.get("RUDRA_EYE_PORT") or os.environ.get("RUDRA_GEV_PORT", "4173"))
RUDRA_EYE_HOST = os.environ.get("RUDRA_EYE_HOST") or os.environ.get("RUDRA_GEV_HOST", "127.0.0.1")
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")

# ---------- Catalogs & Presets ----------

PROVIDER_KEY_MAP = [
    ("openrouter", "OPENROUTER_API_KEY", "OpenRouter", "One key for Claude, GPT, Gemini, DeepSeek & more"),
    ("openai", "OPENAI_API_KEY", "OpenAI", "GPT responses, Realtime, gpt-6-luna decider & STT"),
    ("anthropic", "ANTHROPIC_API_KEY", "Anthropic", "Direct Claude Messages API"),
    ("gemini", "GEMINI_API_KEY", "Google Gemini", "Gemini Live, Flash & Computer Use"),
    ("deepseek", "DEEPSEEK_API_KEY", "DeepSeek", "DeepSeek Chat & ASR"),
    ("vercel", "AI_GATEWAY_API_KEY", "Vercel AI Gateway", "Multi-provider gateway"),
    ("openai-compatible", "OPENAI_COMPATIBLE_API_KEY", "OpenAI-Compatible", "Custom vLLM / gateway / proxy endpoint"),
    ("freellmapi", "FREELLMAPI_API_KEY", "FreeLLMAPI Router", "Self-hosted multi-provider router · auto fallback · local first"),
    ("typesafe", "TYPESAFE_API_KEY", "TypeSafe (Jev)", "Fast Jev decision model"),
    ("deepgram", "DEEPGRAM_API_KEY", "Deepgram", "Optional streaming speech-to-text"),
]
PROVIDER_ENV_ALIASES = {
    "anthropic": ["ANTHROPIC_API_KEY", "CLAUDE_API_KEY"],
    "gemini": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
}
KNOWN_ENV_KEY_VARS = {row[1] for row in PROVIDER_KEY_MAP} | {
    "CLAUDE_API_KEY", "GOOGLE_API_KEY", "FREEFALL_MCP_TOKEN", "FREEFALL_OWNER_TOKEN",
    "CESIUM_ION_TOKEN", "GOOGLE_MAPS_API_KEY",
}

MODEL_PRESETS = [
    {"spec": "fake:demo", "label": "Offline Demo", "vendor": "fake", "badge": "No Key · Local", "desc": "Scripted dry-run test model — zero network"},
    {"spec": "openai-compatible:auto", "label": "FreeLLMAPI Auto", "vendor": "freellmapi", "badge": "Smart Router", "desc": "Local FreeLLMAPI picks the best available free model automatically"},
    {"spec": "openai-compatible:fusion", "label": "FreeLLMAPI Fusion", "vendor": "freellmapi", "badge": "Multi-Model", "desc": "Parallel panel of free models synthesized into one answer"},
    {"spec": "openrouter:anthropic/claude-haiku-5.5", "label": "Claude Haiku 5.5", "vendor": "openrouter", "badge": "Fast · Default", "desc": "Recommended fast planner via OpenRouter"},
    {"spec": "openrouter:anthropic/claude-sonnet-4.6", "label": "Claude Sonnet 4.6", "vendor": "openrouter", "badge": "Balanced", "desc": "Strong multi-step reasoning via OpenRouter"},
    {"spec": "openrouter:openai/gpt-5.4-mini", "label": "GPT-5.4 Mini", "vendor": "openrouter", "badge": "Fast · OpenRouter", "desc": "Low-latency OpenAI planner via OpenRouter"},
    {"spec": "openrouter:google/gemini-2.5-flash", "label": "Gemini 2.5 Flash", "vendor": "openrouter", "badge": "Vision · Fast", "desc": "Speedy multimodal planner via OpenRouter"},
    {"spec": "openai:gpt-5.4", "label": "OpenAI GPT-5.4", "vendor": "openai", "badge": "Direct OpenAI", "desc": "Requires OPENAI_API_KEY"},
    {"spec": "anthropic:claude-sonnet-4-6", "label": "Anthropic Claude Sonnet", "vendor": "anthropic", "badge": "Direct Anthropic", "desc": "Requires ANTHROPIC_API_KEY"},
    {"spec": "gemini:gemini-2.5-flash", "label": "Gemini 2.5 Flash", "vendor": "gemini", "badge": "Direct Gemini", "desc": "Requires GEMINI_API_KEY"},
    {"spec": "deepseek:deepseek-flash", "label": "DeepSeek Flash", "vendor": "deepseek", "badge": "Direct DeepSeek", "desc": "Requires DEEPSEEK_API_KEY"},
    {"spec": "ollama:qwen2.5vl:7b", "label": "Ollama Qwen 2.5 VL", "vendor": "ollama", "badge": "Local GPU/CPU", "desc": "Private local server on :11434"},
    {"spec": "lmstudio:local-model", "label": "LM Studio Vision", "vendor": "lmstudio", "badge": "Local Server", "desc": "Private local server on :1234"},
    {"spec": "vllm:local-model", "label": "vLLM Local", "vendor": "vllm", "badge": "Local Server", "desc": "Private local server on :8000"},
]

CONFIG_EDITABLE_FIELDS = {
    "provider": str, "decider": str, "stt": str, "stt_language": str, "stt_early": str,
    "dry_run": bool, "max_edge": int, "fps": float, "jpeg_quality": int, "max_turns": int,
    "max_seconds": float, "max_tokens": int, "frames_per_turn": int, "risk_threshold": float,
    "risk_timeout_s": float, "risk_check": str, "risk_fast_path": bool, "confirmations": bool,
    "drive_allowed": bool, "app_notes": bool, "log_sessions": bool, "pointer": str,
    "dexter_url": str, "pointer_max_seconds": float, "pointer_max_presses": int,
    "reasoning_effort": str, "live_provider": str, "grounder": str, "live_silence_ms": int,
    "display": int,
}

# Built-in instant offline gazetteer for Rudra EYE intent routing (+ Photon/Nominatim fallback)
GAZETTEER = {
    "delhi": (28.6139, 77.2090, 90000), "new delhi": (28.6139, 77.2090, 90000),
    "mumbai": (19.0760, 72.8777, 85000), "bombay": (19.0760, 72.8777, 85000),
    "bengaluru": (12.9716, 77.5946, 80000), "bangalore": (12.9716, 77.5946, 80000),
    "hyderabad": (17.3850, 78.4867, 80000), "chennai": (13.0827, 80.2707, 80000),
    "kolkata": (22.5726, 88.3639, 80000), "pune": (18.5204, 73.8567, 75000),
    "jaipur": (26.9124, 75.7873, 75000), "ahmedabad": (23.0225, 72.5714, 75000),
    "goa": (15.2993, 74.1240, 110000), "srinagar": (34.0837, 74.7973, 95000),
    "kochi": (9.9312, 76.2673, 75000), "varanasi": (25.3176, 82.9739, 70000),
    "india": (22.5937, 78.9629, 3400000), "nepal": (28.3949, 84.1240, 900000),
    "london": (51.5072, -0.1276, 80000), "paris": (48.8566, 2.3522, 80000),
    "new york": (40.7128, -74.0060, 85000), "nyc": (40.7128, -74.0060, 85000),
    "san francisco": (37.7749, -122.4194, 70000), "sf": (37.7749, -122.4194, 70000),
    "san diego": (32.7157, -117.1611, 80000), "los angeles": (34.0522, -118.2437, 90000),
    "washington": (38.9072, -77.0369, 75000), "tokyo": (35.6762, 139.6503, 95000),
    "japan": (36.2048, 138.2529, 2100000), "dubai": (25.2048, 55.2708, 80000),
    "singapore": (1.3521, 103.8198, 55000), "hong kong": (22.3193, 114.1694, 60000),
    "seoul": (37.5665, 126.9780, 80000), "sydney": (-33.8688, 151.2093, 85000),
    "berlin": (52.5200, 13.4050, 80000), "rome": (41.9028, 12.4964, 75000),
    "moscow": (55.7558, 37.6173, 95000), "beijing": (39.9042, 116.4074, 100000),
    "kyiv": (50.4501, 30.5234, 110000), "tel aviv": (32.0853, 34.7818, 65000),
    "cairo": (30.0444, 31.2357, 85000), "earth": (20.0, 20.0, 18000000),
    "globe": (20.0, 20.0, 18000000), "world": (20.0, 20.0, 18000000),
}

LAYER_SYNONYMS = {
    "flights": ["flight", "flights", "aircraft", "plane", "planes", "aviation", "airliner", "air traffic"],
    "military": ["military", "fighter", "airforce", "air force", "defense", "mil flight", "military flight"],
    "military-awareness": ["military awareness", "awareness"],
    "military-installations": ["base", "bases", "military base", "installation"],
    "satellites": ["satellite", "satellites", "orbit", "orbital", "starlink", "iss"],
    "ais-live-vessels": ["ship", "ships", "vessel", "vessels", "maritime", "navy", "boat", "sea traffic"],
    "earthquakes": ["earthquake", "earthquakes", "quake", "quakes", "seismic"],
    "fire-perimeters": ["fire", "fires", "wildfire", "wildfires", "burn"],
    "local-firms": ["firms", "hotspot", "thermal spot"],
    "cctv": ["cctv", "camera", "cameras", "webcam", "live cam"],
    "alpr-cameras": ["alpr", "plate reader"],
    "weather-radar": ["radar", "rain", "weather", "storm"],
    "weather-satellite": ["cloud", "clouds", "weather sat"],
    "weather-cyclones": ["cyclone", "cyclones", "hurricane", "typhoon"],
    "weather-lightning": ["lightning", "thunder"],
    "wind": ["wind", "winds", "jet stream"],
    "air-quality": ["air quality", "aqi", "pollution", "smoke"],
    "gnss-integrity": ["gnss", "gps jam", "jamming", "gps"],
    "rocket-launches": ["rocket", "launch", "launches", "spacex", "isro"],
    "radio": ["radio", "broadcast", "stations"],
    "traffic": ["traffic", "congestion", "roads"],
    "transit": ["transit", "bus", "metro", "subway"],
    "rail": ["rail", "train", "trains"],
    "telegeography-submarine-cables": ["cable", "cables", "undersea", "submarine cable"],
    "local-datacenters": ["datacenter", "data center", "datacenters"],
    "local-dams": ["dam", "dams"],
    "drone-airspace": ["drone", "airspace", "uav"],
    "news": ["news"],
}

RUDRA_EYE_LAYER_CATALOG = [
    {"id": "flights", "label": "Flights", "group": "Air"},
    {"id": "military", "label": "Military Air", "group": "Air"},
    {"id": "satellites", "label": "Satellites", "group": "Space"},
    {"id": "rocket-launches", "label": "Launches", "group": "Space"},
    {"id": "ais-live-vessels", "label": "Ships (AIS)", "group": "Sea"},
    {"id": "earthquakes", "label": "Earthquakes", "group": "Hazards"},
    {"id": "fire-perimeters", "label": "Wildfires", "group": "Hazards"},
    {"id": "weather-radar", "label": "Weather Radar", "group": "Weather"},
    {"id": "weather-cyclones", "label": "Cyclones", "group": "Weather"},
    {"id": "weather-lightning", "label": "Lightning", "group": "Weather"},
    {"id": "wind", "label": "Wind Flow", "group": "Weather"},
    {"id": "air-quality", "label": "Air Quality", "group": "Env"},
    {"id": "gnss-integrity", "label": "GNSS Integrity", "group": "Signals"},
    {"id": "cctv", "label": "Live CCTV", "group": "Media"},
    {"id": "radio", "label": "Live Radio", "group": "Media"},
    {"id": "traffic", "label": "Traffic", "group": "Ground"},
    {"id": "rail", "label": "Railways", "group": "Ground"},
    {"id": "telegeography-submarine-cables", "label": "Subsea Cables", "group": "Infra"},
    {"id": "local-datacenters", "label": "Datacenters", "group": "Infra"},
    {"id": "local-dams", "label": "Dams", "group": "Infra"},
    {"id": "news", "label": "World News", "group": "Intel"},
]

STYLE_SYNONYMS = {
    "surveillance": ["nvg", "night vision", "nightvision", "surveillance", "green vision"],
    "thermal": ["flir", "thermal", "infrared", "heat map", "heatmap"],
    "retro": ["crt", "retro", "scanline"],
    "noir": ["noir", "black and white", "monochrome", "b&w"],
    "anime": ["anime", "cel"],
    "normal": ["normal", "default style", "realistic", "satellite"],
}

DEFAULT_GEO_PRESETS = [
    {"id": "india-air", "name": "India Airspace", "desc": "Flights + Military over India", "view": {"camera": {"lat": 23.0, "lon": 78.9, "altitude_m": 2900000, "heading_deg": 0, "pitch_deg": -78}, "layers": ["flights", "military"], "style": "normal"}},
    {"id": "delhi-nvg", "name": "Delhi NVG Ops", "desc": "Night-vision tactical scan", "view": {"camera": {"lat": 28.6139, "lon": 77.2090, "altitude_m": 65000, "heading_deg": 12, "pitch_deg": -52}, "layers": ["flights", "military", "weather-radar"], "style": "surveillance"}},
    {"id": "mumbai-sea", "name": "Mumbai Maritime", "desc": "Ships + Air + Weather", "view": {"camera": {"lat": 19.0760, "lon": 72.8777, "altitude_m": 110000, "heading_deg": 35, "pitch_deg": -48}, "layers": ["ais-live-vessels", "flights", "weather-radar"], "style": "normal"}},
    {"id": "iss-track", "name": "Track ISS Live", "desc": "NORAD 25544 orbit lock", "view": {"layers": ["satellites"], "style": "normal", "follow": {"kind": "satellite", "id": "25544"}}},
    {"id": "pacific-quakes", "name": "Pacific Seismic", "desc": "Live earthquakes + cyclones", "view": {"camera": {"lat": 35.6762, "lon": 139.6503, "altitude_m": 2600000, "heading_deg": 0, "pitch_deg": -82}, "layers": ["earthquakes", "weather-cyclones", "ais-live-vessels"], "style": "thermal"}},
    {"id": "global-cables", "name": "Subsea Grid", "desc": "Cables + Satellites + GNSS", "view": {"camera": {"lat": 20.0, "lon": 42.0, "altitude_m": 12000000, "heading_deg": 0, "pitch_deg": -90}, "layers": ["telegeography-submarine-cables", "satellites", "gnss-integrity"], "style": "retro"}},
]

# ---------- Helpers ----------

def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def get_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def log_rudra(msg: str) -> None:
    try:
        DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        if STUDIO_LOG.exists() and STUDIO_LOG.stat().st_size > 3 * 1024 * 1024:
            bak = STUDIO_LOG.with_suffix(".log.old")
            if bak.exists():
                bak.unlink()
            STUDIO_LOG.rename(bak)
        with STUDIO_LOG.open("a", encoding="utf-8") as f:
            f.write(f"[{utc_now_iso()}] {msg}\n")
    except Exception:
        pass


def make_qr_svg(data: str) -> str:
    """Return a clean crisp inline SVG QR code."""
    try:
        import qrcode  # type: ignore
        import qrcode.image.svg  # type: ignore

        qr = qrcode.QRCode(border=1, box_size=6)
        qr.add_data(data)
        qr.make(fit=True)
        img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
        buf = io.BytesIO()
        img.save(buf)
        svg = buf.getvalue().decode("utf-8")
        # Recolor for obsidian-cyan aesthetic
        svg = svg.replace('fill="#000000"', 'fill="#e8f7ff"').replace("fill:#000000", "fill:#e8f7ff")
        svg = svg.replace("<svg ", '<svg style="width:180px;height:180px;background:#081221;border-radius:12px;padding:8px" ')
        return svg
    except Exception:
        return ""


def geocode_place(query: str) -> tuple[float, float, int, str] | None:
    """Check built-in gazetteer first, then keyless Photon/Nominatim."""
    q = query.strip().lower()
    for name in sorted(GAZETTEER.keys(), key=len, reverse=True):
        if re.search(rf"\b{re.escape(name)}\b", q):
            lat, lon, alt = GAZETTEER[name]
            return lat, lon, alt, name.title()
    # Extract explicit coordinates (lat, lon)
    m = re.search(r"(-?\d{1,2}\.\d+)\s*,\s*(-?\d{1,3}\.\d+)", query)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon, 75000, f"{lat:.4f}, {lon:.4f}"
    # Fallback to keyless Photon API for any place on Earth
    clean_q = query.strip()
    if len(clean_q) < 2:
        return None
    try:
        url = "https://photon.komoot.io/api/?limit=1&q=" + urllib.parse.quote(clean_q)
        req = urllib.request.Request(url, headers={"User-Agent": "RUDRA-AI/1.0"})
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            feats = data.get("features") or []
            if feats:
                lon, lat = feats[0]["geometry"]["coordinates"]
                label = feats[0].get("properties", {}).get("name") or clean_q
                return float(lat), float(lon), 80000, str(label)
    except Exception:
        pass
    return None


def parse_intent(prompt: str) -> dict[str, Any]:
    """Smart router: decides whether command operates Rudra EYE, Desktop Automation, Schedule, or Hybrid."""
    raw = (prompt or "").strip()
    low = raw.lower()

    # Check scheduling keywords ("every X min/hour/sec")
    sched_m = re.search(r"\bevery\s+(\d+)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours)\b", low)
    interval_s = None
    if sched_m:
        num = int(sched_m.group(1))
        unit = sched_m.group(2)[0]
        interval_s = num * (1 if unit == "s" else (60 if unit == "m" else 3600))

    # Detect reset globe
    if any(p in low for p in ("reset globe", "full earth", "zoom out earth", "show earth", "world view")):
        return {
            "route": "geo",
            "reason": "Reset globe command",
            "view": {"camera": {"lat": 20.0, "lon": 20.0, "altitude_m": 18000000, "heading_deg": 0, "pitch_deg": -90}, "layers": [], "style": "normal"},
            "summary": "Resetting Rudra EYE to full Earth",
            "interval_s": interval_s,
        }

    # Detect ISS tracking
    if re.search(r"\b(iss|space station|25544)\b", low):
        style = "normal"
        for s_name, syns in STYLE_SYNONYMS.items():
            if any(syn in low for syn in syns):
                style = s_name
                break
        return {
            "route": "geo",
            "reason": "Satellite orbit follow",
            "view": {"layers": ["satellites"], "style": style, "follow": {"kind": "satellite", "id": "25544"}},
            "summary": "Locking Rudra EYE onto ISS (NORAD 25544)",
            "interval_s": interval_s,
        }

    # Detect geo layers, styles, verbs
    geo_verbs = any(v in low for v in (
        "fly to", "zoom to", "go to", "show me", "map ", "globe", "rudra eye", "rudra-eye", "rudraeye",
        "track ", "locate ", "pin ", "over ", "near ", "around ", "in night vision", "thermal view",
        "flir", "nvg", "crt", "noir", "satellite view", "flights over", "ships near", "earthquakes",
        "wildfires", "cyclones", "weather radar", "submarine cables", "datacenters", "live cctv",
    ))
    layers: list[str] = []
    for lid, syns in LAYER_SYNONYMS.items():
        if any(re.search(rf"\b{re.escape(s)}\b", low) for s in syns):
            layers.append(lid)
    style = None
    for s_name, syns in STYLE_SYNONYMS.items():
        if any(s in low for s in syns):
            style = s_name
            break

    place = None
    place_match = None
    # Check built-in gazetteer match first
    for name in sorted(GAZETTEER.keys(), key=len, reverse=True):
        if re.search(rf"\b{re.escape(name)}\b", low):
            lat, lon, alt = GAZETTEER[name]
            place = (lat, lon, alt, name.title())
            break
    if not place and (geo_verbs or "fly to" in low or "locate " in low):
        pm = re.search(r"\b(?:to|over|near|around|in|at)\s+([a-zA-Z][a-zA-Z\s,]{2,40}?)(?:\s+(?:with|in|using|on|mode|view|every)\b|$)", raw, re.I)
        if pm:
            place_match = pm.group(1).strip(" .,!?")
            place = geocode_place(place_match)

    # Decide desktop vs geo
    desktop_verbs = any(d in low for d in (
        "click", "scroll", "type ", "press ", "open notepad", "open chrome", "open edge",
        "open app", "screenshot", "window", "my screen", "desktop", "close tab", "new tab",
        "keyboard", "mouse", "write in", "paste",
    ))

    if (layers or style or place or geo_verbs) and not (desktop_verbs and not (layers or place)):
        view: dict[str, Any] = {}
        if place:
            lat, lon, alt, label = place
            pitch = -54 if alt <= 150000 else (-78 if alt <= 4000000 else -90)
            view["camera"] = {"lat": lat, "lon": lon, "altitude_m": alt, "heading_deg": 0, "pitch_deg": pitch}
            if any(w in low for w in ("pin ", "mark ", "highlight ")):
                view["annotations"] = [{"type": "pin", "latitude": lat, "longitude": lon, "label": label, "color": "cyan"}]
        if layers:
            view["layers"] = layers
        if style:
            view["style"] = style
        parts = []
        if place:
            parts.append(f"Fly to {place[3]}")
        if layers:
            parts.append(f"Layers: {', '.join(layers)}")
        if style:
            parts.append(f"Style: {style}")
        return {
            "route": "hybrid" if desktop_verbs else "geo",
            "reason": "Geospatial intent detected",
            "view": view,
            "place_label": place[3] if place else None,
            "summary": " · ".join(parts) or "Operating Rudra EYE",
            "interval_s": interval_s,
            "mcp_query": "flights" in layers or "military" in layers or "earthquakes" in layers or "satellites" in layers,
        }

    return {
        "route": "schedule" if interval_s else "desktop",
        "reason": "Desktop / RUDRA-AI automation intent",
        "view": None,
        "summary": "Routing to RUDRA-AI desktop engine",
        "interval_s": interval_s,
    }


# ---------- Event Hub ----------

class EventHub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: list[queue.Queue[tuple[str, dict[str, Any]]]] = []

    def subscribe(self) -> queue.Queue[tuple[str, dict[str, Any]]]:
        q: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue(maxsize=500)
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[tuple[str, dict[str, Any]]]) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def publish(self, event: str, data: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait((event, data))
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait((event, data))
                except Exception:
                    pass


# ---------- Secret Vault (DPAPI on Windows) ----------

class SecretVault:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._session_keys: dict[str, str] = {}
        self._has_dpapi = False
        self._win32crypt = None
        if IS_WINDOWS:
            try:
                import win32crypt  # type: ignore

                self._win32crypt = win32crypt
                self._has_dpapi = True
            except Exception:
                self._has_dpapi = False

    def _read_map(self) -> dict[str, str]:
        if not VAULT_PATH.is_file():
            # Also read legacy Freefall Studio vault once if present
            legacy = FREEFALL_DATA_DIR / "studio-vault.json"
            if legacy.is_file():
                try:
                    d = json.loads(legacy.read_text(encoding="utf-8"))
                    if isinstance(d.get("entries"), dict):
                        return {str(k): str(v) for k, v in d["entries"].items()}
                except Exception:
                    pass
            return {}
        try:
            data = json.loads(VAULT_PATH.read_text(encoding="utf-8"))
            if isinstance(data.get("entries"), dict):
                return {str(k): str(v) for k, v in data["entries"].items()}
        except Exception:
            pass
        return {}

    def _write_map(self, entries: dict[str, str]) -> None:
        DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = VAULT_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "scheme": "windows-dpapi", "entries": entries}, indent=2), encoding="utf-8")
        tmp.replace(VAULT_PATH)

    def _encrypt(self, value: str) -> str:
        if not self._has_dpapi or not self._win32crypt:
            raise RuntimeError("DPAPI unavailable on this OS; use environment variables or Session-only storage.")
        blob = self._win32crypt.CryptProtectData(value.encode("utf-8"), "RUDRA-AI-Key", None, None, None, 0)
        return base64.b64encode(blob).decode("ascii")

    def _decrypt(self, b64: str) -> str | None:
        if not self._has_dpapi or not self._win32crypt:
            return None
        try:
            blob = base64.b64decode(b64.encode("ascii"))
            _, plain = self._win32crypt.CryptUnprotectData(blob, None, None, None, 0)
            return plain.decode("utf-8")
        except Exception:
            return None

    def set_key(self, env_name: str, value: str, persist: bool) -> dict[str, Any]:
        if env_name not in KNOWN_ENV_KEY_VARS and not is_custom_key_env(env_name):
            raise ValueError(f"Unsupported key variable: {env_name}")
        val = value.strip()
        if not val:
            raise ValueError("Key value cannot be empty")
        with self._lock:
            self._session_keys[env_name] = val
            if persist and self._has_dpapi:
                entries = self._read_map()
                entries[env_name] = self._encrypt(val)
                self._write_map(entries)
            return {"ok": True, "env": env_name, "persisted": bool(persist and self._has_dpapi)}

    def delete_key(self, env_name: str) -> dict[str, Any]:
        with self._lock:
            self._session_keys.pop(env_name, None)
            if VAULT_PATH.is_file():
                entries = self._read_map()
                if env_name in entries:
                    del entries[env_name]
                    self._write_map(entries)
        return {"ok": True, "env": env_name}

    def get_effective_env_overrides(self) -> dict[str, str]:
        out: dict[str, str] = {}
        with self._lock:
            for env_name, b64 in self._read_map().items():
                if env_name in KNOWN_ENV_KEY_VARS or is_custom_key_env(env_name):
                    dec = self._decrypt(b64)
                    if dec:
                        out[env_name] = dec
            for env_name, val in self._session_keys.items():
                if val:
                    out[env_name] = val
        return out

    def key_sources(self, env_name: str) -> list[str]:
        persisted = set(self._read_map().keys())
        with self._lock:
            in_session = env_name in self._session_keys
        sources: list[str] = []
        if in_session:
            sources.append("session")
        if env_name in persisted:
            sources.append("vault")
        if os.environ.get(env_name):
            sources.append(f"env:${env_name}")
        return sources

    def scrub(self, text: str) -> str:
        if not text:
            return text
        out = text
        secrets_list: set[str] = set()
        for k, v in os.environ.items():
            if (k in KNOWN_ENV_KEY_VARS or is_custom_key_env(k)) and v and len(v) >= 8:
                secrets_list.add(v)
        for v in self.get_effective_env_overrides().values():
            if v and len(v) >= 8:
                secrets_list.add(v)
        for s in sorted(secrets_list, key=len, reverse=True):
            if s in out:
                out = out.replace(s, "[REDACTED]")
        out = re.sub(r"\b(sk-[A-Za-z0-9_\-]{12,})\b", "[REDACTED]", out)
        return out

    def status_list(self) -> list[dict[str, Any]]:
        persisted = set(self._read_map().keys())
        with self._lock:
            session_set = set(self._session_keys.keys())
        rows = []
        for vendor, env_name, label, desc in PROVIDER_KEY_MAP:
            aliases = PROVIDER_ENV_ALIASES.get(vendor, [env_name])
            sources = []
            if env_name in session_set:
                sources.append("session")
            if env_name in persisted:
                sources.append("vault")
            for a in aliases:
                if os.environ.get(a):
                    sources.append(f"env:${a}")
                    break
            rows.append({
                "vendor": vendor, "env": env_name, "label": label, "desc": desc,
                "available": len(sources) > 0, "sources": sources,
                "in_vault": env_name in persisted, "in_session": env_name in session_set,
                "has_dpapi": self._has_dpapi,
            })
        return rows


# ---------- Persistent 24/7 SQLite Database ----------

class RudraDB:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._init()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(str(self.path), timeout=10)
        c.row_factory = sqlite3.Row
        return c

    def _init(self) -> None:
        with self._lock, self._conn() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS history (
                id TEXT PRIMARY KEY,
                prompt TEXT,
                route TEXT,
                mode TEXT,
                target_app TEXT,
                status TEXT,
                steps_ok INTEGER DEFAULT 0,
                summary TEXT,
                origin TEXT DEFAULT 'desktop',
                started_at TEXT,
                finished_at TEXT,
                exit_code INTEGER
            );
            CREATE TABLE IF NOT EXISTS schedules (
                id TEXT PRIMARY KEY,
                name TEXT,
                prompt TEXT,
                route TEXT,
                interval_s INTEGER,
                target_node TEXT DEFAULT 'auto',
                enabled INTEGER DEFAULT 1,
                last_run_at REAL DEFAULT 0,
                last_status TEXT,
                run_count INTEGER DEFAULT 0,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS nodes (
                id TEXT PRIMARY KEY,
                name TEXT,
                platform TEXT,
                kind TEXT,
                token_hash TEXT,
                capabilities TEXT,
                status TEXT,
                last_seen REAL,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS pair_tokens (
                code TEXT PRIMARY KEY,
                label TEXT,
                expires_at REAL,
                used INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS node_jobs (
                id TEXT PRIMARY KEY,
                node_id TEXT,
                prompt TEXT,
                mode TEXT,
                private_app TEXT,
                status TEXT,
                result TEXT,
                created_at TEXT,
                updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS geo_presets (
                id TEXT PRIMARY KEY,
                name TEXT,
                description TEXT,
                view_json TEXT,
                created_at TEXT
            );
            """)
            # Seed default geo presets if empty
            if c.execute("SELECT COUNT(*) FROM geo_presets").fetchone()[0] == 0:
                for p in DEFAULT_GEO_PRESETS:
                    c.execute(
                        "INSERT INTO geo_presets (id, name, description, view_json, created_at) VALUES (?,?,?,?,?)",
                        (p["id"], p["name"], p["desc"], json.dumps(p["view"]), utc_now_iso()),
                    )

    def add_history(self, row: dict[str, Any]) -> None:
        with self._lock, self._conn() as c:
            c.execute(
                """INSERT OR REPLACE INTO history
                (id, prompt, route, mode, target_app, status, steps_ok, summary, origin, started_at, finished_at, exit_code)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    row["id"], row.get("prompt", ""), row.get("route", "desktop"), row.get("mode", "dry-run"),
                    row.get("target_app"), row.get("status", "done"), int(row.get("steps_ok", 0)),
                    row.get("summary"), row.get("origin", "desktop"), row.get("started_at", utc_now_iso()),
                    row.get("finished_at"), row.get("exit_code"),
                ),
            )

    def list_history(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM history ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()]

    def clear_history(self) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM history")

    def list_schedules(self) -> list[dict[str, Any]]:
        with self._lock, self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM schedules ORDER BY created_at DESC").fetchall()]

    def add_schedule(self, name: str, prompt: str, route: str, interval_s: int, target_node: str = "auto") -> dict[str, Any]:
        sid = f"sch_{secrets.token_hex(4)}"
        now = utc_now_iso()
        interval_s = max(30, min(86400 * 7, int(interval_s)))
        with self._lock, self._conn() as c:
            c.execute(
                """INSERT INTO schedules (id, name, prompt, route, interval_s, target_node, enabled, last_run_at, last_status, run_count, created_at)
                VALUES (?,?,?,?,?,?,1,0,'scheduled',0,?)""",
                (sid, name, prompt, route, interval_s, target_node, now),
            )
            return dict(c.execute("SELECT * FROM schedules WHERE id=?", (sid,)).fetchone())

    def toggle_schedule(self, sid: str, enabled: bool) -> None:
        with self._lock, self._conn() as c:
            c.execute("UPDATE schedules SET enabled=? WHERE id=?", (1 if enabled else 0, sid))

    def delete_schedule(self, sid: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM schedules WHERE id=?", (sid,))

    def mark_schedule_run(self, sid: str, status: str) -> None:
        with self._lock, self._conn() as c:
            c.execute(
                "UPDATE schedules SET last_run_at=?, last_status=?, run_count=run_count+1 WHERE id=?",
                (time.time(), status, sid),
            )

    def create_pair_code(self, label: str = "Device") -> dict[str, Any]:
        code = f"RD-{secrets.token_hex(12).upper()}"
        exp = time.time() + 600
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM pair_tokens WHERE expires_at < ?", (time.time(),))
            c.execute("INSERT INTO pair_tokens (code, label, expires_at, used) VALUES (?,?,?,0)", (code, label, exp))
        return {"code": code, "expires_in_s": 600, "label": label}

    def redeem_pair_code(self, code: str, name: str, platform: str, kind: str, caps: list[str]) -> dict[str, Any] | None:
        import hashlib

        with self._lock, self._conn() as c:
            row = c.execute("SELECT * FROM pair_tokens WHERE code=? AND used=0 AND expires_at > ?", (code.strip().upper(), time.time())).fetchone()
            if not row:
                return None
            c.execute("UPDATE pair_tokens SET used=1 WHERE code=?", (row["code"],))
            nid = f"node_{secrets.token_hex(4)}"
            raw_token = f"rt_{secrets.token_urlsafe(32)}"
            thash = hashlib.sha256(raw_token.encode()).hexdigest()
            c.execute(
                """INSERT INTO nodes (id, name, platform, kind, token_hash, capabilities, status, last_seen, created_at)
                VALUES (?,?,?,?,?,?,'online',?,?)""",
                (nid, name or row["label"], platform, kind, thash, json.dumps(caps), time.time(), utc_now_iso()),
            )
            return {"node_id": nid, "token": raw_token, "name": name or row["label"]}

    def verify_node_token(self, raw_token: str) -> dict[str, Any] | None:
        import hashlib

        if not raw_token:
            return None
        thash = hashlib.sha256(raw_token.encode()).hexdigest()
        with self._lock, self._conn() as c:
            r = c.execute("SELECT * FROM nodes WHERE token_hash=?", (thash,)).fetchone()
            if r:
                c.execute("UPDATE nodes SET last_seen=?, status='online' WHERE id=?", (time.time(), r["id"]))
                return dict(r)
        return None

    def list_nodes(self) -> list[dict[str, Any]]:
        now = time.time()
        with self._lock, self._conn() as c:
            rows = []
            for r in c.execute("SELECT id,name,platform,kind,capabilities,status,last_seen,created_at FROM nodes ORDER BY created_at DESC").fetchall():
                d = dict(r)
                d["online"] = (now - (d.get("last_seen") or 0)) < 35
                d["capabilities"] = json.loads(d.get("capabilities") or "[]")
                rows.append(d)
            return rows

    def remove_node(self, nid: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM nodes WHERE id=?", (nid,))

    def enqueue_node_job(self, node_id: str, prompt: str, mode: str, private_app: str | None) -> dict[str, Any]:
        jid = f"job_{secrets.token_hex(4)}"
        now = utc_now_iso()
        with self._lock, self._conn() as c:
            c.execute(
                """INSERT INTO node_jobs (id, node_id, prompt, mode, private_app, status, result, created_at, updated_at)
                VALUES (?,?,?,?,?,'queued','',?,?)""",
                (jid, node_id, prompt, mode, private_app, now, now),
            )
            return dict(c.execute("SELECT * FROM node_jobs WHERE id=?", (jid,)).fetchone())

    def claim_node_jobs(self, node_id: str) -> list[dict[str, Any]]:
        with self._lock, self._conn() as c:
            rows = c.execute("SELECT * FROM node_jobs WHERE (node_id=? OR node_id='any') AND status='queued' ORDER BY created_at ASC LIMIT 1", (node_id,)).fetchall()
            out = []
            for r in rows:
                c.execute("UPDATE node_jobs SET node_id=?, status='running', updated_at=? WHERE id=?", (node_id, utc_now_iso(), r["id"]))
                d = dict(r)
                d["status"] = "running"
                out.append(d)
            return out

    def complete_node_job(self, jid: str, node_id: str, status: str, result: str) -> bool:
        with self._lock, self._conn() as c:
            return bool(c.execute("UPDATE node_jobs SET status=?, result=?, updated_at=? WHERE id=? AND node_id=? AND (status='running' OR status=?)", (status, result[:8000], utc_now_iso(), jid, node_id, status)).rowcount)

    def list_node_jobs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM node_jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()]

    def list_geo_presets(self) -> list[dict[str, Any]]:
        with self._lock, self._conn() as c:
            rows = []
            for r in c.execute("SELECT * FROM geo_presets ORDER BY created_at ASC").fetchall():
                d = dict(r)
                d["view"] = json.loads(d["view_json"])
                rows.append(d)
            return rows

    def save_geo_preset(self, name: str, description: str, view: dict[str, Any]) -> dict[str, Any]:
        pid = f"gp_{secrets.token_hex(4)}"
        with self._lock, self._conn() as c:
            c.execute(
                "INSERT INTO geo_presets (id, name, description, view_json, created_at) VALUES (?,?,?,?,?)",
                (pid, name, description, json.dumps(view), utc_now_iso()),
            )
        return {"id": pid, "name": name, "description": description, "view": view}

    def delete_geo_preset(self, pid: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM geo_presets WHERE id=?", (pid,))


# ---------- Config & Freefall CLI Helpers ----------

def toml_val(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int) and not isinstance(val, bool):
        return str(val)
    if isinstance(val, float):
        return repr(round(val, 6))
    if isinstance(val, str):
        return '"' + val.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "") + '"'
    if isinstance(val, list):
        return "[" + ", ".join(toml_val(x) for x in val) + "]"
    raise ValueError(f"Unsupported TOML type: {type(val).__name__}")


def dict_to_toml(data: dict[str, Any]) -> str:
    lines = ["# RUDRA-AI configuration", "# API keys are NEVER stored in this file.", ""]
    tables = {}
    for k, v in data.items():
        if isinstance(v, dict):
            tables[k] = v
        else:
            lines.append(f"{k} = {toml_val(v)}")
    for tbl, body in tables.items():
        lines.append("")
        lines.append(f"[{tbl}]")
        for k, v in body.items():
            if not isinstance(v, dict):
                lines.append(f"{k} = {toml_val(v)}")
    lines.append("")
    return "\n".join(lines)


def read_config_dict() -> dict[str, Any]:
    if not FREEFALL_CONFIG_PATH.is_file():
        return {}
    raw = FREEFALL_CONFIG_PATH.read_bytes().decode("utf-8-sig")
    data = tomllib.loads(raw)
    return data if isinstance(data, dict) else {}


def run_bundled_cli(args: list[str], env_extra: dict[str, str] | None = None, timeout: float = 30.0) -> tuple[int, str, str]:
    if not BRAIN_PYTHON.is_file():
        return 1, "", "RUDRA-AI brain Python not installed on this host."
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    if env_extra:
        env.update(env_extra)
    try:
        proc = subprocess.run(
            [str(BRAIN_PYTHON), "-I", "-B", "-m", "freefall.cli", *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=env, creationflags=CREATE_NO_WINDOW,
        )
        return proc.returncode, strip_ansi(proc.stdout or ""), strip_ansi(proc.stderr or "")
    except Exception as exc:
        return 1, "", str(exc)


def load_effective_config(env_extra: dict[str, str] | None = None) -> dict[str, Any]:
    if not BRAIN_PYTHON.is_file():
        return {"provider": "openrouter:anthropic/claude-haiku-5.5", "decider": "local"}
    code = (
        "import dataclasses, json; from freefall.config import load_config; "
        "c = load_config(); "
        "d = {f.name: getattr(c, f.name) for f in dataclasses.fields(c) if f.name not in ('named',)}; "
        "print(json.dumps(d))"
    )
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    if env_extra:
        env.update(env_extra)
    try:
        proc = subprocess.run(
            [str(BRAIN_PYTHON), "-I", "-B", "-c", code],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10, env=env, creationflags=CREATE_NO_WINDOW,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return json.loads(proc.stdout.strip())
    except Exception:
        pass
    return {}


def validate_toml_text(text: str) -> tuple[bool, str]:
    try:
        tomllib.loads(text)
    except Exception as exc:
        return False, f"TOML syntax error: {exc}"
    if not IS_WINDOWS or not BRAIN_PYTHON.is_file():
        return True, "TOML syntax valid"
    tmp_path = DATA_DIR / "_val_cfg.toml"
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        tmp_path.write_text(text, encoding="utf-8")
        proc = subprocess.run(
            [str(BRAIN_PYTHON), "-I", "-B", "-c", "import sys; from freefall.config import load_config; load_config(sys.argv[1]); print('OK')", str(tmp_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10, creationflags=CREATE_NO_WINDOW,
        )
        if proc.returncode == 0:
            return True, "Valid configuration"
        lines = (proc.stderr or proc.stdout).strip().splitlines()
        return False, lines[-1] if lines else "Validation failed"
    finally:
        tmp_path.unlink(missing_ok=True)


def write_config_text(text: str) -> dict[str, Any]:
    ok, msg = validate_toml_text(text)
    if not ok:
        return {"ok": False, "error": msg}
    FREEFALL_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if FREEFALL_CONFIG_PATH.is_file():
        shutil.copy2(FREEFALL_CONFIG_PATH, FREEFALL_CONFIG_PATH.with_suffix(".toml.bak"))
    tmp = FREEFALL_CONFIG_PATH.with_suffix(".toml.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(FREEFALL_CONFIG_PATH)
    return {"ok": True, "path": str(FREEFALL_CONFIG_PATH)}


def enumerate_visible_windows() -> list[dict[str, Any]]:
    if not IS_WINDOWS:
        return []
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    dwmapi = ctypes.windll.dwmapi
    my_pid = os.getpid()
    seen: list[dict[str, Any]] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def get_exe(pid: int) -> str:
        h = kernel32.OpenProcess(0x1000, False, pid)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            sz = wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
                return Path(buf.value).name
            return ""
        finally:
            kernel32.CloseHandle(h)

    def cb(hwnd: int, _lp: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        cloaked = wintypes.DWORD(0)
        dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if cloaked.value != 0:
            return True
        ln = user32.GetWindowTextLengthW(hwnd)
        if ln <= 0:
            return True
        buf = ctypes.create_unicode_buffer(ln + 1)
        user32.GetWindowTextW(hwnd, buf, ln + 1)
        title = buf.value.strip()
        if not title or title in ("Program Manager", "Windows Input Experience", "RUDRA-AI"):
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == 0 or pid.value == my_pid:
            return True
        exe = get_exe(pid.value)
        stem = Path(exe).stem if exe else f"pid:{pid.value}"
        reason = None
        if stem.lower() == "windowsterminal":
            reason = "Tabs host multiple apps (use conhost)"
        elif stem.lower() == "applicationframehost":
            reason = "Frame host (target app exe)"
        seen.append({
            "hwnd": int(hwnd), "pid": int(pid.value), "title": title[:100],
            "exe": exe or stem, "target": stem, "minimized": bool(user32.IsIconic(hwnd)),
            "allowed": reason is None, "reason": reason,
        })
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    out, used = [], set()
    for r in seen:
        k = (r["target"].lower(), r["title"])
        if k not in used:
            used.add(k)
            out.append(r)
    return out


def read_consent() -> list[str]:
    if not FREEFALL_CONSENT_PATH.is_file():
        return []
    try:
        d = json.loads(FREEFALL_CONSENT_PATH.read_text(encoding="utf-8"))
        return [str(x) for x in d.get("accepted", [])] if isinstance(d.get("accepted"), list) else []
    except Exception:
        return []


def write_consent(items: list[str]) -> None:
    FREEFALL_DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    uniq = list(dict.fromkeys(str(x).strip() for x in items if str(x).strip()))
    tmp = FREEFALL_CONSENT_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps({"accepted": uniq}, indent=2) + "\n", encoding="utf-8")
    tmp.replace(FREEFALL_CONSENT_PATH)


def probe_local_servers() -> list[dict[str, Any]]:
    targets = [
        ("ollama", "Ollama", "http://localhost:11434/v1/models"),
        ("lmstudio", "LM Studio", "http://localhost:1234/v1/models"),
        ("vllm", "vLLM", "http://localhost:8000/v1/models"),
    ]
    out = []
    for vendor, label, url in targets:
        online, models, t0 = False, [], time.perf_counter()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=0.6) as resp:
                if resp.status == 200:
                    online = True
                    body = json.loads(resp.read().decode("utf-8", errors="replace"))
                    models = [str(m.get("id")) for m in (body.get("data") or []) if isinstance(m, dict) and m.get("id")][:25]
        except Exception:
            pass
        out.append({"vendor": vendor, "label": label, "url": url.replace("/models", ""), "online": online, "models": models, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)})
    return out


# ---------- FreeLLMAPI Local Router Bridge ----------

def normalize_freellmapi_base_url(url: str | None = None) -> str:
    raw = (url or "").strip().rstrip("/")
    if not raw:
        raw = (os.environ.get("FREELLMAPI_BASE_URL") or FREELMAPI_DEFAULT_BASE_URL).strip().rstrip("/")
    if not re.match(r"^https?://", raw, re.I):
        raw = "http://" + raw
    try:
        parts = urllib.parse.urlsplit(raw)
        if not parts.netloc:
            return FREELMAPI_DEFAULT_BASE_URL
        path = parts.path.rstrip("/")
        if not path.endswith("/v1"):
            path = (path + "/v1") if path else "/v1"
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, "", ""))
    except Exception:
        return FREELMAPI_DEFAULT_BASE_URL


def read_freellmapi_settings() -> dict[str, Any]:
    out: dict[str, Any] = {"base_url": normalize_freellmapi_base_url()}
    try:
        if FREELMAPI_SETTINGS_PATH.is_file():
            data = json.loads(FREELMAPI_SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("base_url"):
                out["base_url"] = normalize_freellmapi_base_url(str(data["base_url"]))
    except Exception:
        pass
    return out


def write_freellmapi_settings(update: dict[str, Any]) -> dict[str, Any]:
    cur = read_freellmapi_settings()
    if update.get("base_url"):
        cur["base_url"] = normalize_freellmapi_base_url(str(update["base_url"]))
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = FREELMAPI_SETTINGS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, indent=2) + "\n", encoding="utf-8")
    tmp.replace(FREELMAPI_SETTINGS_PATH)
    return cur


def find_local_freellmapi_db() -> Path | None:
    candidates: list[Path] = []
    env_path = os.environ.get("FREELLMAPI_DB_PATH", "").strip()
    if env_path:
        candidates.append(Path(env_path).expanduser())
    if IS_WINDOWS:
        appdata = os.environ.get("APPDATA")
        if appdata:
            candidates.append(Path(appdata) / "FreeLLMAPI" / "freeapi.db")
        candidates.append(HOME / "AppData" / "Roaming" / "FreeLLMAPI" / "freeapi.db")
    else:
        candidates.extend([
            HOME / ".config" / "FreeLLMAPI" / "freeapi.db",
            HOME / ".config" / "freellmapi" / "freeapi.db",
            HOME / "freellmapi" / "server" / "data" / "freeapi.db",
            Path.cwd() / "server" / "data" / "freeapi.db",
        ])
    for p in candidates:
        try:
            if p.is_file():
                return p
        except Exception:
            continue
    return None


def read_local_freellmapi_key(db_path: Path | None = None) -> str | None:
    """Read FreeLLMAPI's single-user unified key from its local desktop/server DB (read-only)."""
    p = db_path or find_local_freellmapi_db()
    if not p or not p.is_file():
        return None
    conn = None
    try:
        uri = p.resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        row = conn.execute("SELECT value FROM settings WHERE key='unified_api_key'").fetchone()
        if row and isinstance(row[0], str) and 8 <= len(row[0].strip()) <= 512:
            return row[0].strip()
    except Exception:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return None


def freellmapi_http_json(base_url: str, api_key: str | None, endpoint: str, timeout: float = 8.0) -> tuple[int, Any, str]:
    url = normalize_freellmapi_base_url(base_url).rstrip("/") + "/" + endpoint.lstrip("/")
    headers = {"Accept": "application/json", "User-Agent": "RUDRA-AI-FreeLLMAPI-Bridge/1.0"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return int(resp.status), json.loads(raw), ""
            except Exception:
                return int(resp.status), None, "FreeLLMAPI returned non-JSON response"
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        msg = ""
        try:
            parsed = json.loads(raw)
            err = parsed.get("error") if isinstance(parsed, dict) else parsed
            if isinstance(err, dict):
                msg = str(err.get("message") or err.get("code") or "")
            elif err:
                msg = str(err)
        except Exception:
            msg = raw[:220]
        if exc.code == 401:
            msg = "Unauthorized — paste the FreeLLMAPI unified key (from the dashboard Keys page)"
        return int(exc.code), None, msg or f"HTTP {exc.code}"
    except Exception as exc:
        reason = getattr(exc, "reason", None) or exc
        return 0, None, f"FreeLLMAPI unreachable: {str(reason)[:200]}"


def freellmapi_probe(base_url: str, api_key: str | None, timeout: float = 4.0) -> dict[str, Any]:
    t0 = time.perf_counter()
    status, payload, err = freellmapi_http_json(base_url, api_key, "models", timeout=timeout)
    out: dict[str, Any] = {
        "running": status > 0,
        "authenticated": status == 200,
        "model_count": 0,
        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        "error": "",
    }
    if status == 200 and isinstance(payload, dict):
        data = payload.get("data") if isinstance(payload.get("data"), list) else []
        out["model_count"] = len(data)
    elif status == 401:
        out["error"] = err or "Unauthorized — paste the FreeLLMAPI unified key"
    elif status == 0:
        out["error"] = err or "FreeLLMAPI is not reachable"
    else:
        out["error"] = err or f"HTTP {status}"
    return out


def list_freellmapi_models(base_url: str, api_key: str | None, timeout: float = 15.0) -> list[dict[str, Any]]:
    status, payload, err = freellmapi_http_json(base_url, api_key, "models", timeout=timeout)
    if status != 200 or not isinstance(payload, dict):
        raise RuntimeError(err or f"FreeLLMAPI returned HTTP {status}")
    data = payload.get("data") if isinstance(payload.get("data"), list) else []
    rows: list[dict[str, Any]] = []
    for m in data:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id") or "").strip()
        if not mid:
            continue
        rows.append({
            "id": mid,
            "name": str(m.get("name") or mid),
            "owned_by": str(m.get("owned_by") or "freellmapi"),
            "context_window": m.get("context_window") or m.get("context_length") or m.get("max_context_window"),
            "available": bool(m.get("available", True)),
            "unavailable_reason": str(m.get("unavailable_reason") or ""),
            "spec": f"openai-compatible:{mid}",
        })
    return rows


def freellmapi_config_wired(base_url: str) -> bool:
    try:
        cfg = read_config_dict()
        base_urls = cfg.get("base_urls") if isinstance(cfg.get("base_urls"), dict) else {}
        key_envs = cfg.get("key_envs") if isinstance(cfg.get("key_envs"), dict) else {}
        wired_url = base_urls.get("openai-compatible")
        wired_envs = key_envs.get("openai-compatible")
        return (
            isinstance(wired_url, str)
            and normalize_freellmapi_base_url(wired_url) == normalize_freellmapi_base_url(base_url)
            and isinstance(wired_envs, list)
            and "FREELLMAPI_API_KEY" in [str(x) for x in wired_envs]
        )
    except Exception:
        return False


def ensure_freellmapi_freefall_config(base_url: str) -> dict[str, Any]:
    existing = read_config_dict()
    base_urls = dict(existing.get("base_urls")) if isinstance(existing.get("base_urls"), dict) else {}
    base_urls["openai-compatible"] = normalize_freellmapi_base_url(base_url)
    existing["base_urls"] = base_urls
    key_envs = dict(existing.get("key_envs")) if isinstance(existing.get("key_envs"), dict) else {}
    key_envs["openai-compatible"] = ["FREELLMAPI_API_KEY"]
    existing["key_envs"] = key_envs
    return write_config_text(dict_to_toml(existing))


# ---------- Custom Model Providers (OpenAI-Compatible & Anthropic-Compatible) ----------

def read_custom_store() -> dict[str, Any]:
    out: dict[str, Any] = {"providers": [], "active_id": None, "previous_provider": ""}
    if not CUSTOM_PROVIDERS_PATH.is_file():
        return out
    try:
        data = json.loads(CUSTOM_PROVIDERS_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return out
        rows = data.get("providers")
        if isinstance(rows, list):
            for p in rows:
                if not isinstance(p, dict) or not p.get("id"):
                    continue
                pid = str(p["id"]).strip()
                if not re.match(r"^[A-Za-z0-9_\-]{3,64}$", pid):
                    continue
                row = {
                    "id": pid,
                    "name": str(p.get("name") or "Custom Provider").strip()[:80],
                    "kind": custom_profile_kind(p.get("kind")),
                    "base_url": str(p.get("base_url") or "").strip().rstrip("/"),
                    "model": str(p.get("model") or "").strip()[:200],
                    "env": str(p.get("env") or custom_key_env_for_id(pid)).strip(),
                    "created_at": str(p.get("created_at") or ""),
                    "updated_at": str(p.get("updated_at") or ""),
                }
                if row["env"] != custom_key_env_for_id(pid) and not is_custom_key_env(row["env"]):
                    row["env"] = custom_key_env_for_id(pid)
                out["providers"].append(row)
        aid = data.get("active_id")
        if isinstance(aid, str) and any(r["id"] == aid for r in out["providers"]):
            out["active_id"] = aid
        pp = data.get("previous_provider")
        if isinstance(pp, str):
            out["previous_provider"] = pp.strip()[:220]
    except Exception:
        return {"providers": [], "active_id": None, "previous_provider": ""}
    return out


def write_custom_store(store: dict[str, Any]) -> dict[str, Any]:
    clean = {
        "version": 1,
        "providers": store.get("providers") if isinstance(store.get("providers"), list) else [],
        "active_id": store.get("active_id") if isinstance(store.get("active_id"), str) else None,
        "previous_provider": str(store.get("previous_provider") or "").strip()[:220] if isinstance(store.get("previous_provider"), str) else "",
    }
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = CUSTOM_PROVIDERS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(CUSTOM_PROVIDERS_PATH)
    return clean


def find_custom_profile(store: dict[str, Any], pid: str) -> dict[str, Any] | None:
    for p in store.get("providers") or []:
        if p.get("id") == pid:
            return p
    return None


def get_active_custom_profile(cfg: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Return the active custom profile only when config.toml still points at it."""
    store = read_custom_store()
    aid = store.get("active_id")
    if not aid:
        return None
    prof = find_custom_profile(store, str(aid))
    if not prof:
        return None
    cfg = read_config_dict() if cfg is None else cfg
    if str(cfg.get("provider") or "") != custom_profile_spec(prof):
        return None
    base_urls = cfg.get("base_urls") if isinstance(cfg.get("base_urls"), dict) else {}
    vendor = custom_profile_vendor(prof)
    wired = str(base_urls.get(vendor) or "").strip().rstrip("/")
    if wired != str(prof.get("base_url") or "").strip().rstrip("/"):
        return None
    return prof


def custom_config_wired(profile: dict[str, Any], cfg: dict[str, Any] | None = None) -> bool:
    cfg = read_config_dict() if cfg is None else cfg
    vendor = custom_profile_vendor(profile)
    base_urls = cfg.get("base_urls") if isinstance(cfg.get("base_urls"), dict) else {}
    key_envs = cfg.get("key_envs") if isinstance(cfg.get("key_envs"), dict) else {}
    wired_url = str(base_urls.get(vendor) or "").strip().rstrip("/")
    wired_envs = key_envs.get(vendor) if isinstance(key_envs.get(vendor), list) else []
    return (
        str(cfg.get("provider") or "") == custom_profile_spec(profile)
        and wired_url == str(profile.get("base_url") or "").strip().rstrip("/")
        and len(wired_envs) == 1
        and str(wired_envs[0]) == str(profile.get("env") or "")
    )


def restore_custom_vendor_defaults(cfg: dict[str, Any], kind: str, freellmapi_base: str = "", has_freellmapi: bool = False) -> dict[str, Any]:
    base_urls = dict(cfg.get("base_urls")) if isinstance(cfg.get("base_urls"), dict) else {}
    key_envs = dict(cfg.get("key_envs")) if isinstance(cfg.get("key_envs"), dict) else {}
    if custom_profile_kind(kind) == "anthropic":
        base_urls.pop("anthropic", None)
        key_envs.pop("anthropic", None)
    else:
        if has_freellmapi and freellmapi_base:
            base_urls["openai-compatible"] = normalize_freellmapi_base_url(freellmapi_base)
            key_envs["openai-compatible"] = ["FREELLMAPI_API_KEY"]
        else:
            base_urls.pop("openai-compatible", None)
            key_envs.pop("openai-compatible", None)
    if base_urls:
        cfg["base_urls"] = base_urls
    else:
        cfg.pop("base_urls", None)
    if key_envs:
        cfg["key_envs"] = key_envs
    else:
        cfg.pop("key_envs", None)
    return cfg


def wire_custom_profile_into_config(cfg: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    vendor = custom_profile_vendor(profile)
    base_urls = dict(cfg.get("base_urls")) if isinstance(cfg.get("base_urls"), dict) else {}
    key_envs = dict(cfg.get("key_envs")) if isinstance(cfg.get("key_envs"), dict) else {}
    base_urls[vendor] = str(profile.get("base_url") or "").rstrip("/")
    key_envs[vendor] = [str(profile.get("env") or "")]
    cfg["base_urls"] = base_urls
    cfg["key_envs"] = key_envs
    cfg["provider"] = custom_profile_spec(profile)
    return cfg


def _custom_error_message(raw: str, fallback: str) -> str:
    msg = ""
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict):
                msg = str(err.get("message") or err.get("type") or err.get("code") or "")
            elif err:
                msg = str(err)
            elif parsed.get("message"):
                msg = str(parsed.get("message"))
    except Exception:
        msg = raw[:220]
    return (msg or fallback).strip()[:260]


def custom_provider_http_json(kind: str, base_url: str, api_key: str | None, path: str, timeout: float = 8.0, body: dict[str, Any] | None = None) -> tuple[int, Any, str]:
    k = custom_profile_kind(kind)
    url = str(base_url or "").rstrip("/") + "/" + path.lstrip("/")
    headers = {"Accept": "application/json", "User-Agent": "RUDRA-AI-Custom-Provider/1.0"}
    data = None
    method = "GET"
    if k == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
        if api_key:
            headers["x-api-key"] = api_key
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
            method = "POST"
    else:
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
            method = "POST"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return int(resp.status), json.loads(raw), ""
            except Exception:
                return int(resp.status), None, "Endpoint returned a non-JSON response."
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        friendly = "Authentication rejected — check the API key for this endpoint." if exc.code in (401, 403) else f"HTTP {exc.code}"
        return int(exc.code), None, _custom_error_message(raw, friendly)
    except Exception as exc:
        reason = getattr(exc, "reason", None) or exc
        return 0, None, f"Endpoint unreachable: {str(reason)[:220]}"


def parse_custom_models_payload(kind: str, payload: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    items: list[Any] = []
    if isinstance(payload, dict):
        if isinstance(payload.get("data"), list):
            items = payload["data"]
        elif isinstance(payload.get("models"), list):
            items = payload["models"]
    elif isinstance(payload, list):
        items = payload
    seen: set[str] = set()
    for m in items:
        if isinstance(m, str):
            mid, name, owned = m.strip(), m.strip(), ("anthropic" if custom_profile_kind(kind) == "anthropic" else "custom")
        elif isinstance(m, dict):
            mid = str(m.get("id") or m.get("name") or m.get("model") or "").strip()
            name = str(m.get("display_name") or m.get("name") or mid)
            owned = str(m.get("owned_by") or ("anthropic" if custom_profile_kind(kind) == "anthropic" else "custom"))
        else:
            continue
        if not mid or mid in seen:
            continue
        seen.add(mid)
        rows.append({"id": mid, "name": name, "owned_by": owned})
    return rows[:500]


def list_custom_provider_models(kind: str, base_url: str, api_key: str | None, timeout: float = 10.0) -> list[dict[str, Any]]:
    path = "models?limit=1000" if custom_profile_kind(kind) == "anthropic" else "models"
    status, payload, err = custom_provider_http_json(kind, base_url, api_key, path, timeout=timeout)
    if status != 200:
        raise RuntimeError(err or f"Endpoint returned HTTP {status}")
    return parse_custom_models_payload(kind, payload)


def custom_provider_probe(kind: str, base_url: str, api_key: str | None, model: str = "", timeout: float = 8.0) -> dict[str, Any]:
    k = custom_profile_kind(kind)
    t0 = time.perf_counter()
    out: dict[str, Any] = {"ok": False, "mode": "", "models": [], "count": 0, "latency_ms": 0.0, "error": "", "note": ""}
    try:
        models = list_custom_provider_models(k, base_url, api_key, timeout=timeout)
        out.update({"ok": True, "mode": "models", "models": models, "count": len(models)})
    except Exception as exc:
        list_err = str(exc)
        if model:
            if k == "anthropic":
                status, payload, err = custom_provider_http_json(
                    k, base_url, api_key, "messages", timeout=timeout,
                    body={"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "ping"}]},
                )
            else:
                status, payload, err = custom_provider_http_json(
                    k, base_url, api_key, "chat/completions", timeout=timeout,
                    body={"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1, "stream": False},
                )
            if status == 200 and isinstance(payload, dict):
                out.update({
                    "ok": True, "mode": "ping", "models": [{"id": model, "name": model, "owned_by": "custom"}],
                    "count": 1, "note": f"Model list unavailable ({list_err[:120]}), but a minimal completion succeeded.",
                })
            else:
                out["error"] = f"Model list failed ({list_err[:140]}); minimal completion failed ({err or ('HTTP ' + str(status))[:200]})."
        else:
            out["error"] = list_err
    out["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return out


def parse_doctor_output(text: str) -> dict[str, Any]:
    res: dict[str, Any] = {"version": "", "permissions": [], "displays": [], "keys": [], "local_servers": [], "configured": {}, "brain_status": "", "voice": "", "pointer": "", "notes": [], "fixes": [], "raw": text}
    mode = None
    for raw in text.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith("freefall ") and s.endswith("doctor"):
            res["version"] = s
            continue
        if s.startswith("Permissions of"):
            mode = "perms"
            continue
        if s.startswith("Displays:"):
            mode = "displays"
            continue
        if s.startswith("Provider keys"):
            mode = "keys"
            continue
        if s.startswith("Local OpenAI-compatible servers:"):
            mode = "servers"
            continue
        if s.startswith("Brain on "):
            res["brain_status"] = s
            mode = None
            continue
        if s.startswith("Note:"):
            res["notes"].append(s[5:].strip())
            mode = "note"
            continue
        if s.startswith("To fix"):
            mode = "fixes"
            continue
        if s.startswith(("ChatGPT plan:", "Agent CLIs", "Data folder:", "Configured:", "Pointer lane:", "Voice (")):
            if s.startswith("Configured:"):
                res["configured"]["line"] = s[11:].strip()
            mode = None
            continue
        if mode == "perms":
            m = re.match(r"^([A-Za-z ]+?)\s{2,}(ok|limited|missing|not checked)\s*(.*)$", s)
            if m:
                res["permissions"].append({"name": m.group(1).strip(), "status": m.group(2).strip(), "detail": m.group(3).strip()})
            elif res["permissions"]:
                res["permissions"][-1]["detail"] += " " + s
        elif mode == "displays":
            res["displays"].append(s)
        elif mode == "keys":
            m = re.match(r"^([a-z0-9\-]+)\s+(missing|found)\s*(.*)$", s)
            if m:
                res["keys"].append({"vendor": m.group(1), "status": m.group(2), "detail": m.group(3).strip()})
        elif mode == "servers":
            m = re.match(r"^([a-z0-9\-]+)\s+(running|not running)\s*(.*)$", s)
            if m:
                res["local_servers"].append({"vendor": m.group(1), "status": m.group(2), "detail": m.group(3).strip()})
        elif mode == "note":
            if res["notes"]:
                res["notes"][-1] += " " + s
        elif mode == "fixes":
            if re.match(r"^\d+\.\s+", s):
                res["fixes"].append(re.sub(r"^\d+\.\s+", "", s))
            elif res["fixes"]:
                res["fixes"][-1] += " " + s
    return res


def list_freefall_brain_processes() -> list[dict[str, Any]]:
    if not IS_WINDOWS:
        return []
    cmd = (
        "Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='pythonw.exe'\" "
        "| Where-Object { $_.CommandLine -match 'freefall\\.cli' -and $_.CommandLine -match 'serve' } "
        "| Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, text=True, timeout=6, creationflags=CREATE_NO_WINDOW)
        raw = (proc.stdout or "").strip()
        if not raw:
            return []
        parsed = json.loads(raw)
        return [parsed] if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
    except Exception:
        return []


# ---------- Core Unified Engine ----------

class RudraEngine:
    def __init__(self, hub_port: int = 8780) -> None:
        self.hub_port = hub_port
        self.hub = EventHub()
        self.vault = SecretVault()
        self.db = RudraDB(DB_PATH)
        self._lock = threading.Lock()

        # Brain (Freefall 0.3.0)
        self.brain_proc: subprocess.Popen[str] | None = None
        self.brain_port = 8765
        self.brain_owner_token: str | None = None
        self.brain_provider_override: str | None = None
        self.brain_decider_override: str | None = None
        self.brain_started_at: float | None = None
        self.brain_logs: list[dict[str, str]] = []
        self.brain_state = "offline"
        self.brain_error: str | None = None

        # Active Desktop Task
        self.task_proc: subprocess.Popen[str] | None = None
        self.task_active: dict[str, Any] | None = None
        self.task_lines: list[dict[str, Any]] = []
        self.task_consent_pending: dict[str, Any] | None = None
        self.task_last_params: dict[str, Any] | None = None

        # Rudra EYE server + loopback embed proxy
        self.rudra_eye_proc: subprocess.Popen[str] | None = None
        self.rudra_eye_port = RUDRA_EYE_PORT
        self.rudra_eye_proxy_port: int | None = None
        self.rudra_eye_proxy_server: ThreadingHTTPServer | None = None
        self.rudra_eye_host = RUDRA_EYE_HOST
        self.rudra_eye_state = "offline"
        self.rudra_eye_logs: list[dict[str, str]] = []
        self.rudra_eye_last_view: dict[str, Any] | None = None
        self.rudra_eye_started_at: float | None = None
        self.rudra_eye_external_url = os.environ.get("RUDRA_EYE_PUBLIC_URL") or os.environ.get("RUDRA_GEV_PUBLIC_URL", "")

        # MCP HTTP bridge (Freefall)
        self.mcp_proc: subprocess.Popen[str] | None = None
        self.mcp_port = 8766
        self.mcp_token: str | None = None
        self.mcp_logs: list[dict[str, str]] = []

        # Desktop window controller hook
        self.window_controller: dict[str, Callable[..., Any]] = {}

        # Background 24/7 scheduler
        self._stop_event = threading.Event()
        self._sched_thread = threading.Thread(target=self._scheduler_loop, daemon=True)
        self._sched_thread.start()

    # ----- Rudra EYE Lifecycle & MCP Bridge -----

    def _append_rudra_eye_log(self, stream: str, line: str) -> None:
        clean = self.vault.scrub(strip_ansi(line.rstrip("\r\n")))
        if not clean:
            return
        entry = {"ts": utc_now_iso(), "stream": stream, "text": clean}
        with self._lock:
            self.rudra_eye_logs.append(entry)
            if len(self.rudra_eye_logs) > 250:
                self.rudra_eye_logs = self.rudra_eye_logs[-250:]
        self.hub.publish("rudra_eye_log", entry)

    def _ensure_rudra_eye_proxy(self) -> int:
        """Start a loopback-only reverse proxy that allows ONLY RUDRA-AI's origin to frame Rudra EYE."""
        if self.rudra_eye_proxy_server is not None and self.rudra_eye_proxy_port is not None:
            return self.rudra_eye_proxy_port
        upstream_port = self.rudra_eye_port
        hub_port = self.hub_port
        allowed_ancestors = f"frame-ancestors 'self' http://127.0.0.1:{hub_port} http://localhost:{hub_port}"

        class RudraEyeProxyHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _forward(self, method: str) -> None:
                import http.client

                conn = None
                try:
                    n = int(self.headers.get("Content-Length", "0") or 0)
                    body = self.rfile.read(n) if n > 0 else None
                    fwd_headers = {}
                    for k, v in self.headers.items():
                        kl = k.lower()
                        if kl in ("connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade", "host", "origin", "referer"):
                            continue
                        if kl not in ("cookie", "authorization", "x-rudra-token"):
                            fwd_headers[k] = v
                    fwd_headers["Host"] = f"127.0.0.1:{upstream_port}"
                    if "origin" in {k.lower() for k in self.headers.keys()}:
                        fwd_headers["Origin"] = f"http://127.0.0.1:{upstream_port}"
                    if "referer" in {k.lower() for k in self.headers.keys()}:
                        fwd_headers["Referer"] = f"http://127.0.0.1:{upstream_port}/"
                    conn = http.client.HTTPConnection("127.0.0.1", upstream_port, timeout=30)
                    conn.request(method, self.path, body=body, headers=fwd_headers)
                    resp = conn.getresponse()
                    data = resp.read()
                    self.send_response(resp.status, resp.reason)
                    has_csp = False
                    for hk, hv in resp.getheaders():
                        hkl = hk.lower()
                        if hkl in ("transfer-encoding", "connection", "keep-alive", "content-length", "x-frame-options"):
                            continue
                        if hkl == "content-security-policy":
                            has_csp = True
                            if "frame-ancestors" in hv:
                                hv = re.sub(r"frame-ancestors[^;]*", allowed_ancestors, hv)
                            else:
                                hv = hv.rstrip("; ") + "; " + allowed_ancestors
                        self.send_header(hk, hv)
                    if not has_csp:
                        self.send_header("Content-Security-Policy", allowed_ancestors)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    if method != "HEAD" and data:
                        self.wfile.write(data)
                except Exception as exc:
                    err = json.dumps({"error": str(exc)}).encode("utf-8")
                    try:
                        self.send_response(502)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(err)))
                        self.end_headers()
                        self.wfile.write(err)
                    except Exception:
                        pass
                finally:
                    if conn is not None:
                        try:
                            conn.close()
                        except Exception:
                            pass

            def do_GET(self) -> None: self._forward("GET")  # noqa: N802
            def do_HEAD(self) -> None: self._forward("HEAD")  # noqa: N802
            def do_POST(self) -> None: self._forward("POST")  # noqa: N802
            def do_PUT(self) -> None: self._forward("PUT")  # noqa: N802
            def do_DELETE(self) -> None: self._forward("DELETE")  # noqa: N802
            def do_OPTIONS(self) -> None: self._forward("OPTIONS")  # noqa: N802

        srv = ThreadingHTTPServer(("127.0.0.1", 0), RudraEyeProxyHandler)
        srv.daemon_threads = True
        pport = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.rudra_eye_proxy_server = srv
        self.rudra_eye_proxy_port = pport
        log_rudra(f"Rudra EYE embed proxy listening on 127.0.0.1:{pport} -> 127.0.0.1:{upstream_port}")
        return pport

    def get_rudra_eye_status(self) -> dict[str, Any]:
        with self._lock:
            alive = self.rudra_eye_proc is not None and self.rudra_eye_proc.poll() is None
            port = self.rudra_eye_port
        listening = is_port_open(port, "127.0.0.1")
        if alive and listening:
            st = "ready"
        elif alive:
            st = "booting"
        elif listening:
            st = "external"
        else:
            st = "offline"
        built = (RUDRA_EYE_DIR / "dist" / "index.html").is_file()
        installed = (RUDRA_EYE_DIR / "node_modules").is_dir()
        if self.rudra_eye_external_url:
            base_url = self.rudra_eye_external_url
        elif listening:
            pport = self._ensure_rudra_eye_proxy()
            base_url = f"http://127.0.0.1:{pport}"
        else:
            base_url = f"http://127.0.0.1:{port}"
        return {
            "state": st,
            "port": port,
            "url": base_url,
            "embed_url": f"{base_url}/?embed=1",
            "full_url": f"{base_url}/",
            "mcp_url": f"http://127.0.0.1:{port}/mcp",
            "managed": alive,
            "listening": listening,
            "built": built,
            "installed": installed,
            "dir": str(RUDRA_EYE_DIR),
            "last_view": self.rudra_eye_last_view,
            "layers": RUDRA_EYE_LAYER_CATALOG,
            "uptime_s": round(time.time() - self.rudra_eye_started_at, 1) if (alive and self.rudra_eye_started_at) else None,
        }

    def start_rudra_eye(self) -> dict[str, Any]:
        if is_port_open(self.rudra_eye_port, "127.0.0.1"):
            return {"ok": True, "status": self.get_rudra_eye_status(), "note": "Rudra EYE already listening"}
        if not (RUDRA_EYE_DIR / "dist" / "index.html").is_file():
            return {"ok": False, "error": f"Rudra EYE build missing at {RUDRA_EYE_DIR / 'dist'}. Run build first."}
        npm_cmd = shutil.which("npm") or (r"C:\Program Files\nodejs\npm.cmd" if IS_WINDOWS else "npm")
        vite_bin = RUDRA_EYE_DIR / "node_modules" / "vite" / "bin" / "vite.js"
        node_bin = shutil.which("node") or (r"C:\Program Files\nodejs\node.exe" if IS_WINDOWS else "node")
        if vite_bin.is_file() and Path(node_bin).is_file():
            cmd = [node_bin, str(vite_bin), "preview", "--host", self.rudra_eye_host, "--port", str(self.rudra_eye_port), "--strictPort"]
        else:
            cmd = [npm_cmd, "run", "preview", "--", "--host", self.rudra_eye_host, "--port", str(self.rudra_eye_port), "--strictPort"]

        env = os.environ.copy()
        env.update(self.vault.get_effective_env_overrides())
        self._append_rudra_eye_log("rudra", f"Starting Rudra EYE server on {self.rudra_eye_host}:{self.rudra_eye_port}")
        proc = subprocess.Popen(
            cmd, cwd=str(RUDRA_EYE_DIR), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", env=env,
            creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
        )
        with self._lock:
            self.rudra_eye_proc = proc
            self.rudra_eye_started_at = time.time()
            self.rudra_eye_state = "booting"
        self.hub.publish("rudra_eye_state", self.get_rudra_eye_status())

        def pump(pipe: Any, name: str) -> None:
            for line in iter(pipe.readline, ""):
                if not line:
                    break
                self._append_rudra_eye_log(name, line)

        threading.Thread(target=pump, args=(proc.stdout, "stdout"), daemon=True).start()
        threading.Thread(target=pump, args=(proc.stderr, "stderr"), daemon=True).start()

        def watch() -> None:
            for _ in range(80):
                if proc.poll() is not None:
                    break
                if is_port_open(self.rudra_eye_port, "127.0.0.1", 0.15):
                    with self._lock:
                        self.rudra_eye_state = "ready"
                    self.hub.publish("rudra_eye_state", self.get_rudra_eye_status())
                    break
                time.sleep(0.25)
            rc = proc.wait()
            with self._lock:
                if self.rudra_eye_proc is proc:
                    self.rudra_eye_proc = None
                    self.rudra_eye_started_at = None
                    self.rudra_eye_state = "offline"
            self._append_rudra_eye_log("rudra", f"Rudra EYE exited (code {rc})")
            self.hub.publish("rudra_eye_state", self.get_rudra_eye_status())

        threading.Thread(target=watch, daemon=True).start()
        for _ in range(28):
            if proc.poll() is not None:
                return {"ok": False, "error": "Rudra EYE exited unexpectedly; check Rudra EYE logs.", "status": self.get_rudra_eye_status()}
            if is_port_open(self.rudra_eye_port, "127.0.0.1", 0.15):
                break
            time.sleep(0.2)
        return {"ok": True, "status": self.get_rudra_eye_status()}

    def stop_rudra_eye(self) -> dict[str, Any]:
        with self._lock:
            proc = self.rudra_eye_proc
        if proc is not None and proc.poll() is None:
            try:
                if IS_WINDOWS:
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=5, creationflags=CREATE_NO_WINDOW)
                else:
                    proc.terminate()
                    proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        with self._lock:
            self.rudra_eye_proc = None
            self.rudra_eye_started_at = None
            self.rudra_eye_state = "offline"
        st = self.get_rudra_eye_status()
        self.hub.publish("rudra_eye_state", st)
        return {"ok": True, "status": st}

    def call_rudra_eye_mcp(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Call Rudra EYE's native /mcp JSON-RPC endpoint directly."""
        url = f"http://127.0.0.1:{self.rudra_eye_port}/mcp"
        payload = {"jsonrpc": "2.0", "id": secrets.token_hex(4), "method": method, "params": params or {}}
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "Host": f"127.0.0.1:{self.rudra_eye_port}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=18) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            return {"error": f"HTTP {exc.code}: {body[:300]}"}
        except Exception as exc:
            return {"error": str(exc)}

    def dispatch_geo_view(self, view: dict[str, Any], label: str = "RUDRA-AI Geo Command", open_tab: bool = True) -> dict[str, Any]:
        """Send a live view command into the embedded Rudra EYE globe via SSE."""
        if not is_port_open(self.rudra_eye_port, "127.0.0.1"):
            self.start_rudra_eye()
        cmd = {"id": f"rv_{secrets.token_hex(4)}", "view": view, "label": label, "open_tab": open_tab, "ts": utc_now_iso()}
        self.rudra_eye_last_view = cmd
        self.hub.publish("geo_command", cmd)
        self.db.add_history({
            "id": cmd["id"], "prompt": label, "route": "geo", "mode": "copilot",
            "target_app": "Rudra EYE", "status": "done", "steps_ok": 1,
            "summary": json.dumps(view)[:220], "origin": "rudra", "started_at": cmd["ts"], "finished_at": utc_now_iso(), "exit_code": 0,
        })
        return {"ok": True, "command": cmd, "rudra_eye": self.get_rudra_eye_status()}

    # ----- Freefall Brain Lifecycle -----

    def _append_brain_log(self, stream: str, line: str) -> None:
        clean = self.vault.scrub(strip_ansi(line.rstrip("\r\n")))
        if not clean:
            return
        entry = {"ts": utc_now_iso(), "stream": stream, "text": clean}
        with self._lock:
            self.brain_logs.append(entry)
            if len(self.brain_logs) > 300:
                self.brain_logs = self.brain_logs[-300:]
        self.hub.publish("brain_log", entry)

    def get_brain_status(self) -> dict[str, Any]:
        with self._lock:
            proc = self.brain_proc
            alive = proc is not None and proc.poll() is None
            port = self.brain_port
        listening = is_port_open(port)
        if alive and listening:
            st = "ready"
        elif alive:
            st = "booting"
        elif listening:
            st = "external"
        elif self.brain_state == "error":
            st = "error"
        else:
            st = "offline"
        return {
            "state": st, "port": port, "url": f"ws://127.0.0.1:{port}/v1/session",
            "managed": alive, "pid": proc.pid if alive else None, "listening": listening,
            "owner_verified": bool(alive and self.brain_owner_token),
            "provider_override": self.brain_provider_override, "decider_override": self.brain_decider_override,
            "uptime_s": round(time.time() - self.brain_started_at, 1) if (alive and self.brain_started_at) else None,
            "error": self.brain_error,
            "installed": BRAIN_PYTHON.is_file() and (WINDOWS_CLIENT.is_file() if IS_WINDOWS else True),
        }

    def start_brain(self, port: int = 8765, provider: str | None = None, decider: str | None = None, only_named_hosted: bool = True) -> dict[str, Any]:
        if not BRAIN_PYTHON.is_file():
            return {"ok": False, "error": f"RUDRA-AI brain Python not found: {BRAIN_PYTHON}"}
        port = max(1024, min(65535, int(port)))
        with self._lock:
            if self.brain_proc is not None and self.brain_proc.poll() is None:
                return {"ok": True, "status": self.get_brain_status()}
        if is_port_open(port):
            return {"ok": False, "error": f"Port {port} is busy (another RUDRA-AI brain). Click Reclaim Port.", "port_busy": True}

        token = secrets.token_hex(32)
        if provider and provider.startswith("openai-compatible:"):
            active_custom = get_active_custom_profile()
            custom_openai_active = bool(active_custom and custom_profile_vendor(active_custom) == "openai-compatible")
            fl_key = self._freellmapi_key()
            if fl_key and not custom_openai_active:
                fl_base = read_freellmapi_settings()["base_url"]
                if not freellmapi_config_wired(fl_base):
                    ensure_freellmapi_freefall_config(fl_base)
        args = [str(BRAIN_PYTHON), "-I", "-B", "-m", "freefall.cli", "serve", "--port", str(port)]
        if only_named_hosted:
            args.append("--only-named-hosted")
        if provider:
            args.extend(["--provider", provider])
        if decider:
            args.extend(["--decider", decider])

        env = os.environ.copy()
        env.update(self.vault.get_effective_env_overrides())
        env["FREEFALL_OWNER_TOKEN"] = token
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        self._append_brain_log("rudra", f"Starting owner-verified RUDRA-AI brain on 127.0.0.1:{port}")
        proc = subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace", env=env,
            creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
        )
        with self._lock:
            self.brain_proc = proc
            self.brain_port = port
            self.brain_owner_token = token
            self.brain_provider_override = provider
            self.brain_decider_override = decider
            self.brain_started_at = time.time()
            self.brain_state = "booting"
            self.brain_error = None
        self.hub.publish("brain_state", self.get_brain_status())

        def pump(pipe: Any, name: str) -> None:
            for line in iter(pipe.readline, ""):
                if not line:
                    break
                self._append_brain_log(name, line)

        threading.Thread(target=pump, args=(proc.stdout, "stdout"), daemon=True).start()
        threading.Thread(target=pump, args=(proc.stderr, "stderr"), daemon=True).start()

        def watch() -> None:
            for _ in range(120):
                if proc.poll() is not None:
                    break
                if is_port_open(port, "127.0.0.1", 0.15):
                    with self._lock:
                        self.brain_state = "ready"
                    self.hub.publish("brain_state", self.get_brain_status())
                    break
                time.sleep(0.25)
            rc = proc.wait()
            with self._lock:
                if self.brain_proc is proc:
                    self.brain_proc = None
                    self.brain_owner_token = None
                    self.brain_started_at = None
                    self.brain_state = "error" if rc not in (0, -15, 1) else "offline"
                    self.brain_error = f"Brain exited with code {rc}" if self.brain_state == "error" else None
            self.hub.publish("brain_state", self.get_brain_status())

        threading.Thread(target=watch, daemon=True).start()
        for _ in range(28):
            if proc.poll() is not None:
                return {"ok": False, "error": "Brain exited immediately; check logs.", "status": self.get_brain_status()}
            if is_port_open(port, "127.0.0.1", 0.15):
                break
            time.sleep(0.2)
        return {"ok": True, "status": self.get_brain_status()}

    def stop_brain(self) -> dict[str, Any]:
        with self._lock:
            proc = self.brain_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=4)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        with self._lock:
            self.brain_proc = None
            self.brain_owner_token = None
            self.brain_started_at = None
            self.brain_provider_override = None
            self.brain_decider_override = None
            self.brain_state = "offline"
            self.brain_error = None
        st = self.get_brain_status()
        self.hub.publish("brain_state", st)
        return {"ok": True, "status": st}

    def reclaim_port(self, port: int = 8765) -> dict[str, Any]:
        self.stop_brain()
        killed = []
        for info in list_freefall_brain_processes():
            pid = int(info.get("ProcessId", 0))
            if pid > 0:
                try:
                    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=5, creationflags=CREATE_NO_WINDOW)
                    killed.append(pid)
                except Exception:
                    pass
        time.sleep(0.35)
        st = self.get_brain_status()
        self.hub.publish("brain_state", st)
        return {"ok": True, "killed": killed, "status": st}

    def restart_brain(self, port: int | None = None, provider: str | None = None, decider: str | None = None) -> dict[str, Any]:
        tp = int(port or self.brain_port or 8765)
        prov = provider if provider is not None else self.brain_provider_override
        dec = decider if decider is not None else self.brain_decider_override
        self.stop_brain()
        time.sleep(0.3)
        if is_port_open(tp):
            self.reclaim_port(tp)
        return self.start_brain(port=tp, provider=prov, decider=dec)

    # ----- Desktop Task Execution (Freefall Client) -----

    def _emit_task_line(self, stream: str, text: str, kind: str | None = None) -> None:
        clean = self.vault.scrub(strip_ansi(text.rstrip("\r\n")))
        if not clean:
            return
        if kind is None:
            low = clean.lower()
            if clean.startswith("say:"):
                kind = "say"
            elif "ok=true" in low:
                kind = "step_ok"
            elif "ok=false" in low or low.startswith("error:"):
                kind = "error"
            elif low.startswith("session "):
                kind = "session"
            elif low.startswith("hosted services:"):
                kind = "egress"
            elif "brain not verified" in low:
                kind = "warn"
            else:
                kind = stream
        entry = {"ts": utc_now_iso(), "stream": stream, "kind": kind, "text": clean}
        with self._lock:
            self.task_lines.append(entry)
            if len(self.task_lines) > 500:
                self.task_lines = self.task_lines[-500:]
            if self.task_active is not None:
                if kind == "say":
                    self.task_active["last_say"] = clean[4:].strip()
                elif kind == "step_ok":
                    self.task_active["steps_ok"] = self.task_active.get("steps_ok", 0) + 1
        self.hub.publish("task_line", entry)

    def run_task(self, text: str, mode: str = "dry-run", private_app: str | None = None, seconds: int | None = None, fake: bool = False, accept_consent: bool = False, origin: str = "desktop") -> dict[str, Any]:
        task_text = (text or "").strip()
        if not task_text:
            return {"ok": False, "error": "Enter a command or task prompt."}
        if mode not in ("dry-run", "background", "guide"):
            return {"ok": False, "error": f"Unsupported mode: {mode}"}

        # If running headless (VPS / no local Windows client), queue for online paired PC node!
        if not IS_WINDOWS or not WINDOWS_CLIENT.is_file():
            nodes = [n for n in self.db.list_nodes() if n["online"] and "freefall-desktop" in n["capabilities"]]
            target_id = nodes[0]["id"] if nodes else "any"
            job = self.db.enqueue_node_job(target_id, task_text, mode, private_app)
            self._emit_task_line("rudra", f"Queued desktop task {job['id']} for paired PC node ({'online' if nodes else 'will run when PC connects'}).", "warn")
            return {"ok": True, "queued_node_job": job, "note": "No local desktop client on this host; queued for paired PC."}

        if mode == "background" and not fake and not (private_app or "").strip():
            return {"ok": False, "error": "Background mode requires a Private Target App."}

        with self._lock:
            if self.task_proc is not None and self.task_proc.poll() is None:
                return {"ok": False, "error": "A task is already running. Stop it first."}

        bstatus = self.get_brain_status()
        if not bstatus["listening"]:
            started = self.start_brain(port=self.brain_port, provider=("fake:demo" if fake else None), decider=("local" if fake else None))
            if not started.get("ok"):
                return started
            bstatus = self.get_brain_status()

        args = [str(WINDOWS_CLIENT)]
        if fake:
            args.append("--fake")
        args.extend(["--brain", bstatus["url"], "--mode", mode, "--text", task_text])
        if private_app and private_app.strip():
            args.extend(["--private", private_app.strip()])
        if seconds and int(seconds) > 0:
            args.extend(["--seconds", str(max(1, min(600, int(seconds))))])
        if accept_consent:
            args.append("--yes")

        env = os.environ.copy()
        if self.brain_owner_token and bstatus["managed"]:
            env["FREEFALL_OWNER_TOKEN"] = self.brain_owner_token
            env["FREEFALL_OWNER_BRAIN"] = bstatus["url"]
        else:
            env.pop("FREEFALL_OWNER_TOKEN", None)
            env.pop("FREEFALL_OWNER_BRAIN", None)

        tid = f"t_{secrets.token_hex(4)}"
        meta = {
            "id": tid, "text": task_text, "mode": mode, "private_app": (private_app or "").strip() or None,
            "fake": bool(fake), "seconds": int(seconds) if seconds else None, "origin": origin,
            "started_at": utc_now_iso(), "status": "running", "steps_ok": 0, "last_say": None, "exit_code": None,
        }
        with self._lock:
            self.task_lines = []
            self.task_active = meta
            self.task_consent_pending = None
            self.task_last_params = {"text": task_text, "mode": mode, "private_app": meta["private_app"], "seconds": meta["seconds"], "fake": bool(fake)}
        self.hub.publish("task_state", {"active": meta, "running": True})
        self._emit_task_line("rudra", f"Dispatching {mode} task via RUDRA-AI engine…", "studio")

        proc = subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", env=env,
            creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
        )
        with self._lock:
            self.task_proc = proc

        collected: list[str] = []
        clock = threading.Lock()

        def handle(stream_name: str, pipe: Any) -> None:
            for line in iter(pipe.readline, ""):
                if not line:
                    break
                clean = strip_ansi(line.rstrip("\r\n"))
                if clean:
                    with clock:
                        collected.append(clean)
                    self._emit_task_line(stream_name, clean)

        to = threading.Thread(target=handle, args=("stdout", proc.stdout), daemon=True)
        te = threading.Thread(target=handle, args=("stderr", proc.stderr), daemon=True)
        to.start()
        te.start()

        def watch() -> None:
            rc = proc.wait()
            to.join(timeout=1.5)
            te.join(timeout=1.5)
            with clock:
                joined = "\n".join(collected)
            low = joined.lower()
            needs_consent = not fake and not accept_consent and rc != 0 and any(k in low for k in ("--yes", "no terminal", "not accepted", "press enter", "before the first frame"))
            with self._lock:
                self.task_proc = None
                if needs_consent:
                    svc = [l for l in collected if any(t in l.lower() for t in ("hosted", "service", "send", "share", "openrouter", "openai", "anthropic", "gemini", "deepseek", "vercel", "enter", "--yes", "not accepted", "screen"))]
                    payload = {"task_id": tid, "message": "\n".join(svc[-10:]) or joined[-600:], "params": self.task_last_params}
                    self.task_consent_pending = payload
                    meta["status"] = "consent_required"
                    meta["exit_code"] = rc
                else:
                    self.task_consent_pending = None
                    meta["exit_code"] = rc
                    meta["finished_at"] = utc_now_iso()
                    if meta.get("status") != "stopped":
                        meta["status"] = "done" if rc == 0 else "error"
            if needs_consent:
                self.hub.publish("consent_required", payload)
                self.hub.publish("task_state", {"active": meta, "running": False})
                return
            self.db.add_history({
                "id": tid, "prompt": self.vault.scrub(task_text), "route": "desktop", "mode": mode,
                "target_app": meta["private_app"], "status": meta["status"], "steps_ok": meta["steps_ok"],
                "summary": meta["last_say"], "origin": origin, "started_at": meta["started_at"],
                "finished_at": meta.get("finished_at"), "exit_code": rc,
            })
            self.hub.publish("task_state", {"active": meta, "running": False})

        threading.Thread(target=watch, daemon=True).start()
        return {"ok": True, "task": meta}

    def respond_consent(self, allow: bool) -> dict[str, Any]:
        with self._lock:
            pending = self.task_consent_pending
            self.task_consent_pending = None
        if not allow:
            return {"ok": True, "accepted": False}
        if not pending or not pending.get("params"):
            return {"ok": False, "error": "No pending consent"}
        p = pending["params"]
        return self.run_task(p["text"], p["mode"], p.get("private_app"), p.get("seconds"), bool(p.get("fake")), accept_consent=True)

    def stop_task(self) -> dict[str, Any]:
        with self._lock:
            proc = self.task_proc
            if self.task_active is not None:
                self.task_active["status"] = "stopped"
            self.task_consent_pending = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            self._emit_task_line("rudra", "Task stopped by user", "warn")
        return {"ok": True}

    # ----- Smart Unified Orchestrator (Auto-routes Geo + Desktop + 24/7 Schedules) -----

    def smart_command(self, text: str, mode: str = "dry-run", private_app: str | None = None, seconds: int | None = 60, fake: bool = False, origin: str = "omni") -> dict[str, Any]:
        intent = parse_intent(text)
        route = intent["route"]
        result: dict[str, Any] = {"ok": True, "intent": intent, "actions": []}

        # If recurring schedule requested, persist in SQLite 24/7 queue!
        if intent.get("interval_s"):
            sched = self.db.add_schedule(
                name=text[:48],
                prompt=text,
                route="geo" if route in ("geo", "hybrid") else "desktop",
                interval_s=intent["interval_s"],
            )
            result["schedule"] = sched
            result["actions"].append(f"Scheduled 24/7 every {intent['interval_s']}s")
            self.hub.publish("schedule_updated", {"schedule": sched})

        if route in ("geo", "hybrid") and intent.get("view"):
            self._emit_task_line("rudra", f"[GEO-BRIDGE] Operating Rudra EYE → {intent['summary']}", "step_ok")
            geo_res = self.dispatch_geo_view(intent["view"], label=text, open_tab=True)
            result["geo"] = geo_res
            result["actions"].append(intent["summary"])
            # Also query Rudra EYE MCP live feed in background when relevant
            if intent.get("mcp_query") and is_port_open(self.rudra_eye_port, "127.0.0.1"):
                def fetch_mcp() -> None:
                    tl = self.call_rudra_eye_mcp("tools/list")
                    if "result" in tl:
                        names = [t.get("name") for t in (tl["result"].get("tools") or [])[:6]]
                        self._emit_task_line("rudra", f"[RUDRA-EYE-MCP] Connected ({len(tl['result'].get('tools') or [])} live tools: {', '.join(str(n) for n in names)})", "session")
                threading.Thread(target=fetch_mcp, daemon=True).start()

        if route in ("desktop", "hybrid"):
            tr = self.run_task(text=text, mode=mode, private_app=private_app, seconds=seconds, fake=fake, origin=origin)
            result["task"] = tr
            if not tr.get("ok"):
                result["ok"] = False
                result["error"] = tr.get("error")
            else:
                result["actions"].append("Dispatched to RUDRA-AI desktop engine")

        return result

    # ----- 24/7 Background Scheduler -----

    def _scheduler_loop(self) -> None:
        while not self._stop_event.wait(10.0):
            try:
                now = time.time()
                for s in self.db.list_schedules():
                    if not s.get("enabled"):
                        continue
                    if (now - float(s.get("last_run_at") or 0)) < int(s["interval_s"]):
                        continue
                    sid = s["id"]
                    prompt = s["prompt"]
                    if s["route"].startswith("workspace:"):
                        worker = getattr(self, "workspace", None)
                        if worker is None:
                            continue
                        try:
                            _, team, *engines = s["route"].split(":")
                            worker.run({"workspace": s["target_node"], "prompt": prompt,
                                        "team": team, "engines": engines or ["codex"]}, scheduled=True)
                            self.db.mark_schedule_run(sid, "queued")
                        except ValueError as exc:
                            self.db.mark_schedule_run(sid, str(exc))
                    elif s["route"] == "geo":
                        intent = parse_intent(prompt)
                        if intent.get("view"):
                            self.dispatch_geo_view(intent["view"], label=f"[24/7] {prompt}", open_tab=False)
                        self.db.mark_schedule_run(sid, "geo_dispatched")
                    else:
                        # Dispatch to paired PC node if headless, or dry-run locally if idle
                        nodes = [n for n in self.db.list_nodes() if n["online"] and "freefall-desktop" in n["capabilities"]]
                        if nodes:
                            self.db.enqueue_node_job(nodes[0]["id"], prompt, "dry-run", None)
                            self.db.mark_schedule_run(sid, "sent_to_node")
                        elif not (self.task_proc and self.task_proc.poll() is None):
                            self.db.enqueue_node_job("any", prompt, "dry-run", None)
                            self.db.mark_schedule_run(sid, "queued_waiting_node")
                    self.hub.publish("schedule_updated", {"id": sid})
            except Exception as exc:
                log_rudra(f"scheduler err: {exc}")

    # ----- MCP HTTP Server (Freefall) -----

    def get_mcp_status(self) -> dict[str, Any]:
        with self._lock:
            alive = self.mcp_proc is not None and self.mcp_proc.poll() is None
            return {"running": alive, "port": self.mcp_port, "url": f"http://127.0.0.1:{self.mcp_port}/mcp", "token": self.mcp_token if alive else None, "logs": self.mcp_logs[-60:]}

    def start_mcp(self, port: int = 8766) -> dict[str, Any]:
        if not BRAIN_PYTHON.is_file():
            return {"ok": False, "error": "RUDRA-AI brain not available."}
        port = max(1024, min(65535, int(port)))
        with self._lock:
            if self.mcp_proc is not None and self.mcp_proc.poll() is None:
                return {"ok": True, "status": self.get_mcp_status()}
        if is_port_open(port):
            return {"ok": False, "error": f"Port {port} busy."}
        token = secrets.token_hex(24)
        env = os.environ.copy()
        env.update(self.vault.get_effective_env_overrides())
        env["FREEFALL_MCP_TOKEN"] = token
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.Popen(
            [str(BRAIN_PYTHON), "-I", "-B", "-m", "freefall.cli", "mcp", "--http", f"127.0.0.1:{port}"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
            env=env, creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
        )
        with self._lock:
            self.mcp_proc = proc
            self.mcp_port = port
            self.mcp_token = token
            self.mcp_logs = [{"ts": utc_now_iso(), "text": f"MCP HTTP listening on 127.0.0.1:{port}/mcp"}]
        time.sleep(0.5)
        st = self.get_mcp_status()
        self.hub.publish("mcp_state", st)
        return {"ok": True, "status": st}

    def stop_mcp(self) -> dict[str, Any]:
        with self._lock:
            proc = self.mcp_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        with self._lock:
            self.mcp_proc = None
            self.mcp_token = None
        st = self.get_mcp_status()
        self.hub.publish("mcp_state", st)
        return {"ok": True, "status": st}

    # ----- FreeLLMAPI Local Router Integration -----

    def _freellmapi_key(self) -> str:
        eff = self.vault.get_effective_env_overrides()
        return str(eff.get("FREELLMAPI_API_KEY") or os.environ.get("FREELLMAPI_API_KEY") or "").strip()

    def get_freellmapi_status(self, probe: bool = True) -> dict[str, Any]:
        settings = read_freellmapi_settings()
        base_url = settings["base_url"]
        key = self._freellmapi_key()
        db = find_local_freellmapi_db()
        out: dict[str, Any] = {
            "ok": True,
            "base_url": base_url,
            "dashboard_url": base_url[:-3] if base_url.endswith("/v1") else base_url,
            "configured": bool(key),
            "config_wired": freellmapi_config_wired(base_url),
            "local_db_available": bool(db),
            "running": None,
            "authenticated": None,
            "model_count": None,
            "latency_ms": None,
            "error": "",
        }
        if probe:
            out.update(freellmapi_probe(base_url, key))
        return out

    def connect_freellmapi(self, api_key: str = "", base_url: str = "", auto_local: bool = False, persist: bool = True, set_provider: bool = False, provider: str = "") -> dict[str, Any]:
        settings = read_freellmapi_settings()
        key = (api_key or "").strip()
        if not key and auto_local:
            key = read_local_freellmapi_key() or ""
        if not key:
            key = self._freellmapi_key()
        requested = normalize_freellmapi_base_url(base_url) if (base_url or "").strip() else settings["base_url"]
        candidates: list[str] = []
        for cand in (requested, settings["base_url"], FREELMAPI_DEFAULT_BASE_URL, "http://127.0.0.1:3001/v1"):
            nc = normalize_freellmapi_base_url(cand)
            if nc not in candidates:
                candidates.append(nc)
        chosen = requested
        probe_res: dict[str, Any] | None = None
        # Explicit base URL wins; otherwise auto-detect whichever local FreeLLMAPI port responds.
        if not (base_url or "").strip() or auto_local:
            for cand in candidates:
                pr = freellmapi_probe(cand, key, timeout=1.8)
                if pr.get("running"):
                    chosen = cand
                    probe_res = pr
                    break
        if probe_res is None:
            probe_res = freellmapi_probe(chosen, key, timeout=5.0)
        if not key:
            return {"ok": False, "error": "FreeLLMAPI unified key required. Paste it or click Auto-Connect Local.", "status": self.get_freellmapi_status(probe=False)}
        if probe_res.get("running") and not probe_res.get("authenticated"):
            return {"ok": False, "error": probe_res.get("error") or "FreeLLMAPI rejected the unified key.", "status": {**self.get_freellmapi_status(probe=False), **probe_res}}
        persisted = False
        saved = False
        if (api_key or "").strip() or auto_local:
            try:
                kres = self.vault.set_key("FREELLMAPI_API_KEY", key, bool(persist))
                persisted = bool(kres.get("persisted"))
            except RuntimeError:
                kres = self.vault.set_key("FREELLMAPI_API_KEY", key, False)
                persisted = False
            saved = True
        write_freellmapi_settings({"base_url": chosen})
        wants_activate = bool(set_provider or (provider or "").strip())
        active_custom = get_active_custom_profile()
        custom_openai_blocks = bool(active_custom and custom_profile_vendor(active_custom) == "openai-compatible" and not wants_activate)
        if not custom_openai_blocks:
            if wants_activate and active_custom:
                dres = self.deactivate_custom_provider()
                if not dres.get("ok"):
                    return {"ok": False, "error": dres.get("error") or "Could not switch off the active custom provider.", "status": self.get_freellmapi_status(probe=False)}
            cfg_res = ensure_freellmapi_freefall_config(chosen)
            if not cfg_res.get("ok"):
                return {"ok": False, "error": cfg_res.get("error") or "Could not update Freefall config.", "status": self.get_freellmapi_status(probe=False)}
        if wants_activate:
            prov = (provider or "").strip() or "openai-compatible:auto"
            if not prov.startswith("openai-compatible:"):
                prov = "openai-compatible:" + prov
            merged = read_config_dict()
            merged["provider"] = prov
            p_res = write_config_text(dict_to_toml(merged))
            if not p_res.get("ok"):
                return {"ok": False, "error": p_res.get("error") or "Could not set active provider.", "status": self.get_freellmapi_status(probe=False)}
        st = self.get_freellmapi_status(probe=True)
        return {"ok": True, "saved": saved, "persisted": persisted, "auto_local": bool(auto_local), "status": st, "config_file": read_config_dict()}

    # ----- Custom Model Providers (OpenAI-Compatible / Anthropic-Compatible) -----

    def get_custom_providers(self) -> dict[str, Any]:
        store = read_custom_store()
        cfg = read_config_dict()
        active_prof = get_active_custom_profile(cfg)
        active_id = active_prof["id"] if active_prof else None
        rows: list[dict[str, Any]] = []
        for p in store.get("providers") or []:
            sources = self.vault.key_sources(str(p.get("env") or ""))
            spec = custom_profile_spec(p)
            kind = custom_profile_kind(p.get("kind"))
            rows.append({
                **p,
                "kind": kind,
                "kind_label": "Anthropic-Compatible" if kind == "anthropic" else "OpenAI-Compatible",
                "vendor": custom_profile_vendor(p),
                "spec": spec,
                "has_key": bool(sources),
                "key_in_vault": "vault" in sources,
                "key_in_session": "session" in sources,
                "key_sources": sources,
                "active": bool(active_id and p.get("id") == active_id),
                "config_wired": custom_config_wired(p, cfg),
            })
        return {
            "ok": True,
            "providers": rows,
            "active_id": active_id,
            "stored_active_id": store.get("active_id"),
            "has_dpapi": bool(self.vault._has_dpapi),
            "defaults": {
                "openai": {"base_url": DEFAULT_OPENAI_COMPAT_BASE_URL, "path": "/chat/completions", "model_hint": "qwen2.5-vl:7b or gpt-4o-mini"},
                "anthropic": {"base_url": DEFAULT_ANTHROPIC_BASE_URL, "path": "/messages", "model_hint": "claude-sonnet-4-6"},
            },
        }

    def test_custom_provider(self, data: dict[str, Any]) -> dict[str, Any]:
        pid = str(data.get("id") or "").strip()
        store = read_custom_store()
        saved = find_custom_profile(store, pid) if pid else None
        kind = custom_profile_kind(data.get("kind") if data.get("kind") is not None else (saved or {}).get("kind"))
        base_raw = data.get("base_url") if data.get("base_url") not in (None, "") else (saved or {}).get("base_url", "")
        base_url, err = normalize_custom_base_url(kind, base_raw)
        if err:
            return {"ok": False, "error": err, "models": [], "count": 0, "latency_ms": 0.0}
        api_key = str(data.get("api_key") or "").strip()
        if not api_key and saved:
            env_name = str(saved.get("env") or custom_key_env_for_id(saved["id"]))
            api_key = str(self.vault.get_effective_env_overrides().get(env_name) or os.environ.get(env_name) or "")
        model = str(data.get("model") if data.get("model") is not None else (saved or {}).get("model", "")).strip()
        res = custom_provider_probe(kind, base_url, api_key or None, model=model, timeout=8.0)
        res["ok"] = bool(res.get("ok"))
        res["kind"] = kind
        res["base_url"] = base_url
        res["error"] = self.vault.scrub(str(res.get("error") or ""))
        res["note"] = self.vault.scrub(str(res.get("note") or ""))
        res["used_saved_key"] = bool(not str(data.get("api_key") or "").strip() and saved and api_key)
        return res

    def save_custom_provider(self, data: dict[str, Any], activate: bool = False) -> dict[str, Any]:
        store = read_custom_store()
        pid = str(data.get("id") or "").strip()
        existing = find_custom_profile(store, pid) if pid else None
        if existing is None:
            pid = "cp_" + secrets.token_hex(5)
        old_kind = str(existing.get("kind")) if existing else ""
        kind = custom_profile_kind(data.get("kind") if data.get("kind") is not None else (existing or {}).get("kind"))
        name = str(data.get("name") if data.get("name") is not None else (existing or {}).get("name") or "").strip()[:80]
        if not name:
            name = "Anthropic-Compatible" if kind == "anthropic" else "OpenAI-Compatible"
        base_raw = data.get("base_url") if "base_url" in data and data.get("base_url") is not None else (existing or {}).get("base_url", "")
        base_url, err = normalize_custom_base_url(kind, base_raw)
        if err:
            return {"ok": False, "error": err}
        model = str(data.get("model") if data.get("model") is not None else (existing or {}).get("model", "")).strip()
        if not model:
            return {"ok": False, "error": "Model name is required (for example qwen2.5-vl:7b or claude-sonnet-4-6)."}
        if not re.match(r"^[A-Za-z0-9_.:@/\-]{1,200}$", model):
            return {"ok": False, "error": "Model name contains unsupported characters."}
        env_name = str(existing.get("env")) if existing and is_custom_key_env(str(existing.get("env"))) else custom_key_env_for_id(pid)
        was_active = bool(existing and (store.get("active_id") == existing.get("id") or (get_active_custom_profile() or {}).get("id") == existing.get("id")))
        if existing and was_active and old_kind and old_kind != kind:
            cfg_old = read_config_dict()
            if custom_config_wired(existing, cfg_old) or get_active_custom_profile(cfg_old):
                restore_custom_vendor_defaults(cfg_old, old_kind, read_freellmapi_settings()["base_url"], bool(self._freellmapi_key()))
                write_config_text(dict_to_toml(cfg_old))
        key_saved = False
        persisted = False
        api_key = str(data.get("api_key") or "").strip()
        if api_key:
            try:
                kres = self.vault.set_key(env_name, api_key, bool(data.get("persist_key", True)))
                persisted = bool(kres.get("persisted"))
                key_saved = True
            except RuntimeError:
                self.vault.set_key(env_name, api_key, False)
                persisted = False
                key_saved = True
        now = utc_now_iso()
        if existing:
            existing.update({
                "name": name, "kind": kind, "base_url": base_url, "model": model,
                "env": env_name, "updated_at": now,
            })
            row = existing
        else:
            row = {
                "id": pid, "name": name, "kind": kind, "base_url": base_url, "model": model,
                "env": env_name, "created_at": now, "updated_at": now,
            }
            store.setdefault("providers", []).append(row)
        write_custom_store(store)
        # Saving edits to the currently active profile re-wires config.toml immediately,
        # so model / base URL / protocol changes never leave a stale provider behind.
        should_activate = bool(activate or was_active)
        out: dict[str, Any] = {
            "ok": True, "provider": row, "key_saved": key_saved, "persisted": persisted,
            "status": self.get_custom_providers(), "rewired_active": bool(was_active),
        }
        if should_activate:
            act = self.activate_custom_provider(pid, preserve_previous=was_active)
            out["activated"] = bool(act.get("ok"))
            if not act.get("ok"):
                out["ok"] = False
                out["error"] = act.get("error") or "Profile saved, but activation failed."
            else:
                out["provider_spec"] = act.get("provider_spec")
                out["warning"] = act.get("warning") or ""
                out["config_file"] = act.get("config_file") or {}
                out["config_effective"] = act.get("config_effective") or {}
            out["status"] = self.get_custom_providers()
        return out

    def activate_custom_provider(self, pid: str, preserve_previous: bool = False) -> dict[str, Any]:
        store = read_custom_store()
        prof = find_custom_profile(store, str(pid or ""))
        if not prof:
            return {"ok": False, "error": "Custom provider not found."}
        cfg = read_config_dict()
        prev_active = get_active_custom_profile(cfg)
        if prev_active and prev_active.get("id") != prof.get("id"):
            restore_custom_vendor_defaults(cfg, str(prev_active.get("kind")), read_freellmapi_settings()["base_url"], bool(self._freellmapi_key()))
        if not prev_active and not preserve_previous:
            current_provider = str(cfg.get("provider") or "").strip()
            known_custom_specs = {custom_profile_spec(p) for p in store.get("providers") or []}
            if current_provider not in known_custom_specs and not store.get("previous_provider"):
                # Remember the official provider that was active before the first custom
                # override so Restore Official can bring it back cleanly.
                store["previous_provider"] = current_provider
        wire_custom_profile_into_config(cfg, prof)
        res = write_config_text(dict_to_toml(cfg))
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error") or "Could not write Freefall config.toml."}
        prev_saved = str(store.get("previous_provider") or "")
        store = read_custom_store()
        store["active_id"] = prof["id"]
        store["previous_provider"] = prev_saved
        write_custom_store(store)
        sources = self.vault.key_sources(str(prof.get("env") or ""))
        warning = ""
        if not sources:
            warning = "No API key saved for this profile yet. Keyless localhost endpoints work; remote endpoints usually require a key."
        out: dict[str, Any] = {
            "ok": True, "provider": prof, "provider_spec": custom_profile_spec(prof),
            "status": self.get_custom_providers(), "config_file": read_config_dict(),
            "warning": warning,
        }
        out["config_effective"] = load_effective_config(self.vault.get_effective_env_overrides())
        return out

    def deactivate_custom_provider(self) -> dict[str, Any]:
        store = read_custom_store()
        cfg = read_config_dict()
        prof = get_active_custom_profile(cfg)
        if not prof and store.get("active_id"):
            prof = find_custom_profile(store, str(store.get("active_id")))
        restored_kind = ""
        restored_provider = ""
        if prof:
            current_provider = str(cfg.get("provider") or "").strip()
            was_wired_provider = current_provider == custom_profile_spec(prof)
            restore_custom_vendor_defaults(cfg, str(prof.get("kind")), read_freellmapi_settings()["base_url"], bool(self._freellmapi_key()))
            if was_wired_provider:
                prev_provider = str(store.get("previous_provider") or "").strip()
                known_custom_specs = {custom_profile_spec(p) for p in store.get("providers") or []}
                if prev_provider and prev_provider not in known_custom_specs:
                    cfg["provider"] = prev_provider
                    restored_provider = prev_provider
                else:
                    cfg.pop("provider", None)
            res = write_config_text(dict_to_toml(cfg))
            if not res.get("ok"):
                return {"ok": False, "error": res.get("error") or "Could not restore config.toml."}
            restored_kind = custom_profile_kind(prof.get("kind"))
        store = read_custom_store()
        if store.get("active_id") or store.get("previous_provider"):
            store["active_id"] = None
            store["previous_provider"] = ""
            write_custom_store(store)
        out: dict[str, Any] = {
            "ok": True, "restored_kind": restored_kind, "restored_provider": restored_provider,
            "status": self.get_custom_providers(), "config_file": read_config_dict(),
        }
        out["config_effective"] = load_effective_config(self.vault.get_effective_env_overrides())
        return out

    def delete_custom_provider(self, pid: str) -> dict[str, Any]:
        store = read_custom_store()
        prof = find_custom_profile(store, str(pid or ""))
        if not prof:
            return {"ok": False, "error": "Custom provider not found."}
        was_active = store.get("active_id") == prof.get("id")
        if was_active or (get_active_custom_profile() or {}).get("id") == prof.get("id"):
            dres = self.deactivate_custom_provider()
            if not dres.get("ok"):
                return dres
        store = read_custom_store()
        store["providers"] = [p for p in (store.get("providers") or []) if p.get("id") != prof.get("id")]
        if store.get("active_id") == prof.get("id"):
            store["active_id"] = None
        write_custom_store(store)
        try:
            self.vault.delete_key(str(prof.get("env") or ""))
        except Exception:
            pass
        out: dict[str, Any] = {"ok": True, "deleted": prof.get("id"), "status": self.get_custom_providers(), "config_file": read_config_dict()}
        out["config_effective"] = load_effective_config(self.vault.get_effective_env_overrides())
        return out

    def capture_screen_preview(self) -> dict[str, Any]:
        if not IS_WINDOWS:
            return {"ok": False, "error": "Manual capture is available on desktop hosts."}
        try:
            from PIL import ImageGrab

            img = ImageGrab.grab()
            w, h = img.size
            if w > 1100:
                img = img.resize((1100, int(h * (1100 / w))))
            buf = io.BytesIO()
            img.convert("RGB").save(buf, format="JPEG", quality=76, optimize=True)
            return {"ok": True, "width": w, "height": h, "data_url": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii"), "ts": utc_now_iso()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def bootstrap(self) -> dict[str, Any]:
        raw_cfg = {}
        try:
            raw_cfg = read_config_dict()
        except Exception:
            pass
        eff = load_effective_config(self.vault.get_effective_env_overrides())
        lan_ip = get_lan_ip()
        return {
            "brand": "RUDRA-AI",
            "version": "1.0.0",
            "desktop_core_version": "0.3.0",
            "rudra_eye_version": "0.4.0",
            "platform": sys.platform,
            "lan_ip": lan_ip,
            "hub_port": self.hub_port,
            "mobile_url": os.environ.get("RUDRA_PUBLIC_URL", f"http://{lan_ip}:{self.hub_port}"),
            "brain": self.get_brain_status(),
            "brain_logs": self.brain_logs[-120:],
            "rudra_eye": self.get_rudra_eye_status(),
            "rudra_eye_logs": self.rudra_eye_logs[-80:],
            "task": {
                "running": self.task_proc is not None and self.task_proc.poll() is None,
                "active": self.task_active,
                "lines": self.task_lines[-150:],
                "consent_pending": self.task_consent_pending,
            },
            "mcp": self.get_mcp_status(),
            "config_file": raw_cfg,
            "config_effective": eff,
            "keys": self.vault.status_list(),
            "freellmapi": self.get_freellmapi_status(probe=False),
            "custom_providers": self.get_custom_providers(),
            "consent": read_consent(),
            "presets": MODEL_PRESETS,
            "geo_presets": self.db.list_geo_presets(),
            "history": self.db.list_history(40),
            "schedules": self.db.list_schedules(),
            "nodes": self.db.list_nodes(),
            "node_jobs": self.db.list_node_jobs(20),
            "has_window_controls": bool(self.window_controller),
        }

    def shutdown(self) -> None:
        stop_workspace = self.window_controller.get("stop_workspace")
        if stop_workspace:
            stop_workspace()
        self._stop_event.set()
        self.stop_task()
        self.stop_mcp()
        self.stop_rudra_eye()
        if self.rudra_eye_proxy_server is not None:
            try:
                self.rudra_eye_proxy_server.shutdown()
            except Exception:
                pass
            self.rudra_eye_proxy_server = None
        self.stop_brain()


# ---------- Team Room • installed applications on this hub ----------
def _windows_apps():
    import winreg

    # The Start list also covers Store apps that have no uninstall key.
    shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run(
            [str(shell), "-NoLogo", "-NonInteractive", "-NoProfile", "-Command",
             "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
             "Get-StartApps | Select-Object -ExpandProperty Name | ConvertTo-Json -Compress"],
            capture_output=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW, check=True,
        )
        names = json.loads(result.stdout.decode("utf-8-sig"))
        for name in names if isinstance(names, list) else [names]:
            yield name, "Start menu"
    except (OSError, subprocess.SubprocessError, ValueError):
        pass

    root = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, root, 0, winreg.KEY_READ | view) as parent:
                    for index in range(winreg.QueryInfoKey(parent)[0]):
                        try:
                            with winreg.OpenKey(parent, winreg.EnumKey(parent, index)) as app:
                                try:
                                    if winreg.QueryValueEx(app, "SystemComponent")[0]:
                                        continue
                                except FileNotFoundError:
                                    pass
                                yield winreg.QueryValueEx(app, "DisplayName")[0], "Installed apps"
                        except OSError:
                            continue
            except OSError:
                continue


def _mac_apps():
    # Never descend inside a bundle, where helper apps and updaters live.
    for root in (HOME / "Applications", Path("/Applications"), Path("/System/Applications")):
        for folder, subdirs, _ in os.walk(root):
            for name in subdirs.copy():
                if name.lower().endswith(".app"):
                    subdirs.remove(name)
                    yield name[:-4], "Applications"


def _linux_apps():
    home = Path(os.getenv("XDG_DATA_HOME") or HOME / ".local/share")
    roots = [home, home / "flatpak/exports/share", Path("/var/lib/flatpak/exports/share"),
             Path("/var/lib/snapd/desktop")]
    roots.extend(Path(s) for s in (os.getenv("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":") if s)
    seen = set()
    for root in dict.fromkeys(roots):
        if not root.is_absolute():
            continue
        directory = root / "applications"
        for folder, _, names in os.walk(directory):
            for filename in names:
                if not filename.endswith(".desktop"):
                    continue
                path = Path(folder) / filename
                key = "-".join(path.relative_to(directory).parts)
                if key in seen or not path.is_file():
                    continue
                # User overrides can mask a system launcher with Hidden=true.
                seen.add(key)
                try:
                    with path.open(encoding="utf-8-sig", errors="replace") as file:
                        lines = file.read(128 * 1024).splitlines()
                except OSError:
                    continue
                fields = {}
                enabled = False
                for line in lines:
                    line = line.strip()
                    if line.startswith("["):
                        enabled = line == "[Desktop Entry]"
                    elif enabled and "=" in line:
                        field, value = line.split("=", 1)
                        fields[field.strip()] = value.strip()
                if fields.get("Type") == "Application" and not any(
                    fields.get(k, "").casefold() == "true" for k in ("Hidden", "NoDisplay")
                ):
                    yield fields.get("Name"), "Desktop apps"


class AppInventory:
    """Cache only display labels. Never send executable paths, commands or package IDs."""
    def __init__(self):
        self.lock = threading.Lock()
        self.updated = 0.0
        self.data = None

    def snapshot(self, refresh=False):
        requested = time.monotonic()
        with self.lock:
            if self.data is not None and requested - self.updated < (0 if refresh else 300):
                return self.data
            if IS_WINDOWS:
                platform, scan = "Windows", _windows_apps
            elif sys.platform == "darwin":
                platform, scan = "macOS", _mac_apps
            else:
                platform, scan = "Linux", _linux_apps
            apps = {}
            for raw, source in scan():
                if not isinstance(raw, str):
                    continue
                name = " ".join(re.sub(r"[\x00-\x1f\x7f\ud800-\udfff\u202a-\u202e\u2066-\u2069]", " ", raw).split())
                if not name or name.startswith(("/", "~", "\\", "@{")) or re.match(r"^[a-zA-Z]:[\\/]", name):
                    continue
                key = name.casefold()
                if key not in apps:
                    uid = hashlib.sha256((platform + ":" + key).encode()).hexdigest()[:16]
                    apps[key] = {"id": uid, "name": name[:160], "source": source}
            self.data = {"platform": platform, "apps": [apps[k] for k in sorted(apps)]}
            if IS_WINDOWS and not any(a["source"] == "Start menu" for a in apps.values()):
                self.data["partial"] = True
            self.updated = time.monotonic()
            return self.data


# ---------- HTTP + SSE Server ----------

def create_server(engine: RudraEngine, token: str, bind_host: str = "127.0.0.1", bind_port: int = 0, *, local_ui: bool = True) -> tuple[ThreadingHTTPServer, int]:
    from urllib.parse import urlsplit

    public_url = os.environ.get("RUDRA_PUBLIC_URL", "").rstrip("/")
    local_ui = local_ui and bind_host in ("127.0.0.1", "::1", "localhost")
    worker_flag = DATA_DIR / "desktop-worker.enabled"
    worker_enabled = os.environ.get("RUDRA_CLOUD_WORKER") == "1" or (local_ui and IS_WINDOWS and worker_flag.exists())
    inventory = AppInventory()
    workspace = engine.workspace = WorkspaceHub(DATA_DIR, worker_enabled)
    engine.window_controller["stop_workspace"] = workspace.close

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _local_request(self) -> bool:
            host = self.headers.get("Host", "")
            return local_ui and host in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}")

        def _node(self):
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                return engine.db.verify_node_token(auth[7:].strip())
            return None

        def _is_authed(self, parsed: Any) -> bool:
            if parsed.path in ("/rudra/api/node/poll", "/rudra/api/node/result"):
                node = self._node()
                return bool(node and "freefall-desktop" in json.loads(node["capabilities"]))
            hdr = self.headers.get("X-Rudra-Token", "")
            auth = self.headers.get("Authorization", "")
            if (hdr and secrets.compare_digest(hdr.encode(), token.encode())) or (
                auth.startswith("Bearer ") and secrets.compare_digest(auth[7:].strip().encode(), token.encode())
            ):
                return True
            cookies = SimpleCookie()
            cookies.load(self.headers.get("Cookie", ""))
            cookie = cookies.get("rudra_owner")
            if not cookie or not secrets.compare_digest(cookie.value.encode(), token.encode()):
                return False
            if self.command in ("POST", "DELETE"):
                expected = ("http://" + self.headers.get("Host", "")) if self._local_request() else public_url
                origin = self.headers.get("Origin", "")
                return bool(expected and origin == expected)
            return True

        def _session_cookie(self) -> str:
            secure = "" if self._local_request() else "; Secure"
            return f"rudra_owner={token}; Path=/; HttpOnly; SameSite=Strict{secure}"

        def _send_json(self, code: int, obj: Any, cookie: str | None = None) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self, limit: int = 2 * 1024 * 1024) -> dict[str, Any]:
            n = int(self.headers.get("Content-Length", "0") or 0)
            if n <= 0:
                return {}
            if n > limit:
                self.close_connection = True
                raise ValueError("Payload too large")
            d = json.loads(self.rfile.read(n).decode("utf-8"))
            return d if isinstance(d, dict) else {}

        def _serve_static(self, rel: str) -> None:
            if rel in ("", "/"):
                target = UI_DIR / "index.html"
                raw = target.read_text(encoding="utf-8")
                data = raw.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                if self._local_request():
                    self.send_header("Set-Cookie", self._session_cookie())
                self.end_headers()
                self.wfile.write(data)
                return
            if rel.startswith("/assets/"):
                cand = (ASSETS_DIR / rel[len("/assets/"):]).resolve()
                base = ASSETS_DIR.resolve()
            else:
                cand = (UI_DIR / rel.lstrip("/")).resolve()
                base = UI_DIR.resolve()
            if not cand.is_relative_to(base) or not cand.is_file():
                self._send_json(404, {"error": "Not found"})
                return
            ctype, _ = mimetypes.guess_type(str(cand))
            data = cand.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store" if cand.suffix in (".html", ".js", ".css") else "public, max-age=86400")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path == "/healthz":
                self._send_json(200, {"ok": True, "brand": "RUDRA-AI", "ts": utc_now_iso()})
                return
            if not path.startswith("/rudra/api/"):
                self._serve_static(path)
                return
            if not self._is_authed(parsed):
                self.close_connection = True
                self._send_json(401, {"error": "Unauthorized"})
                return
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                if path == "/rudra/api/events":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    self.end_headers()
                    q = engine.hub.subscribe()
                    try:
                        self.wfile.write(f"event: ping\ndata: {json.dumps({'ts': utc_now_iso()})}\n\n".encode("utf-8"))
                        self.wfile.flush()
                        while True:
                            try:
                                ev, payload = q.get(timeout=12)
                                msg = f"event: {ev}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                            except queue.Empty:
                                msg = f"event: ping\ndata: {json.dumps({'ts': utc_now_iso()})}\n\n"
                            self.wfile.write(msg.encode("utf-8"))
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    finally:
                        engine.hub.unsubscribe(q)
                    return

                if path == "/rudra/api/bootstrap":
                    self._send_json(200, engine.bootstrap())
                elif path == "/rudra/api/brain/status":
                    self._send_json(200, engine.get_brain_status())
                elif path == "/rudra/api/rudra-eye/status":
                    self._send_json(200, engine.get_rudra_eye_status())
                elif path == "/rudra/api/rudra-eye/presets":
                    self._send_json(200, {"presets": engine.db.list_geo_presets()})
                elif path == "/rudra/api/rudra-eye/tools":
                    self._send_json(200, engine.call_rudra_eye_mcp("tools/list"))
                elif path == "/rudra/api/windows":
                    self._send_json(200, {"windows": enumerate_visible_windows()})
                elif path == "/rudra/api/consent":
                    self._send_json(200, {"accepted": read_consent()})
                elif path == "/rudra/api/keys":
                    self._send_json(200, {"keys": engine.vault.status_list()})
                elif path == "/rudra/api/freellmapi/status":
                    self._send_json(200, engine.get_freellmapi_status(probe=True))
                elif path == "/rudra/api/custom-providers":
                    self._send_json(200, engine.get_custom_providers())
                elif path == "/rudra/api/local-servers":
                    self._send_json(200, {"servers": probe_local_servers()})
                elif path == "/rudra/api/history":
                    self._send_json(200, {"history": engine.db.list_history(50)})
                elif path == "/rudra/api/schedules":
                    self._send_json(200, {"schedules": engine.db.list_schedules()})
                elif path == "/rudra/api/team/apps":
                    self._send_json(200, inventory.snapshot(qs.get("refresh", [""])[0] in ("1", "true")))
                elif path == "/rudra/api/team":
                    self._send_json(200, {**workspace.team_state(), "local": self._local_request() and IS_WINDOWS, "speech": bool(os.getenv("RUDRA_SPEECH_URL") or os.getenv("RUDRA_PIPER_MODEL"))})
                elif path == "/rudra/api/workspaces":
                    self._send_json(200, workspace.snapshot())
                elif path in ("/rudra/api/workspaces/files", "/rudra/api/workspaces/document"):
                    try:
                        wid = qs.get("id", [""])[0]
                        result = ({"files": workspace.files(wid)} if path.endswith("/files")
                                  else workspace.document(wid, qs.get("name", [""])[0]))
                        self._send_json(200, result)
                    except (ValueError, OSError) as exc:
                        self._send_json(400, {"error": str(exc)})
                elif path == "/rudra/api/workspaces/export":
                    try:
                        archive = workspace.export(qs.get("id", [""])[0])
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Disposition", 'attachment; filename="rudra-workspace.zip"')
                    self.send_header("Content-Length", str(len(archive)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(archive)
                elif path == "/rudra/api/nodes":
                    self._send_json(200, {"nodes": engine.db.list_nodes(), "jobs": engine.db.list_node_jobs(30)})
                elif path == "/rudra/api/config":
                    self._send_json(200, {"path": str(FREEFALL_CONFIG_PATH), "exists": FREEFALL_CONFIG_PATH.is_file(), "config_file": read_config_dict(), "config_effective": load_effective_config(engine.vault.get_effective_env_overrides())})
                elif path == "/rudra/api/config/raw":
                    txt = FREEFALL_CONFIG_PATH.read_text(encoding="utf-8") if FREEFALL_CONFIG_PATH.is_file() else "# RUDRA-AI configuration\n"
                    self._send_json(200, {"path": str(FREEFALL_CONFIG_PATH), "text": txt})
                elif path == "/rudra/api/models":
                    vendor = qs.get("provider", ["openrouter"])[0]
                    if vendor == "freellmapi":
                        fl_st = engine.get_freellmapi_status(probe=False)
                        try:
                            fl_models = list_freellmapi_models(fl_st["base_url"], engine._freellmapi_key())
                        except Exception as exc:
                            self._send_json(502, {"error": engine.vault.scrub(str(exc)), "provider": "freellmapi", "base_url": fl_st["base_url"]})
                            return
                        self._send_json(200, {"provider": "freellmapi", "base_url": fl_st["base_url"], "count": len(fl_models), "models": fl_models})
                        return
                    if vendor not in ("openrouter", "vercel"):
                        self._send_json(400, {"error": "vendor must be openrouter, vercel, or freellmapi"})
                        return
                    args = ["models", "--provider", vendor, "--json"]
                    if qs.get("vision", ["0"])[0] in ("1", "true"):
                        args.append("--vision")
                    if qs.get("tools", ["0"])[0] in ("1", "true"):
                        args.append("--tools")
                    if qs.get("refresh", ["0"])[0] in ("1", "true"):
                        args.append("--refresh")
                    rc, out, err = run_bundled_cli(args, engine.vault.get_effective_env_overrides(), timeout=25)
                    if rc != 0:
                        self._send_json(500, {"error": engine.vault.scrub(err or out)})
                        return
                    self._send_json(200, json.loads(out))
                elif path == "/rudra/api/doctor":
                    rc, out, err = run_bundled_cli(["doctor"], engine.vault.get_effective_env_overrides(), timeout=25)
                    d = parse_doctor_output(engine.vault.scrub(out + ("\n" + err if err else "")))
                    d["exit_code"] = rc
                    self._send_json(200, d)
                elif path == "/rudra/api/notes":
                    rc, out, err = run_bundled_cli(["notes", "--json", "list"], timeout=10)
                    self._send_json(200 if rc == 0 else 500, json.loads(out) if out.strip().startswith("{") else {"ok": False, "error": err or out, "apps": {}})
                elif path == "/rudra/api/speech-models":
                    rc, out, err = run_bundled_cli(["speech-model", "status"], timeout=15)
                    lines = [l.strip() for l in out.splitlines() if l.strip()]
                    runtime = lines[0] if lines and " " not in lines[0] else "unknown"
                    models = [{"id": l.split()[0], "status": " ".join(l.split()[1:])} for l in lines if len(l.split()) >= 2 and ":" in l.split()[0]]
                    self._send_json(200, {"runtime": runtime, "models": models, "raw": out})
                elif path == "/rudra/api/mcp/status":
                    self._send_json(200, engine.get_mcp_status())
                elif path == "/rudra/api/node/poll":
                    node = self._node()
                    if not node:
                        self._send_json(401, {"error": "Invalid node token"})
                        return
                    self._send_json(200, {"jobs": engine.db.claim_node_jobs(node["id"]), "node_id": node["id"]})
                else:
                    self._send_json(404, {"error": "Unknown endpoint"})
            except Exception as exc:
                self._send_json(500, {"error": engine.vault.scrub(str(exc))})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path == "/rudra/api/session":
                if self.headers.get("Origin", "") != public_url or urlsplit(public_url).scheme != "https":
                    self.close_connection = True
                    self._send_json(403, {"error": "Open the configured HTTPS hub URL."})
                    return
                try:
                    body = self._read_json()
                    password = str(body.get("password", ""))
                    if not secrets.compare_digest(password.encode(), token.encode()):
                        self._send_json(401, {"error": "Invalid access key"})
                        return
                    self._send_json(200, {"ok": True}, self._session_cookie())
                except ValueError:
                    self.close_connection = True
                    self._send_json(400, {"error": "Invalid login request"})
                return
            # Pairing redeem endpoint is intentionally authenticated by one-time pairing code
            if path == "/rudra/api/nodes/redeem":
                try:
                    b = self._read_json()
                    res = engine.db.redeem_pair_code(
                        str(b.get("code", "")), str(b.get("name", "Remote Device")),
                        str(b.get("platform", "unknown")), str(b.get("kind", "mobile")),
                        list(b.get("capabilities", ["mobile-ui"])),
                    )
                    if not res:
                        self._send_json(401, {"error": "Invalid or expired pairing code"})
                        return
                    engine.hub.publish("nodes_updated", {"nodes": engine.db.list_nodes()})
                    self._send_json(200, {"ok": True, **res})
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if not self._is_authed(parsed):
                self.close_connection = True
                self._send_json(401, {"error": "Unauthorized"})
                return
            try:
                body = self._read_json(12 * 1024 * 1024) if path == "/rudra/api/workspaces" else self._read_json()
                if path == "/rudra/api/team/speech":
                    try:
                        local_voice = bool(os.getenv("RUDRA_PIPER_MODEL"))
                        if local_voice:
                            audio = piper_audio(str(body.get("text", "")))
                        else:
                            url = os.environ.get("RUDRA_SPEECH_URL", "")
                            address = urlsplit(url)
                            if address.scheme != "http" or address.hostname not in ("localhost", "127.0.0.1", "::1"):
                                raise ValueError("Configure a local speech endpoint.")
                            payload = json.dumps({"input": str(body.get("text", ""))[:2000],
                                                  "model": os.getenv("RUDRA_SPEECH_MODEL", "kokoro"),
                                                  "voice": os.getenv("RUDRA_SPEECH_VOICE", "af_heart"),
                                                  "response_format": "mp3"}).encode()
                            request = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
                            with urllib.request.urlopen(request, timeout=40) as response:
                                audio = response.read(12 * 1024 * 1024 + 1)
                                if not audio or len(audio) > 12 * 1024 * 1024:
                                    raise ValueError("Invalid speech response.")
                        self.send_response(200)
                        self.send_header("Content-Type", "audio/wav" if local_voice else "audio/mpeg")
                        self.send_header("Content-Length", str(len(audio)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(audio)
                    except (ValueError, OSError, subprocess.SubprocessError):
                        self._send_json(502, {"error": "Local speech service unavailable."})
                elif path in ("/rudra/api/team/config", "/rudra/api/team/login", "/rudra/api/team/enable"):
                    try:
                        if path.endswith("/enable"):
                            if not self._local_request() or not IS_WINDOWS:
                                raise ValueError("Use the desktop app to change local execution.")
                            if body.get("enabled") is True:
                                worker_flag.touch()
                                workspace.workers = workspace.installed.copy()
                            else:
                                worker_flag.unlink(missing_ok=True)
                                workspace.workers = {}
                        elif path.endswith("/login"):
                            if not self._local_request() or not IS_WINDOWS:
                                raise ValueError("Sign in from a terminal on the worker host.")
                            name = str(body.get("client", ""))
                            if name not in CLIENTS or not shutil.which(name):
                                raise ValueError("Install the official CLI on this computer first.")
                            subprocess.Popen(["powershell.exe", "-NoProfile", "-NoExit", "-Command",
                                              " ".join([name, *CLIENTS[name]])],
                                             cwd=HOME, creationflags=subprocess.CREATE_NEW_CONSOLE)
                        else:
                            workspace.configure(body)
                        self._send_json(200, {"ok": True})
                    except (ValueError, OSError) as exc:
                        self._send_json(400, {"error": str(exc)})
                elif path in ("/rudra/api/workspaces/document", "/rudra/api/workspaces/cancel"):
                    try:
                        if path.endswith("/cancel"):
                            workspace.cancel(str(body.get("id", "")))
                            self._send_json(200, {"ok": True})
                        else:
                            self._send_json(200, workspace.document(body.get("id"), str(body.get("name", "")), body))
                    except (ValueError, OSError) as exc:
                        self._send_json(400, {"error": str(exc)})
                elif path in ("/rudra/api/workspaces", "/rudra/api/workspaces/run", "/rudra/api/workspaces/retry"):
                    try:
                        if path.endswith("workspaces"):
                            item = workspace.create(body)
                        elif path.endswith("/retry"):
                            item = workspace.retry(str(body.get("id", "")))
                        else:
                            interval = int(str(body.get("interval", 0)))
                            if interval not in (0, 3600, 86400, 604800):
                                raise ValueError("Invalid repeat interval.")
                            if interval and body.get("role", "Assistant") != "Assistant":
                                raise ValueError("Schedule a team or the default worker.")
                            body["engines"] = workspace.resolve_engines(body)
                            item = workspace.run(body)
                            if interval:
                                team = body.get("team", "solo")
                                schedule = engine.db.add_schedule(
                                    f"{team.title()} · {body['prompt'][:50]}", body["prompt"],
                                    ":".join(["workspace", team, *body.get("engines", ["codex"])]), interval, body["workspace"])
                                engine.db.mark_schedule_run(schedule["id"], "queued")
                        self._send_json(202, {"id": item})
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                elif path == "/rudra/api/omni":
                    res = engine.smart_command(
                        str(body.get("text", "")), str(body.get("mode", "dry-run")),
                        body.get("private_app"), body.get("seconds"), bool(body.get("fake", False)),
                        str(body.get("origin", "omni")),
                    )
                    self._send_json(200 if res.get("ok") else 400, res)
                elif path == "/rudra/api/brain/start":
                    r = engine.start_brain(int(body.get("port", 8765)), body.get("provider") or None, body.get("decider") or None)
                    self._send_json(200 if r.get("ok") else 409, r)
                elif path == "/rudra/api/brain/stop":
                    self._send_json(200, engine.stop_brain())
                elif path == "/rudra/api/brain/restart":
                    r = engine.restart_brain(body.get("port"), body.get("provider"), body.get("decider"))
                    self._send_json(200 if r.get("ok") else 500, r)
                elif path == "/rudra/api/brain/reclaim":
                    self._send_json(200, engine.reclaim_port(int(body.get("port", 8765))))
                elif path == "/rudra/api/rudra-eye/start":
                    r = engine.start_rudra_eye()
                    self._send_json(200 if r.get("ok") else 500, r)
                elif path == "/rudra/api/rudra-eye/stop":
                    self._send_json(200, engine.stop_rudra_eye())
                elif path == "/rudra/api/rudra-eye/command":
                    r = engine.dispatch_geo_view(body.get("view", {}), str(body.get("label", "Geo Command")), bool(body.get("open_tab", False)))
                    self._send_json(200, r)
                elif path == "/rudra/api/rudra-eye/mcp":
                    r = engine.call_rudra_eye_mcp(str(body.get("method", "tools/list")), body.get("params"))
                    self._send_json(200, r)
                elif path == "/rudra/api/rudra-eye/presets":
                    r = engine.db.save_geo_preset(str(body.get("name", "Saved View")), str(body.get("description", "")), body.get("view", {}))
                    self._send_json(200, {"ok": True, "preset": r, "presets": engine.db.list_geo_presets()})
                elif path == "/rudra/api/task/run":
                    r = engine.run_task(str(body.get("text", "")), str(body.get("mode", "dry-run")), body.get("private_app"), body.get("seconds"), bool(body.get("fake", False)), bool(body.get("accept_consent", False)))
                    self._send_json(200 if r.get("ok") else 400, r)
                elif path == "/rudra/api/task/stop":
                    self._send_json(200, engine.stop_task())
                elif path == "/rudra/api/task/consent":
                    self._send_json(200, engine.respond_consent(bool(body.get("allow", False))))
                elif path == "/rudra/api/consent/revoke":
                    t = body.get("service")
                    write_consent([] if t == "*" else [x for x in read_consent() if x != t])
                    self._send_json(200, {"ok": True, "accepted": read_consent()})
                elif path == "/rudra/api/keys":
                    r = engine.vault.set_key(str(body.get("env", "")), str(body.get("value", "")), bool(body.get("persist", True)))
                    self._send_json(200, {**r, "keys": engine.vault.status_list()})
                elif path == "/rudra/api/freellmapi/connect":
                    r = engine.connect_freellmapi(
                        str(body.get("api_key", "")), str(body.get("base_url", "")),
                        bool(body.get("auto_local", False)), bool(body.get("persist", True)),
                        bool(body.get("set_provider", False)), str(body.get("provider", "")),
                    )
                    self._send_json(200 if r.get("ok") else 400, r)
                elif path == "/rudra/api/custom-providers/test":
                    r = engine.test_custom_provider(body if isinstance(body, dict) else {})
                    self._send_json(200 if r.get("ok") else 400, r)
                elif path == "/rudra/api/custom-providers":
                    r = engine.save_custom_provider(body if isinstance(body, dict) else {}, bool(body.get("activate", False)))
                    self._send_json(200 if r.get("ok") else 400, r)
                elif path == "/rudra/api/custom-providers/activate":
                    r = engine.activate_custom_provider(str(body.get("id", "")))
                    self._send_json(200 if r.get("ok") else 400, r)
                elif path == "/rudra/api/custom-providers/deactivate":
                    r = engine.deactivate_custom_provider()
                    self._send_json(200 if r.get("ok") else 400, r)
                elif path == "/rudra/api/config":
                    existing = read_config_dict()
                    updates = body.get("updates", {})
                    if isinstance(updates, dict) and "provider" in updates:
                        new_provider = str(updates.get("provider") or "").strip()
                        active_custom = get_active_custom_profile(existing)
                        if active_custom and new_provider != custom_profile_spec(active_custom):
                            restore_custom_vendor_defaults(existing, str(active_custom.get("kind")), read_freellmapi_settings()["base_url"], bool(engine._freellmapi_key()))
                            cstore = read_custom_store()
                            if cstore.get("active_id") or cstore.get("previous_provider"):
                                cstore["active_id"] = None
                                cstore["previous_provider"] = ""
                                write_custom_store(cstore)
                    for k, v in updates.items():
                        if k in CONFIG_EDITABLE_FIELDS:
                            if v is None or v == "":
                                existing.pop(k, None)
                            else:
                                tp = CONFIG_EDITABLE_FIELDS[k]
                                existing[k] = tp(v) if tp is not bool else bool(v)
                    if str(existing.get("provider", "")).startswith("openai-compatible:") and engine._freellmapi_key():
                        fl_base = read_freellmapi_settings()["base_url"]
                        base_urls = existing.get("base_urls") if isinstance(existing.get("base_urls"), dict) else {}
                        if not base_urls.get("openai-compatible"):
                            base_urls["openai-compatible"] = fl_base
                            existing["base_urls"] = base_urls
                        key_envs = existing.get("key_envs") if isinstance(existing.get("key_envs"), dict) else {}
                        if not key_envs.get("openai-compatible"):
                            key_envs["openai-compatible"] = ["FREELLMAPI_API_KEY"]
                            existing["key_envs"] = key_envs
                    res = write_config_text(dict_to_toml(existing))
                    if res.get("ok"):
                        res["config_file"] = existing
                        res["config_effective"] = load_effective_config(engine.vault.get_effective_env_overrides())
                    self._send_json(200 if res.get("ok") else 400, res)
                elif path == "/rudra/api/config/raw":
                    r = write_config_text(str(body.get("text", "")))
                    self._send_json(200 if r.get("ok") else 400, r)
                elif path == "/rudra/api/doctor/ping":
                    spec = str(body.get("spec", "")).strip()
                    args = ["doctor", "--ping"] + (["--ping-spec", spec] if spec else [])
                    rc, out, err = run_bundled_cli(args, engine.vault.get_effective_env_overrides(), timeout=45)
                    self._send_json(200, {"ok": rc == 0, "output": engine.vault.scrub(out + ("\n" + err if err else ""))})
                elif path == "/rudra/api/notes":
                    rc, out, err = run_bundled_cli(["notes", "--json", "add", str(body.get("app", "")).strip(), str(body.get("note", "")).strip()], timeout=10)
                    self._send_json(200 if rc == 0 else 400, json.loads(out) if out.strip().startswith("{") else {"ok": rc == 0, "error": err or out})
                elif path == "/rudra/api/notes/clear":
                    rc, out, err = run_bundled_cli(["notes", "--json", "clear"], timeout=10)
                    self._send_json(200 if rc == 0 else 400, json.loads(out) if out.strip().startswith("{") else {"ok": rc == 0, "error": err or out})
                elif path == "/rudra/api/schedules":
                    s = engine.db.add_schedule(str(body.get("name", "24/7 Task")), str(body.get("prompt", "")), str(body.get("route", "geo")), int(body.get("interval_s", 1800)), str(body.get("target_node", "auto")))
                    self._send_json(200, {"ok": True, "schedule": s, "schedules": engine.db.list_schedules()})
                elif path == "/rudra/api/schedules/toggle":
                    engine.db.toggle_schedule(str(body.get("id", "")), bool(body.get("enabled", True)))
                    self._send_json(200, {"ok": True, "schedules": engine.db.list_schedules()})
                elif path == "/rudra/api/nodes/pair":
                    p = engine.db.create_pair_code(str(body.get("label", "Mobile / PC Node")))
                    lan = get_lan_ip()
                    base = os.environ.get("RUDRA_PUBLIC_URL", f"http://{lan}:{engine.hub_port}")
                    pair_url = f"{base.rstrip('/')}/"
                    qr_svg = make_qr_svg(pair_url)
                    self._send_json(200, {"ok": True, **p, "pair_url": pair_url, "qr_svg": qr_svg})
                elif path == "/rudra/api/node/result":
                    node = self._node()
                    status = str(body.get("status", ""))
                    if not node or status not in ("done", "error"):
                        self._send_json(400, {"error": "Invalid result"})
                        return
                    ok = engine.db.complete_node_job(str(body.get("job_id", "")), node["id"], status, str(body.get("result", "")))
                    if ok:
                        engine.hub.publish("nodes_updated", {})
                    self._send_json(200 if ok else 409, {"ok": ok})
                elif path == "/rudra/api/mcp/start":
                    r = engine.start_mcp(int(body.get("port", 8766)))
                    self._send_json(200 if r.get("ok") else 409, r)
                elif path == "/rudra/api/mcp/stop":
                    self._send_json(200, engine.stop_mcp())
                elif path == "/rudra/api/history/clear":
                    engine.db.clear_history()
                    self._send_json(200, {"ok": True})
                elif path == "/rudra/api/capture/preview":
                    self._send_json(200, engine.capture_screen_preview())
                elif path == "/rudra/api/window/hud":
                    fn = engine.window_controller.get("set_hud")
                    if fn:
                        fn(bool(body.get("enabled", False)))
                        self._send_json(200, {"ok": True, "hud": bool(body.get("enabled", False))})
                    else:
                        self._send_json(200, {"ok": False})
                elif path == "/rudra/api/open-folder":
                    w = str(body.get("which", "rudra"))
                    folder = FREEFALL_CONFIG_DIR if w == "config" else (RUDRA_DIR if w == "rudra" else DATA_DIR)
                    folder.mkdir(parents=True, exist_ok=True)
                    if IS_WINDOWS:
                        os.startfile(str(folder))  # type: ignore[attr-defined]
                    self._send_json(200, {"ok": True})
                else:
                    self._send_json(404, {"error": "Unknown endpoint"})
            except Exception as exc:
                self._send_json(500, {"error": engine.vault.scrub(str(exc))})

        def do_DELETE(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if not self._is_authed(parsed):
                self.close_connection = True
                self._send_json(401, {"error": "Unauthorized"})
                return
            qs = urllib.parse.parse_qs(parsed.query)
            path = parsed.path
            try:
                if path == "/rudra/api/keys":
                    r = engine.vault.delete_key(qs.get("env", [""])[0])
                    self._send_json(200, {**r, "keys": engine.vault.status_list()})
                elif path == "/rudra/api/custom-providers":
                    r = engine.delete_custom_provider(qs.get("id", [""])[0])
                    self._send_json(200 if r.get("ok") else 400, r)
                elif path == "/rudra/api/notes":
                    rc, out, err = run_bundled_cli(["notes", "--json", "remove", qs.get("app", [""])[0]], timeout=10)
                    self._send_json(200 if rc == 0 else 400, json.loads(out) if out.strip().startswith("{") else {"ok": rc == 0, "error": err or out})
                elif path == "/rudra/api/schedules":
                    engine.db.delete_schedule(qs.get("id", [""])[0])
                    self._send_json(200, {"ok": True, "schedules": engine.db.list_schedules()})
                elif path == "/rudra/api/nodes":
                    engine.db.remove_node(qs.get("id", [""])[0])
                    self._send_json(200, {"ok": True, "nodes": engine.db.list_nodes()})
                elif path == "/rudra/api/rudra-eye/presets":
                    engine.db.delete_geo_preset(qs.get("id", [""])[0])
                    self._send_json(200, {"ok": True, "presets": engine.db.list_geo_presets()})
                else:
                    self._send_json(404, {"error": "Unknown endpoint"})
            except Exception as exc:
                self._send_json(500, {"error": engine.vault.scrub(str(exc))})

    server = ThreadingHTTPServer((bind_host, bind_port), Handler)
    server.daemon_threads = True
    actual_port = server.server_address[1]
    engine.hub_port = actual_port
    return server, actual_port
