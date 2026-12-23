"""The repository has no private traces (user name, machine name, personal work folders)."""

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Private strings come from PSK_PRIVATE_TERMS (comma-separated) so this file itself holds none.
TERMS = [t for t in __import__("os").environ.get("PSK_PRIVATE_TERMS", "").split(",") if t]
ALLOW: dict[str, set[str]] = {}


def _tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    return [p for p in out.decode().split("\0") if p and not p.endswith(("uv.lock", ".png", ".jpg", ".gif"))]


class PersonalTracesTest(unittest.TestCase):
    def test_no_personal_traces_in_tracked_files(self):
        if not TERMS:
            self.skipTest("set PSK_PRIVATE_TERMS to check for private strings")
        pat = re.compile("|".join(re.escape(t) for t in TERMS))
        hits = []
        for rel in _tracked():
            path = ROOT / rel
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for n, line in enumerate(text.splitlines(), 1):
                m = pat.search(line)
                if m and m.group(0) not in ALLOW.get(rel, set()):
                    hits.append(f"{rel}:{n}: {m.group(0)}")
        assert not hits, "\n".join(hits[:20])


if __name__ == "__main__":
    unittest.main()
