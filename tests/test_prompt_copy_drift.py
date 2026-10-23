"""The standard selector copy in src/common must match the upstream library, so the upstream library's selector tests also cover it."""
import ast
import unittest
from pathlib import Path

COMMON = Path(__file__).resolve().parents[1] / "src" / "common"
UPSTREAM = Path(__import__("os").environ.get("PSK_COMMON_UPSTREAM", "/nonexistent"))

VERBATIM = [
    "selector/config.py", "selector/item.py", "selector/prompt.py", "selector/selector.py",
    "style/__init__.py", "style/style.py", "style/theme.py",
    "policy/__init__.py", "policy/danger.py", "policy/nav.py", "policy/permission.py", "policy/policy.py",
    "browser/base/message_manager.py",
]


def _functions(path):
    src = path.read_text(encoding="utf-8")
    return {n.name: ast.get_source_segment(src, n)
            for n in ast.parse(src).body if isinstance(n, ast.FunctionDef)}


@unittest.skipUnless(UPSTREAM.is_dir(), "set PSK_COMMON_UPSTREAM to the upstream common/ to compare")
class CopyMatchesUpstream(unittest.TestCase):
    def test_verbatim_files(self):
        for rel in VERBATIM:
            with self.subTest(rel=rel):
                self.assertEqual((COMMON / rel).read_text(encoding="utf-8"),
                                 (UPSTREAM / rel).read_text(encoding="utf-8"),
                                 f"{rel} differs from the upstream library — re-copy it")

    def test_prompt_utils_functions(self):
        ours, theirs = _functions(COMMON / "prompt_utils.py"), _functions(UPSTREAM / "prompt_utils.py")
        self.assertTrue(ours)
        drifted = [name for name, body in ours.items() if body != theirs.get(name)]
        self.assertEqual(drifted, [], "functions differing from the upstream library")


if __name__ == "__main__":
    unittest.main()
