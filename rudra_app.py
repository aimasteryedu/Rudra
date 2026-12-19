"""RUDRA-AI native desktop shell (Windows 11 WebView2 + dark DWM chrome + optional headless VPS mode)."""
from __future__ import annotations

import ctypes
import os
import secrets
import signal
import re
import webbrowser
from urllib.parse import urlsplit
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from rudra_server import ASSETS_DIR, RudraEngine, create_server, log_rudra

TITLE = "RUDRA-AI"
ICON_PATH = ASSETS_DIR / "rudra-ai.ico"


def _colorref(r: int, g: int, b: int) -> int:
    return r | (g << 8) | (b << 16)


def apply_windows_chrome(title: str) -> None:
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        hwnd = 0
        for _ in range(40):
            hwnd = user32.FindWindowW(None, title)
            if hwnd:
                break
            time.sleep(0.1)
        if not hwnd:
            return
        dark = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        caption = ctypes.c_uint32(_colorref(4, 7, 15))     # #04070F
        text = ctypes.c_uint32(_colorref(236, 247, 255))   # #ECF7FF
        border = ctypes.c_uint32(_colorref(24, 62, 92))    # #183E5C
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text), ctypes.sizeof(text))
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border), ctypes.sizeof(border))
        if ICON_PATH.is_file():
            h_big = user32.LoadImageW(None, str(ICON_PATH), 1, 256, 256, 0x10)
            h_small = user32.LoadImageW(None, str(ICON_PATH), 1, 32, 32, 0x10)
            if h_big:
                user32.SendMessageW(hwnd, 0x80, 1, h_big)
            if h_small:
                user32.SendMessageW(hwnd, 0x80, 0, h_small)
    except Exception as exc:
        log_rudra(f"chrome warn: {exc}")


def set_app_id() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("RUDRA.AI.CommandPlatform")
        except Exception:
            pass


def main() -> None:
    set_app_id()
    headless = "--headless" in sys.argv or "--server-only" in sys.argv or os.environ.get("RUDRA_HEADLESS") == "1"
    bind_host = os.environ.get("RUDRA_BIND_HOST", "0.0.0.0" if "--lan" in sys.argv else "127.0.0.1")
    hub = None
    if "--hub" in sys.argv:
        try:
            hub = sys.argv[sys.argv.index("--hub") + 1]
            address = urlsplit(hub)
            if address.scheme != "https" or not address.hostname or address.username or address.password:
                raise ValueError()
        except (IndexError, ValueError):
            raise SystemExit("Use --hub with the HTTPS URL of your RUDRA-AI VPS.")
    bind_port = int(os.environ.get("RUDRA_PORT", "8780")) if (headless or "--lan" in sys.argv) else 0
    engine = None
    server = None
    if hub:
        if headless:
            raise SystemExit("--hub is for the desktop app.")
        url = hub
    else:
        token = os.environ.get("RUDRA_ADMIN_TOKEN")
        if (headless or "--lan" in sys.argv) and (not token or not re.fullmatch(r"[A-Za-z0-9_-]{32,}", token)):
            raise SystemExit("Set RUDRA_ADMIN_TOKEN to a strong URL-safe access key of at least 32 characters.")
        token = token or secrets.token_urlsafe(32)
        engine = RudraEngine(hub_port=bind_port or 8780)
        server, port = create_server(engine, token, bind_host=bind_host, bind_port=bind_port, local_ui=not headless)
        engine.hub_port = port
        url = f"http://127.0.0.1:{port}/"
        log_rudra(f"RUDRA-AI Hub listening on {bind_host}:{port} (headless={headless})")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        if os.environ.get("RUDRA_NO_AUTO_RUDRA_EYE") != "1" and os.environ.get("RUDRA_NO_AUTO_GEV") != "1":
            threading.Thread(target=engine.start_rudra_eye, daemon=True).start()

    stopped = threading.Event()

    def close():
        if engine and server:
            engine.shutdown()
            server.shutdown()
            server.server_close()
        stopped.set()

    if headless:
        signal.signal(signal.SIGTERM, lambda *_: stopped.set())
        try:
            stopped.wait()
        except KeyboardInterrupt:
            pass
        finally:
            close()
        return

    try:
        import webview  # type: ignore

        st = {"hud": False, "normal": (1460, 900)}
        window = webview.create_window(
            title=TITLE, url=url, width=1460, height=900, min_size=(540, 140),
            background_color="#04070F", text_select=True,
        )

        def set_hud(enabled: bool) -> None:
            try:
                if enabled and not st["hud"]:
                    st["hud"] = True
                    window.on_top = True
                    window.resize(620, 184)
                elif not enabled and st["hud"]:
                    st["hud"] = False
                    window.on_top = False
                    window.resize(*st["normal"])
            except Exception as exc:
                log_rudra(f"hud warn: {exc}")

        if engine:
            engine.window_controller["set_hud"] = set_hud
        window.events.shown += lambda: threading.Thread(target=apply_windows_chrome, args=(TITLE,), daemon=True).start()
        window.events.closed += close
        options = {"gui": "edgechromium"} if sys.platform == "win32" else {}
        webview.start(debug=False, private_mode=False, storage_path=str(Path.home() / ".rudra-ai" / "webview"), **options)
    except Exception as exc:
        log_rudra(f"pywebview fallback: {exc}")
        edge = shutil.which("msedge") or r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
        if Path(edge).is_file():
            prof = Path.home() / ".rudra-ai" / "edge-profile"
            prof.mkdir(parents=True, exist_ok=True)
            subprocess.Popen([edge, f"--app={url}", "--window-size=1460,900", f"--user-data-dir={prof}"])
        else:
            webbrowser.open(url)
        if server:
            try:
                stopped.wait()
            except KeyboardInterrupt:
                close()


if __name__ == "__main__":
    main()
