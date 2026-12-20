import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import rudra_server as server


class AppInventoryTest(unittest.TestCase):
    def test_linux_launcher_overrides_and_actions(self):
        with tempfile.TemporaryDirectory() as tmp:
            user = Path(tmp) / "user"
            system = Path(tmp) / "system"
            for root in (user, system):
                (root / "applications").mkdir(parents=True)
            app = "[Desktop Entry]\nType=Application\nName=Music\n"
            (system / "applications/music.desktop").write_text(app)
            (user / "applications/music.desktop").write_text(app + "Hidden=true\n")
            (system / "applications/background.desktop").write_text(app + "NoDisplay=true\n")
            (user / "applications/editor.desktop").write_text(
                app + "Name=Editor\nExec=/private/file\n[Desktop Action new]\nName=New\n"
            )
            with patch.dict(os.environ, XDG_DATA_HOME=str(user), XDG_DATA_DIRS=str(system)):
                items = list(server._linux_apps())
                self.assertIn(("Editor", "Desktop apps"), items)
                self.assertFalse(any(name in ("Music", "New") for name, _ in items))

    def test_apple_bundles(self):
        sample = [("/Applications", ["Tools", "Browser.app"], []),
                  ("/Applications/Tools", ["Editor.app"], [])]
        with patch.object(server.os, "walk", side_effect=[[], sample, []]):
            self.assertEqual([a[0] for a in server._mac_apps()], ["Browser", "Editor"])
            self.assertEqual(sample[0][1], ["Tools"])

    def test_authenticated_inventory_cache_and_privacy(self):
        engine = SimpleNamespace(window_controller={})
        with tempfile.TemporaryDirectory() as tmp, patch.object(server, "DATA_DIR", Path(tmp)), \
                patch.object(server, "IS_WINDOWS", True), patch.object(server, "_windows_apps") as scan:
            scan.return_value = [("My  Editor", "Start menu"), ("my editor", "Installed apps"),
                                 (None, "Installed apps"), (r"C:\Private\launcher.exe", "Start menu")]
            hub, port = server.create_server(engine, "test-owner")
            thread = threading.Thread(target=hub.serve_forever, daemon=True)
            thread.start()
            def request(auth=True, refresh=False):
                client = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
                try:
                    client.request("GET", "/rudra/api/team/apps" + ("?refresh=1" if refresh else ""),
                                   headers={"Authorization": "Bearer test-owner"} if auth else {})
                    response = client.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    client.close()
            try:
                self.assertEqual(request(auth=False)[0], 401)
                scan.assert_not_called()
                status, result = request()
                self.assertEqual(status, 200)
                self.assertEqual(result["platform"], "Windows")
                self.assertEqual(len(result["apps"]), 1)
                editor = result["apps"][0]
                self.assertEqual(set(editor), {"id", "name", "source"})
                self.assertEqual(editor["name"], "My Editor")
                scan.return_value = [("My Editor", "Installed apps"), ("Browser", "Start menu")]
                self.assertEqual(request()[1], result)
                self.assertEqual(scan.call_count, 1)
                updated = request(refresh=True)[1]["apps"]
                self.assertEqual([a["name"] for a in updated], ["Browser", "My Editor"])
                self.assertEqual(updated[1]["id"], editor["id"])
                self.assertEqual(scan.call_count, 2)
            finally:
                hub.shutdown()
                hub.server_close()
                engine.workspace.close()
                thread.join()


if __name__ == "__main__":
    unittest.main()
