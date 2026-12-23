import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.process_killer import user_config

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hooks"))
import gradle_lock_stall as stall  # noqa: E402
import lock_deadlock  # noqa: E402


class UserConfigTest(unittest.TestCase):
    def test_excludes_read_from_config_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            p.write_text(json.dumps({"excludes": ["Slack", " Cursor "]}))
            self.assertEqual(user_config.load_excludes(p), ["Slack", "Cursor"])

    def test_missing_config_means_no_excludes(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(user_config.load_excludes(Path(d) / "none.json"), [])

    def test_env_points_to_config(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.json"
            p.write_text(json.dumps({"excludes": ["A"]}))
            os.environ["PSK_CONFIG"] = str(p)
            try:
                self.assertEqual(user_config.load_excludes(), ["A"])
            finally:
                del os.environ["PSK_CONFIG"]


class HookLocksTest(unittest.TestCase):
    def test_hooks_have_no_default_lock_paths(self):
        self.assertFalse(hasattr(stall, "DEFAULT_LOCK"))
        self.assertFalse(hasattr(lock_deadlock, "DEFAULT_LOCKS"))

    def test_stall_without_locks_watches_nothing(self):
        self.assertEqual(stall.tick({}, {}, {}, 0.0), [])


class InstallerTest(unittest.TestCase):
    def test_install_requires_label(self):
        env = {k: v for k, v in os.environ.items() if k != "PSK_LABEL"}
        r = subprocess.run(["bash", str(ROOT / "deploy" / "install-daemon.sh")], env=env,
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("PSK_LABEL", r.stderr)

    def test_deploy_scripts_use_their_own_location(self):
        for name in ("install-daemon.sh", "uninstall-daemon.sh"):
            text = (ROOT / "deploy" / name).read_text()
            self.assertNotIn("/Users/", text, name)
            self.assertNotIn("$HOME/src", text, name)


if __name__ == "__main__":
    unittest.main()
