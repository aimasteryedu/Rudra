"""RUDRA-AI Remote Worker Node Agent.

Runs on your Windows / Linux PC so a 24/7 RUDRA-AI VPS Hub (and your Mobile App)
can securely dispatch RUDRA-AI desktop tasks whenever this PC is online.

Usage:
  python rudra_agent_node.py --hub https://your-vps.example --pair RD-XXXXXX --name "My-PC"
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
import urllib.request
from urllib.parse import urlsplit
from pathlib import Path

CONFIG_FILE = Path.home() / ".rudra-ai" / "node.json"
FREEFALL_CLIENT = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Freefall" / "bin" / "freefall-windows.exe"


def post_json(url: str, body: dict, token: str | None = None) -> dict:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_json(url: str, token: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_desktop_job(job: dict) -> tuple[str, str]:
    prompt = str(job.get("prompt", "")).strip()
    mode = str(job.get("mode", "dry-run"))
    priv = job.get("private_app")
    if sys.platform == "win32" and FREEFALL_CLIENT.is_file():
        args = [str(FREEFALL_CLIENT), "--mode", mode, "--text", prompt, "--seconds", "60"]
        if priv:
            args.extend(["--private", str(priv)])
        p = subprocess.run(args, capture_output=True, text=True, timeout=90)
        return ("done" if p.returncode == 0 else "error"), (p.stdout + "\n" + p.stderr).strip()
    return "error", f"No local RUDRA-AI desktop client found on {platform.system()}."


def main() -> None:
    ap = argparse.ArgumentParser(description="RUDRA-AI Remote PC Node")
    ap.add_argument("--hub", help="RUDRA-AI Hub URL (e.g. https://rudra.example.com)")
    ap.add_argument("--pair", help="One-time pairing code (RD-XXXXXX)")
    ap.add_argument("--name", default=platform.node(), help="Display name for this node")
    args = ap.parse_args()
    if sys.platform != "win32" or not FREEFALL_CLIENT.is_file():
        ap.error("This desktop worker requires the Windows Freefall client.")
    if bool(args.hub) != bool(args.pair):
        ap.error("--hub and --pair are required together.")

    cfg = {}
    if CONFIG_FILE.is_file():
        cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))

    if args.hub and args.pair:
        hub = args.hub.rstrip("/")
        addr = urlsplit(hub)
        if addr.scheme != "https" or not addr.hostname or addr.username or addr.password or addr.path or addr.query or addr.fragment:
            ap.error("Use the HTTPS base URL of your RUDRA-AI VPS.")
        res = post_json(
            f"{hub}/rudra/api/nodes/redeem",
            {"code": args.pair, "name": args.name, "platform": sys.platform, "kind": "pc", "capabilities": ["freefall-desktop", "gui"]},
        )
        cfg = {"hub": hub, "node_id": res["node_id"], "token": res["token"], "name": res["name"]}
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        print(f"Paired as {cfg['name']} ({cfg['node_id']}) with {hub}")

    if not cfg.get("hub") or not cfg.get("token"):
        print("Not paired. Run with --hub <URL> --pair <CODE>")
        sys.exit(1)

    hub = cfg["hub"].rstrip("/")
    tok = cfg["token"]
    print(f"RUDRA-AI Worker Node active ({cfg['name']} -> {hub}). Ctrl+C to stop.")
    pending = None
    while True:
        try:
            if pending:
                post_json(f"{hub}/rudra/api/node/result", pending, tok)
                pending = None
            data = get_json(f"{hub}/rudra/api/node/poll", tok)
            for job in data.get("jobs") or []:
                print(f"Running job {job['id']}")
                try:
                    status, out = run_desktop_job(job)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    status, out = "error", str(exc)
                pending = {"job_id": job["id"], "status": status, "result": out}
                post_json(f"{hub}/rudra/api/node/result", pending, tok)
                pending = None
                print(f"Job {job['id']} -> {status}")
        except KeyboardInterrupt:
            break
        except Exception as exc:
            print(f"Poll warning: {exc}")
        time.sleep(5)


if __name__ == "__main__":
    main()
