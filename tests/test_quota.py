import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from rudra_workspace import WorkspaceHub


@unittest.skipUnless(os.name == "posix", "shell fixtures")
class BackupTest(unittest.TestCase):
    def test_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            primary, backup = root / "primary", root / "backup"
            primary.write_text("#!/bin/sh\ncat >/dev/null\necho partial > draft\necho quota_exceeded >&2\nexit 1\n")
            backup.write_text("""#!/bin/sh
grep -q 'Continue unfinished' && grep -q partial draft &&
test -z "$OPENAI_API_KEY" && echo done >> audit
""")
            for worker in (primary, backup):
                worker.chmod(0o700)
            with patch.dict(os.environ, RUDRA_CODEX_BIN=str(primary), RUDRA_GEMINI_BIN=str(backup),
                            RUDRA_QUOTA_BACKUP="gemini", OPENAI_API_KEY="fixture"):
                hub = WorkspaceHub(root, True)
                try:
                    def wait(rid):
                        for _ in range(150):
                            for r in hub.snapshot()["runs"]:
                                if r["id"] == rid and r["status"] in ("done", "error"):
                                    return r
                            time.sleep(.1)
                        self.fail("timeout")
                    wid = hub.create({"name":"project", "files":{"start":"a"}})
                    wait(hub.snapshot()["runs"][0]["id"])
                    def run(role):
                        return wait(hub.run({"workspace":wid, "prompt":"edit", "role":role, "engines":["codex"]}))
                    result = run("Developer")
                    self.assertEqual((result["status"], result["engine"]), ("done", "gemini"))
                    self.assertEqual(run("Operator")["status"], "error")
                    primary.write_text("#!/bin/sh\necho Unauthorized\nexit 1\n")
                    self.assertEqual(run("Planner")["status"], "error")
                    self.assertEqual((hub.root / wid / "audit").read_text(), "done\n")
                finally:
                    hub.close()
