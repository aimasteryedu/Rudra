import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from rudra_workspace import WorkspaceHub


class WorkspacePoolTest(unittest.TestCase):
    def wait_for(self, condition):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            runs = self.hub.snapshot()["runs"]
            if condition(runs):
                return runs
            time.sleep(0.1)
        self.fail(str(runs))

    @unittest.skipUnless(os.name == "posix", "Linux worker fixture")
    def test_edit_conflict_and_stop(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            worker = root / "slow"
            worker.write_text("#!/bin/sh\ntouch started\nsleep 30\n")
            worker.chmod(0o700)
            with patch.dict(os.environ, RUDRA_CODEX_BIN=str(worker)):
                self.hub = WorkspaceHub(root, True)
            try:
                wid = self.hub.create({"name": "draft", "files": {"a.txt": "first"}})
                self.wait_for(lambda rows: rows[0]["status"] == "done")
                folder = self.hub.root / wid
                (folder / "link").symlink_to(worker)
                self.assertEqual(self.hub.files(wid), ["a.txt"])
                for name in ("../outside", "link", ".git/config"):
                    with self.assertRaises(ValueError):
                        self.hub.document(wid, name)
                change = self.hub.document(wid, "a.txt")
                change["text"] = "new"
                self.hub.document(wid, "a.txt", change)
                with self.assertRaises(ValueError):
                    self.hub.document(wid, "a.txt", change)
                rid = self.hub.run({"workspace": wid, "prompt": "wait", "team": "coding"})
                self.wait_for(lambda rows: (folder / "started").exists())
                with self.assertRaises(ValueError):
                    self.hub.document(wid, "a.txt")
                self.hub.cancel(rid)
                rows = self.wait_for(lambda rows: rows[0]["status"] == "blocked")
                self.assertEqual(rows[2]["status"], "interrupted")
                self.assertEqual(self.hub.document(wid, "a.txt")["text"], "new")
            finally:
                self.hub.close()

    @unittest.skipUnless(os.name == "posix", "Linux worker fixture")
    def test_mixed_team_retry_and_credentials(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            claude = root / "claude"
            codex = root / "codex"
            claude.write_text("""#!/bin/sh
set -e
test "$1" = "-p"
test "$ANTHROPIC_API_KEY" = "test-a"
test -z "$OPENAI_API_KEY"
cat >/dev/null
echo claude >> history
echo planning-result
""")
            codex.write_text("""#!/bin/sh
set -e
test "$OPENAI_API_KEY" = "test-o"
test -z "$ANTHROPIC_API_KEY"
grep -q planning-result
echo codex >> history
if [ ! -f retry ]; then touch retry; exit 1; fi
echo implemented
""")
            for tool in (claude, codex):
                tool.chmod(0o700)
            with patch.dict(os.environ, RUDRA_CLAUDE_BIN=str(claude), RUDRA_CODEX_BIN=str(codex),
                            ANTHROPIC_API_KEY="test-a", OPENAI_API_KEY="test-o"):
                self.hub = WorkspaceHub(root, True)
                try:
                    wid = self.hub.create({"name": "mixed"})
                    self.wait_for(lambda rows: rows[0]["status"] == "done")
                    self.hub.run({"workspace": wid, "prompt": "build", "team": "coding",
                                  "engines": ["claude", "codex", "claude"]})
                    rows = self.wait_for(lambda rows: rows[0]["status"] == "blocked")
                    self.assertEqual(rows[1]["engine"], "codex")
                    self.hub.retry(rows[1]["id"])
                    self.wait_for(lambda rows: rows[0]["status"] == "done")
                    history = (self.hub.root / wid / "history").read_text().splitlines()
                    self.assertEqual(history, ["claude", "codex", "codex", "claude"])
                finally:
                    self.hub.close()

    @unittest.skipUnless(os.name == "posix", "Linux worker fixture")
    def test_parallel_projects_and_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            executable = root / "worker"
            executable.write_text("""#!/bin/sh
cat >/dev/null
while [ ! -f ../release ]; do sleep 0.1; done
if [ -f fail ]; then exit 1; fi
echo done
""")
            executable.chmod(0o700)
            with patch.dict(os.environ, RUDRA_CODEX_BIN=str(executable), RUDRA_WORKSPACE_SLOTS="2"):
                self.hub = WorkspaceHub(root, True)
            try:
                first, second = [self.hub.create({"name": name}) for name in ("alpha", "beta")]
                self.wait_for(lambda rows: sum(r["status"] == "done" for r in rows) == 2)
                marker = self.hub.root / second / "fail"
                marker.touch()
                for name in ("one", "two"):
                    self.hub.run({"workspace": first, "prompt": name})
                failed = self.hub.run({"workspace": second, "prompt": "report", "team": "business"})
                rows = self.wait_for(lambda rows: sum(r["status"] == "running" for r in rows) == 2)
                self.assertEqual({first, second}, {r["workspace"] for r in rows if r["status"] == "running"})
                self.assertEqual("queued", next(r["status"] for r in rows if r["prompt"] == "two"))
                (self.hub.root / "release").touch()
                self.wait_for(lambda rows: sum(r["status"] == "blocked" for r in rows) == 2)
                marker.unlink()
                with ThreadPoolExecutor(2) as pool:
                    attempts = list(pool.map(self.hub.retry, [failed, failed]))
                self.assertEqual(attempts[0], attempts[1])
                rows = self.wait_for(lambda rows: sum(r["status"] == "done" for r in rows) == 7)
                self.assertEqual(10, len(rows))
                self.assertEqual(attempts[0], next(r["replacement"] for r in rows if r["id"] == failed))
            finally:
                (self.hub.root / "release").touch()
                self.hub.close()


if __name__ == "__main__":
    unittest.main()
