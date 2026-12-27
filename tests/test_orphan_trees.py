"""Ownerless trees — those in use and those of live sessions are not picked."""
import subprocess
import unittest
from unittest.mock import patch

from src.process_killer import orphan_trees as ot
from src.process_killer.categories import (
    _is_orphan_browser, _is_orphan_portforward, _is_tmux_leftover,
)
from src.process_killer.models import ProcessInfo


def _proc(pid: int, ppid: str, command: str, etime: int = 200000) -> ProcessInfo:
    return ProcessInfo(user="dev", pid=pid, ppid=ppid, cpu=0.0, mem=0.0, stat="S",
                       start="1", uptime="1", etime_seconds=etime, command=command,
                       name=command[:20], type="other")


PF = "uv run kube" + "ctl port-" + "forward svc/a 25358:50358"
TABLE = {
    10: (1, PF),              # supervisor root (ownerless)
    11: (10, PF),             # its child
    20: (999, PF),            # belongs to a live session
    30: (1, "tmux new-session -d -s dead-session -n run"),
    31: (1, "tmux new-session -d -s live-session -n run"),
    40: (1, "node browser-reuse-server.cjs"),
    41: (40, "chrome-headless-shell --type=renderer"),   # held by the server
    50: (1, "chrome-headless-shell --type=renderer"),    # ownerless
}


class OrphanTrees(unittest.TestCase):
    def setUp(self):
        ot._cached_ps.cache_clear()
        patch.object(ot, "_ps", return_value=TABLE).start()
        self.addCleanup(patch.stopall)

    def test_portforward_tree_is_taken_whole_when_no_connection(self):
        with patch.object(ot, "busy_ports", return_value=set()):
            self.assertTrue(_is_orphan_portforward(_proc(10, "1", PF)))
            self.assertTrue(_is_orphan_portforward(_proc(11, "10", PF)),
                            "killing only the child lets the root revive it, so the child is picked too")

    def test_portforward_with_a_live_connection_is_left_alone(self):
        with patch.object(ot, "busy_ports", return_value={"25358"}):
            self.assertFalse(_is_orphan_portforward(_proc(10, "1", PF)))

    def test_portforward_of_a_live_session_is_left_alone(self):
        with patch.object(ot, "busy_ports", return_value=set()):
            self.assertFalse(_is_orphan_portforward(_proc(20, "999", PF)))

    def test_young_portforward_is_left_alone(self):
        with patch.object(ot, "busy_ports", return_value=set()):
            self.assertFalse(_is_orphan_portforward(_proc(10, "1", PF, etime=3600)))

    def test_tmux_starter_is_taken_only_when_its_session_is_gone(self):
        with patch.object(ot, "live_tmux", return_value=({99}, {"live-session"})):
            self.assertTrue(_is_tmux_leftover(_proc(30, "1", TABLE[30][1])))
            self.assertFalse(_is_tmux_leftover(_proc(31, "1", TABLE[31][1])))

    def test_live_tmux_server_is_kept_after_its_first_session_is_closed(self):
        with patch.object(ot, "live_tmux", return_value=({30}, {"other-session"})):
            self.assertFalse(_is_tmux_leftover(_proc(30, "1", TABLE[30][1])))

    def test_nothing_is_taken_when_tmux_cannot_be_read(self):
        ot._cached_tmux.cache_clear()
        self.addCleanup(ot._cached_tmux.cache_clear)
        failed = subprocess.CompletedProcess([], 1, stdout="", stderr="no server running")
        for broken in ({"side_effect": FileNotFoundError("tmux")}, {"return_value": failed},
                       {"side_effect": subprocess.TimeoutExpired("tmux", 10)}):
            ot._cached_tmux.cache_clear()
            with patch.object(ot.subprocess, "run", **broken):
                self.assertFalse(_is_tmux_leftover(_proc(30, "1", TABLE[30][1])))

    def test_servers_on_other_sockets_are_live_too(self):
        def run(argv, **_kw):
            text = "31 work\n" if "-S" in argv else "30 a\n30 b c\n"
            return subprocess.CompletedProcess(argv, 0, stdout=text, stderr="")

        ot._cached_tmux.cache_clear()
        self.addCleanup(ot._cached_tmux.cache_clear)
        with patch.object(ot, "_tmux_sockets", return_value=["/tmp/tmux-1/x"]), \
                patch.object(ot.subprocess, "run", side_effect=run):
            self.assertEqual(ot.live_tmux(), ({30, 31}, {"a", "b c", "work"}))

    def test_browser_held_by_a_live_reuse_server_is_left_alone(self):
        self.assertFalse(_is_orphan_browser(_proc(41, "40", TABLE[41][1])))

    def test_orphaned_browser_is_taken(self):
        self.assertTrue(_is_orphan_browser(_proc(50, "1", TABLE[50][1])))

    def test_a_desktop_app_helper_is_never_matched(self):
        """The ego lite app and tests share one binary. Killing helpers the app started would kill the user's browser."""
        app = {
            587: (1, "/Applications/ego lite.app/Contents/MacOS/ego lite"),
            745: (587, "ego Helper (Aperitif).app/Contents/MacOS/ego Helper (Aperitif) --type=utility"),
        }
        ot._cached_ps.cache_clear()
        with patch.object(ot, "_ps", return_value=app):
            self.assertFalse(_is_orphan_browser(_proc(745, "587", app[745][1])))

    def test_young_browser_is_left_alone(self):
        self.assertFalse(_is_orphan_browser(_proc(50, "1", TABLE[50][1], etime=600)))


if __name__ == "__main__":
    unittest.main()
