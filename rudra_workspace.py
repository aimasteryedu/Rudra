"""Persistent Linux workspace jobs and their handoff history."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import stat
import signal
import zipfile
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import uuid
from contextlib import closing, contextmanager
from pathlib import Path, PurePosixPath


TEAMS = {
    "coding": [
        ("Planner", "Inspect requirements and code. Return a scoped plan without editing files."),
        ("Developer", "Implement the requested changes and run relevant checks."),
        ("Reviewer", "Review the changes, run checks, fix regressions, and report remaining risks."),
    ],
    "business": [
        ("Analyst", "Inspect workspace data and identify assumptions and missing inputs."),
        ("Operator", "Prepare the requested reports, workflows or drafts as workspace files."),
        ("Auditor", "Cross-check outputs against source data. Correct errors and list any gaps."),
    ],
}

ROLES = ["Assistant"] + [role for team in TEAMS.values() for role, _ in team]
CLIENTS = {"codex": ["login"], "claude": ["auth", "login"], "gemini": [], "agy": []}

MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
MAX_PROJECT_BYTES = 32 * 1024 * 1024
MAX_FILES = 3000


def relative_file(filename: str):
    parts = filename.split("/")
    if (not all(parts) or any(p in (".", "..") or p.lower() == ".git" for p in parts)
            or any(c in filename for c in "\\:\x00")):
        raise ValueError("Use relative workspace file paths outside .git.")
    return PurePosixPath(filename)


class WorkspaceHub:
    def __init__(self, data_dir: Path, worker_enabled: bool):
        self.root = data_dir / "workspaces"
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = data_dir / "workspaces.db"
        self.stop = threading.Event()
        self.process_lock = threading.Lock()
        self.processes = {}
        self.cancelled = set()
        self.worker = os.environ.get("RUDRA_CODEX_BIN") or shutil.which("codex")
        self.image = os.environ.get("RUDRA_AGENT_IMAGE", "")
        self.podman = shutil.which("podman") if self.image and os.name == "posix" and os.getuid() else None
        self.workers = {"codex": shutil.which(self.worker) if self.worker else None}
        for name in ("gemini", "agy"):
            self.workers[name] = shutil.which(os.environ.get(f"RUDRA_{name.upper()}_BIN") or name)
        if os.name == "nt" or os.environ.get("ANTHROPIC_API_KEY") or os.getenv("RUDRA_CLAUDE_LOGIN") == "1":
            self.workers["claude"] = shutil.which(os.environ.get("RUDRA_CLAUDE_BIN") or "claude")
        self.installed = {name: path for name, path in self.workers.items() if path}
        self.workers = self.installed.copy() if worker_enabled else {}
        self.quota_backup = os.getenv("RUDRA_QUOTA_BACKUP", "").strip()
        self.enabled = worker_enabled
        self.slots = int(os.environ.get("RUDRA_WORKSPACE_SLOTS", "2")) if worker_enabled else 1
        if not 1 <= self.slots <= 8:
            raise ValueError("RUDRA_WORKSPACE_SLOTS must be between 1 and 8.")
        # Only the owning Linux service can recover abandoned jobs on startup.
        if os.name == "posix":
            import fcntl
            self._lock_file = (data_dir / "workspace.lock").open("a")
            try:
                fcntl.flock(self._lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                self._lock_file.close()
                raise RuntimeError("Another hub is using this workspace directory.") from exc
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS workspaces (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, repo TEXT NOT NULL,
                    seed TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL REFERENCES workspaces,
                    prompt TEXT NOT NULL, status TEXT NOT NULL, result TEXT NOT NULL,
                    kind TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS run_queue ON runs(status, workspace);
                CREATE UNIQUE INDEX IF NOT EXISTS active_workspace ON runs(workspace)
                    WHERE status='running';
                CREATE TABLE IF NOT EXISTS preferences (id INTEGER PRIMARY KEY, engine TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS employees (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, engine TEXT DEFAULT '',
                    cpu INTEGER DEFAULT 2, ram INTEGER DEFAULT 4096, isolated INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS machines (
                    run TEXT PRIMARY KEY REFERENCES runs(id), role TEXT NOT NULL, name TEXT NOT NULL,
                    cpu INTEGER, ram INTEGER, isolated INTEGER);
                CREATE TABLE IF NOT EXISTS assignments (
                    run TEXT PRIMARY KEY REFERENCES runs(id), engine TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS retries (
                    original TEXT PRIMARY KEY REFERENCES runs(id),
                    replacement TEXT UNIQUE NOT NULL REFERENCES runs(id)
                );
                CREATE TABLE IF NOT EXISTS handoffs (
                    run TEXT PRIMARY KEY REFERENCES runs(id),
                    predecessor TEXT REFERENCES runs(id)
                );
            """)
            db.executemany("INSERT OR IGNORE INTO employees(id,name) VALUES (?,?)",
                           [(role, role) for role in ROLES])
            db.execute("UPDATE runs SET status='interrupted', result='Worker stopped. Review the workspace before continuing.' WHERE status='running'")
        self.threads = [threading.Thread(target=self.loop, name=f"workspace-{slot}", daemon=True)
                        for slot in range(self.slots)]
        for thread in self.threads:
            thread.start()

    def close(self):
        self.stop.set()
        with self.process_lock:
            for process in self.processes.values():
                if process.poll() is None:
                    self.terminate(process)
        for thread in self.threads:
            thread.join(timeout=1)
        if os.name == "posix" and all(not thread.is_alive() for thread in self.threads):
            self._lock_file.close()

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.db, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    def team_state(self):
        with self.connect() as db:
            profiles = [dict(row) for row in db.execute("SELECT * FROM employees ORDER BY rowid")]
            default = db.execute("SELECT engine FROM preferences WHERE id=1").fetchone()
        return {"agents": profiles, "default": default[0] if default else "",
                "engines": list(self.workers), "containers": bool(self.podman),
                "clients": [name for name in CLIENTS if shutil.which(name)]}

    def configure(self, body):
        engine = body.get("engine", "")
        if not isinstance(engine, str) or (engine and engine not in self.workers):
            raise ValueError("Select an available CLI.")
        with self.connect() as db:
            if body.get("id") == "default":
                db.execute("INSERT OR REPLACE INTO preferences VALUES (1,?)", (engine,))
                return
            role = str(body.get("id", ""))
            if role not in ROLES:
                raise ValueError("Unknown role.")
            name = str(body.get("name", "")).strip()
            cpu = int(str(body.get("cpu", 2)))
            ram = int(str(body.get("ram", 4096)))
            isolated = body.get("isolated") is True
            if not 1 <= len(name) <= 32 or not 1 <= cpu <= 16 or not 512 <= ram <= 32768:
                raise ValueError("Use a name, 1–16 CPUs and 512–32768 MB RAM.")
            if isolated and not self.podman:
                raise ValueError("Configure rootless Podman and RUDRA_AGENT_IMAGE first.")
            db.execute("UPDATE employees SET name=?,engine=?,cpu=?,ram=?,isolated=? WHERE id=?",
                       (name, engine, cpu, ram, isolated, role))

    def resolve_engines(self, body):
        explicit = body.get("engines")
        if explicit is not None and (not isinstance(explicit, list) or "" not in explicit):
            return explicit
        state = self.team_state()
        profiles = {a["id"]: a for a in state["agents"]}
        team = str(body.get("team", "solo"))
        roles = [role for role, _ in TEAMS.get(team, [])] or [str(body.get("role", "Assistant"))]
        if any(role not in profiles for role in roles):
            raise ValueError("Unknown team role.")
        default = state["default"] or next(iter(self.workers), "codex")
        resolved = [profiles[role]["engine"] or default for role in roles]
        if explicit is None:
            return resolved
        if len(explicit) != len(roles):
            raise ValueError("Choose a worker for each role.")
        return [choice or fallback for choice, fallback in zip(explicit, resolved)]

    def assign(self, db, rid, engine, role):
        db.execute("INSERT INTO assignments VALUES (?,?)", (rid, engine))
        db.execute("""INSERT INTO machines SELECT ?,id,name,cpu,ram,isolated
                      FROM employees WHERE id=?""", (rid, role))

    def machine_command(self, machine, directory, command, env, rid):
        if not self.podman:
            raise ValueError("Isolated execution unavailable. Restore the configured container runtime.")
        home = self.root.parent / "agent-homes" / machine["role"]
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        command[0] = Path(command[0]).name
        if command[0] == "codex" and "--output-last-message" in command:
            index = command.index("--output-last-message")
            del command[index:index+2]
        options = [self.podman, "run", "--rm", "-i", "--name", "rudra-" + rid,
                   "--userns=keep-id", "--cap-drop=all", "--security-opt=no-new-privileges",
                   "--pids-limit=256", "--cpus", str(machine["cpu"]), "--memory", f"{machine['ram']}m",
                   "-v", f"{directory.resolve()}:/project:rw", "-w", "/project",
                   "-v", f"{home.resolve()}:/home/agent:rw", "-e", "HOME=/home/agent"]
        for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"):
            if key in env:
                options.extend(["-e", key])
        return options + [self.image] + command

    def snapshot(self):
        with self.connect() as db:
            return {
                "slots": self.slots,
                "active": db.execute("SELECT COUNT(*) FROM runs WHERE status='running'").fetchone()[0],
                "engines": list(self.workers),
                "worker_ready": bool(self.workers),
                "workspaces": [dict(row) for row in db.execute("SELECT id, name, repo FROM workspaces ORDER BY rowid DESC")],
                "runs": [dict(row) for row in db.execute("SELECT r.*, m.role, m.name AS agent, m.isolated, t.replacement, coalesce(a.engine,'codex') AS engine FROM runs r LEFT JOIN machines m ON m.run=r.id LEFT JOIN assignments a ON a.run=r.id LEFT JOIN retries t ON t.original=r.id ORDER BY r.rowid DESC LIMIT 100")],
            }

    def create(self, body):
        name = str(body.get("name", "")).strip()
        repo = str(body.get("repo", "")).strip().rstrip("/")
        seed = body.get("files") or {}
        archive = body.get("archive") or ""
        if not 1 <= len(name) <= 80:
            raise ValueError("Enter a workspace name up to 80 characters.")
        if repo and not re.fullmatch(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
            raise ValueError("Use a GitHub HTTPS repository URL without credentials.")
        if sum(bool(source) for source in (repo, seed, archive)) > 1:
            raise ValueError("Choose one import source.")
        if not isinstance(archive, str) or len(archive) > ((MAX_ARCHIVE_BYTES + 2) // 3) * 4:
            raise ValueError("ZIP files are limited to 8 MB.")
        if archive:
            try:
                with zipfile.ZipFile(io.BytesIO(base64.b64decode(archive, validate=True))) as bundle:
                    self.archive_members(bundle)
            except (ValueError, zipfile.BadZipFile) as exc:
                raise ValueError("Upload a valid ZIP with relative regular files, up to 32 MB extracted.") from exc
        if not isinstance(seed, dict) or len(seed) > 50:
            raise ValueError("Paste up to 50 text files.")
        for filename, content in seed.items():
            relative_file(filename)
            if not isinstance(content, str):
                raise ValueError("Paste text contents for each file.")
        wid = uuid.uuid4().hex
        with self.connect() as db:
            db.execute("INSERT INTO workspaces VALUES (?,?,?,?)", (wid, name, repo, json.dumps({"files": seed, "archive": archive})))
            db.execute("INSERT INTO runs VALUES (?,?,?,'queued','','import')", (uuid.uuid4().hex, wid, "Import workspace"))
        return wid

    @staticmethod
    def archive_members(bundle):
        members = []
        total = 0
        names = set()
        for member in bundle.infolist():
            name = relative_file(member.filename.rstrip("/"))
            mode = stat.S_IFMT(member.external_attr >> 16)
            if mode not in (0, stat.S_IFREG, stat.S_IFDIR) or member.flag_bits & 1:
                raise ValueError("Unsupported ZIP member.")
            total += member.file_size
            if name in names or total > MAX_PROJECT_BYTES or len(names) >= MAX_FILES:
                raise ValueError("ZIP exceeds workspace limits.")
            names.add(name)
            if not member.is_dir():
                members.append((member, name))
        return members

    @contextmanager
    def editable(self, wid):
        if not isinstance(wid, str) or not re.fullmatch(r"[a-f0-9]{32}", wid):
            raise ValueError("Choose a workspace.")
        directory = self.root / wid
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if directory.is_symlink() or not directory.is_dir() or not db.execute(
                "SELECT 1 FROM runs WHERE workspace=? AND kind='import' AND status='done'", (wid,)
            ).fetchone():
                raise ValueError("Workspace is not ready.")
            if db.execute("SELECT 1 FROM runs WHERE workspace=? AND status='running'", (wid,)).fetchone():
                raise ValueError("Wait for the current agent to finish.")
            yield directory

    def files(self, wid):
        with self.editable(wid) as directory:
            paths = []
            for folder, dirs, names in os.walk(directory):
                dirs[:] = [d for d in dirs if d.lower() not in (".git", "node_modules", ".venv")
                           and not (Path(folder) / d).is_symlink()]
                for name in names:
                    path = Path(folder) / name
                    if name.lower() != ".git" and not path.is_symlink() and path.is_file():
                        paths.append(path.relative_to(directory).as_posix())
                        if len(paths) > MAX_FILES:
                            raise ValueError("Too many files to display.")
            return sorted(paths)

    def document(self, wid, name, update=None):
        with self.editable(wid) as directory:
            target = directory
            for part in relative_file(name).parts:
                target = target / part
                if target.is_symlink() or target.resolve().parent != target.parent.resolve():
                    raise ValueError("Links are not editable.")
            if not target.resolve().is_relative_to(directory.resolve()):
                raise ValueError("Invalid file path.")
            if not target.is_file() or target.stat().st_size > 256 * 1024:
                raise ValueError("Select an existing text file up to 256 KB.")
            data = target.read_bytes()
            if b"\0" in data:
                raise ValueError("Binary files cannot be edited.")
            text = data.decode("utf-8")
            revision = hashlib.sha256(data).hexdigest()
            if update is not None:
                if update.get("revision") != revision:
                    raise ValueError("This file changed. Copy your edits before reloading.")
                text = update.get("text")
                if not isinstance(text, str) or "\0" in text:
                    raise ValueError("Invalid text.")
                if b"\r\n" in data:
                    text = text.replace("\r\n", "\n").replace("\n", "\r\n")
                data = text.encode("utf-8")
                if len(data) > 256 * 1024:
                    raise ValueError("File exceeds 256 KB.")
                temp = target.with_name(".rudra-" + uuid.uuid4().hex)
                try:
                    with temp.open("xb") as stream:
                        stream.write(data)
                        stream.flush()
                        os.fsync(stream.fileno())
                    temp.chmod(target.stat().st_mode & 0o777)
                    temp.replace(target)
                finally:
                    temp.unlink(missing_ok=True)
                revision = hashlib.sha256(data).hexdigest()
            return {"text": text, "revision": revision}

    def cancel(self, rid):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM runs WHERE id=? AND kind='task'", (rid,)).fetchone()
            if not row or row["status"] not in ("queued", "running"):
                raise ValueError("This task is no longer active.")
            if row["status"] == "running":
                with self.process_lock:
                    process = self.processes.get(rid)
                    if not process or process.poll() is not None:
                        raise ValueError("Stage is starting or finishing. Refresh and retry.")
                    self.terminate(process)
                    self.cancelled.add(rid)
            else:
                db.execute("UPDATE runs SET status='interrupted', result='Cancelled before start.' WHERE id=?", (rid,))

    def terminate(self, process):
        if getattr(process, "container_name", None):
            try:
                subprocess.run([self.podman, "rm", "-f", process.container_name],
                               timeout=15, capture_output=True, check=True)
            except subprocess.SubprocessError as exc:
                if process.poll() is None:
                    raise ValueError("Container shutdown could not be verified.") from exc
        if os.name == "posix":
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                           capture_output=True, timeout=10)
            if process.poll() is None:
                process.kill()

    def export(self, wid):
        if not re.fullmatch(r"[a-f0-9]{32}", wid):
            raise ValueError("Unknown workspace.")
        directory = self.root / wid
        if not directory.is_dir():
            raise ValueError("Workspace is not ready.")
        archive = io.BytesIO()
        size = 0
        count = 0
        with self.connect() as db, zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM runs WHERE workspace=? AND status='running'", (wid,)).fetchone():
                raise ValueError("Wait for the active workspace run before downloading.")
            for folder, dirs, files in os.walk(directory):
                dirs[:] = sorted(d for d in dirs if d.lower() != ".git" and not (Path(folder) / d).is_symlink())
                for filename in sorted(files):
                    item = Path(folder) / filename
                    if item.is_symlink() or not item.is_file() or item.name.lower() == ".git":
                        continue
                    size += item.stat().st_size
                    count += 1
                    if size > MAX_PROJECT_BYTES or count > MAX_FILES:
                        raise ValueError("Workspace exceeds ZIP export limits.")
                    bundle.write(item, item.relative_to(directory).as_posix())
        return archive.getvalue()

    def run(self, body, scheduled=False):
        wid, prompt = str(body.get("workspace", "")), str(body.get("prompt", "")).strip()
        if not self.workers:
            raise ValueError("The VPS coding worker is unavailable.")
        if not 1 <= len(prompt) <= 16000:
            raise ValueError("Enter a task up to 16,000 characters.")
        engines = self.resolve_engines(body)
        rid = uuid.uuid4().hex
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            status = db.execute("SELECT status FROM runs WHERE workspace=? AND kind='import'", (wid,)).fetchone()
            if not status or status["status"] != "done":
                raise ValueError("Select a successfully imported workspace.")
            if scheduled and db.execute(
                "SELECT 1 FROM runs WHERE workspace=? AND status IN ('queued','running','waiting')",
                (wid,),
            ).fetchone():
                raise ValueError("Skipped while workspace busy")
            team = body.get("team", "solo")

            count = len(TEAMS.get(str(team), [])) or 1
            if not isinstance(engines, list) or len(engines) not in (1, count) or any(
                not isinstance(engine, str) or engine not in self.workers for engine in engines
            ):
                raise ValueError("Select an available worker for each stage.")
            if len(engines) == 1:
                engines = engines * count
            if team == "solo":
                db.execute("INSERT INTO runs VALUES (?,?,?,'queued','','task')", (rid, wid, prompt))
                role = str(body.get("role", "Assistant"))
                if role not in ROLES:
                    raise ValueError("Unknown role.")
                self.assign(db, rid, engines[0], role)
            elif isinstance(team, str) and team in TEAMS:
                previous = None
                for (role, instruction), engine in zip(TEAMS[team], engines):
                    stage = uuid.uuid4().hex if previous else rid
                    task = f"[{role}] {instruction}\nTeam objective: {prompt}"
                    db.execute("INSERT INTO runs VALUES (?,?,?,?,'','task')",
                               (stage, wid, task, "waiting" if previous else "queued"))
                    db.execute("INSERT INTO handoffs VALUES (?,?)", (stage, previous))
                    self.assign(db, stage, engine, role)
                    previous = stage
            else:
                raise ValueError("Choose a supported team.")
        return rid

    def retry(self, run_id):
        """Queue a fresh attempt and its unfinished successors, preserving prior results."""
        if not self.workers:
            raise ValueError("The VPS coding worker is unavailable.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT replacement FROM retries WHERE original=?", (run_id,)).fetchone()
            if existing:
                return existing["replacement"]
            stages = db.execute("""
                WITH RECURSIVE remaining(id, depth) AS (
                    SELECT id, 0 FROM runs WHERE id=? AND kind='task'
                        AND status IN ('error','interrupted')
                    UNION ALL
                    SELECT h.run, depth+1 FROM remaining JOIN handoffs h ON h.predecessor=remaining.id
                )
                SELECT r.*, coalesce(a.engine,'codex') AS engine FROM remaining JOIN runs r ON r.id=remaining.id
                LEFT JOIN assignments a ON a.run=r.id ORDER BY depth
            """, (run_id,)).fetchall()
            if not stages:
                raise ValueError("Choose a failed or interrupted task.")
            wid = stages[0]["workspace"]
            if db.execute("SELECT 1 FROM runs WHERE workspace=? AND status IN ('queued','running')",
                          (wid,)).fetchone():
                raise ValueError("Wait for this workspace to finish before retrying.")
            previous = None
            first = uuid.uuid4().hex
            for stage in stages:
                rid = uuid.uuid4().hex if previous else first
                db.execute("INSERT INTO runs VALUES (?,?,?,?,'','task')",
                           (rid, wid, stage["prompt"], "waiting" if previous else "queued"))
                db.execute("INSERT INTO handoffs VALUES (?,?)", (rid, previous))
                if stage["engine"] not in self.workers:
                    raise ValueError("Restore the original worker before retrying.")
                db.execute("INSERT INTO assignments VALUES (?,?)", (rid, stage["engine"]))
                db.execute("INSERT INTO machines SELECT ?,role,name,cpu,ram,isolated FROM machines WHERE run=?",
                           (rid, stage["id"]))
                previous = rid
            db.execute("INSERT INTO retries VALUES (?,?)", (run_id, first))
            return first

    def claim(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            # Recover dependent stages after a shutdown or a failed predecessor.
            db.execute("""WITH RECURSIVE blocked(id) AS (
                SELECT id FROM runs WHERE status IN ('interrupted','error','blocked')
                UNION SELECT h.run FROM handoffs h JOIN blocked b ON h.predecessor=b.id
            ) UPDATE runs SET status='blocked', result='Previous stage failed. Review before retrying.'
              WHERE status='waiting' AND id IN (SELECT id FROM blocked)""")
            db.execute("""UPDATE runs SET status='queued' WHERE status='waiting'
                AND id IN (SELECT h.run FROM handoffs h JOIN runs r ON r.id=h.predecessor
                           WHERE r.status='done')""")
            row = db.execute("""
                SELECT q.*, coalesce(a.engine,'codex') AS engine FROM runs q
                LEFT JOIN assignments a ON a.run=q.id WHERE q.status='queued'
                AND NOT EXISTS (SELECT 1 FROM runs active
                                WHERE active.workspace=q.workspace AND active.status='running')
                ORDER BY q.rowid LIMIT 1
            """).fetchone()
            if row:
                db.execute("UPDATE runs SET status='running' WHERE id=?", (row["id"],))
            return row

    def execute(self, run):
        with self.connect() as db:
            machine = db.execute("SELECT * FROM machines WHERE run=?", (run["id"],)).fetchone()
            workspace = db.execute("SELECT * FROM workspaces WHERE id=?", (run["workspace"],)).fetchone()
            previous = db.execute(
                """SELECT prompt, status, result, m.role FROM runs LEFT JOIN machines m ON m.run=runs.id WHERE workspace=? AND kind='task' AND status='done'
                   AND runs.rowid < (SELECT rowid FROM runs WHERE id=?) ORDER BY runs.rowid DESC LIMIT 5""",
                (run["workspace"], run["id"]),
            ).fetchall()
        directory = self.root / workspace["id"]
        if run["kind"] == "import":
            staging = self.root / (workspace["id"] + ".import")
            staging.mkdir()
            if workspace["repo"]:
                env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
                subprocess.run(
                    ["git", "-c", "credential.helper=", "-c", "http.followRedirects=false",
                     "-c", "core.hooksPath=" + os.devnull, "clone", "--depth=1", "--", workspace["repo"], str(staging)],
                    check=True, capture_output=True, env=env, timeout=180,
                )
            else:
                seed = json.loads(workspace["seed"])
                if seed.get("archive"):
                    with zipfile.ZipFile(io.BytesIO(base64.b64decode(seed["archive"]))) as bundle:
                        for member, name in self.archive_members(bundle):
                            target = staging / name
                            target.parent.mkdir(parents=True, exist_ok=True)
                            with bundle.open(member) as source, target.open("xb") as destination:
                                shutil.copyfileobj(source, destination)
                else:
                    for filename, content in seed.get("files", seed).items():
                        target = staging / relative_file(filename)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_text(content, encoding="utf-8")
            staging.rename(directory)
            return "done", "Workspace ready."
        worker = self.workers.get(run["engine"])
        if not worker:
            return "error", "The VPS coding worker is unavailable."
        context = json.dumps([dict(row) for row in reversed(previous)], ensure_ascii=False)
        prompt = (
            "Continue the user's project in this workspace. Historical runs below are context. "
            "The current request is authoritative. Summarize completed work and any remaining steps.\n\n"
            f"Historical runs:\n{context}\n\nCurrent request:\n{run['prompt']}"
        )
        if machine:
            prompt = f"Your assigned role is {machine['role']}. " + prompt
        # Keep hub settings and provider keys out of the coding worker's environment.
        allow = {"HOME", "PATH", "LANG", "LC_ALL", "TMPDIR", "TERM"}
        if run["engine"] == "claude":
            allow.add("ANTHROPIC_API_KEY")
        elif run["engine"] == "gemini":
            allow.update(("GEMINI_API_KEY", "GOOGLE_CLOUD_PROJECT"))
        elif run["engine"] == "codex":
            allow.update(("OPENAI_API_KEY", "CODEX_HOME"))
        if os.name == "nt":
            allow.update(("SYSTEMROOT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "COMSPEC"))
        if machine and machine["isolated"]:
            allow.update(("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"))
        env = {k: v for k, v in os.environ.items() if k in allow}
        output = self.root / (run["id"] + ".result")
        answer = self.root / (run["id"] + ".answer")
        if run["engine"] == "claude":
            mode = ["--bare"] if env.get("ANTHROPIC_API_KEY") else ["--strict-mcp-config", "--setting-sources", "user"]
            command = [worker, "-p", *mode, "--no-session-persistence", "--output-format", "text",
                       "--tools", "Read,Glob,Grep,Edit,Write", "--permission-mode", "acceptEdits"]
        elif run["engine"] == "gemini":
            command = [worker, "-p", "Follow the task from stdin.", "--approval-mode", "auto_edit"]
        elif run["engine"] == "agy":
            if os.name == "nt" and not worker.lower().endswith(".exe"):
                raise ValueError("Select the native agy.exe executable.")
            command = [worker, "-p", prompt]
        else:
            command = [worker, "-a", "never", "exec", "--sandbox", "workspace-write",
                       "--skip-git-repo-check", "--output-last-message", str(answer), "-"]
        if machine and machine["isolated"]:
            command = self.machine_command(machine, directory, command, env, run["id"])
        try:
            with output.open("w+b") as log:
                with subprocess.Popen(
                    command,
                    cwd=directory, env=env, stdin=subprocess.PIPE, stdout=log,
                    stderr=subprocess.STDOUT, start_new_session=os.name == "posix",
                ) as job:
                    with self.process_lock:
                        if machine and machine["isolated"]:
                            job.container_name = "rudra-" + run["id"]
                        self.processes[run["id"]] = job
                    try:
                        job.communicate(b"" if run["engine"] == "agy" else prompt.encode(), timeout=3600)
                    except subprocess.TimeoutExpired:
                        self.terminate(job)
                        job.wait()
                        raise
                    finally:
                        with self.process_lock:
                            self.processes.pop(run["id"], None)
                            cancelled = run["id"] in self.cancelled
                            self.cancelled.discard(run["id"])
                    if cancelled:
                        return "interrupted", "Stopped by owner. Review partial edits before retrying."
                if job.returncode == 0 and answer.is_file():
                    return "done", answer.read_text(encoding="utf-8", errors="replace")[-12000:]
                log.seek(max(0, log.tell() - 12000))
                return ("done" if job.returncode == 0 else "error"), log.read().decode("utf-8", errors="replace")
        finally:
            output.unlink(missing_ok=True)
            answer.unlink(missing_ok=True)

    def execute_with_backup(self, run):
        status, result = self.execute(run)
        backup = self.quota_backup
        if (status != "error" or run["kind"] != "task" or backup not in self.workers
                or backup == run["engine"] or self.stop.is_set()):
            return status, result
        # Accept a terminal CLI quota diagnostic only. Never replay business actions.
        lines = result.strip().splitlines()
        if not lines or not re.fullmatch(
                r'(?:error:\s*)?(?:insufficient_quota|quota_exceeded|usage_limit_reached|'
                r'you have exceeded your daily quota|you.ve hit your usage limit)[.!]?',
                lines[-1].strip(), re.I):
            return status, result
        with self.connect() as db:
            profile = db.execute("SELECT role FROM machines WHERE run=?", (run["id"],)).fetchone()
            if not profile or profile["role"] not in ("Planner", "Developer", "Reviewer"):
                return status, result
            note = f'{run["engine"]} quota exhausted. Continuing with {backup}.'
            db.execute("UPDATE assignments SET engine=? WHERE run=?", (backup, run["id"]))
            db.execute("UPDATE runs SET result=? WHERE id=?", (note, run["id"]))
        resumed = dict(run, engine=backup)
        resumed["prompt"] = ("A prior worker ran out of quota. Inspect existing changes first. "
                             "Continue unfinished work only. Do not repeat external actions.\n"
                             + run["prompt"])
        status, text = self.execute(resumed)
        return status, note + "\n" + text

    def loop(self):
        while not self.stop.is_set():
            run = self.claim()
            if not run:
                self.stop.wait(1)
                continue
            try:
                status, result = self.execute_with_backup(run)
            except subprocess.TimeoutExpired:
                status, result = "interrupted", "The operation timed out. Review the workspace before continuing."
            except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, subprocess.CalledProcessError) as exc:
                status, result = "error", ("Workspace import failed. Check the repository URL or uploaded file paths." if run["kind"] == "import" else str(exc))
            with self.connect() as db:
                db.execute("UPDATE runs SET status=?, result=? WHERE id=?", (status, result, run["id"]))
                if status == "done" and run["kind"] == "import":
                    db.execute("UPDATE workspaces SET seed='{}' WHERE id=?", (run["workspace"],))
