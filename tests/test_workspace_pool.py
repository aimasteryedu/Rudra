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
                self.hub.stop.set()
                (self.hub.root / "release").touch()


if __name__ == "__main__":
    unittest.main()
