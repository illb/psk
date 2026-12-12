import sys
import unittest
from pathlib import Path

from src.process_killer.idle_tracker import IdleTracker
from src.process_killer.models import ProcessInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hooks"))
import gradle_lock_stall as stall  # noqa: E402
import memory_pressure as mp  # noqa: E402

GRADLE = "/opt/jdk/bin/java org.gradle.launcher.daemon.bootstrap.GradleDaemon 8.14"
KOTLIN = "/opt/jdk/bin/java org.jetbrains.kotlin.daemon.KotlinCompileDaemon"
NORMAL = {"kernel": 1, "free_percent": 60, "swap_gb": 2.0}
PRESSURE = {"kernel": 2, "free_percent": 30, "swap_gb": 35.0}
TOP = [{"pid": 107, "uid": 0, "gb": 38.0, "name": "fseventsd"}, {"pid": 9, "uid": -1, "gb": 4.0, "name": "java"}]


def procs(*rows):
    return {r.pid: r for r in rows}


def daemon(pid, command=GRADLE, cpu=100.0, ppid=1):
    return stall.Proc(pid, ppid, 3600, cpu, "S", command)


class Notes:
    def __init__(self):
        self.sent = []

    def __call__(self, title, message):
        self.sent.append((title, message))


def run(state, table, metrics, notes, building=lambda pid: False, now=1000.0, **settings):
    return mp.tick(settings, state, table, metrics, top_of=lambda n: TOP[:n], notify=notes,
                   gradle_building=building, now=now)


class LevelTest(unittest.TestCase):
    def test_levels(self):
        s = mp._settings({})
        self.assertEqual(mp.level_of(NORMAL, s), "normal")
        self.assertEqual(mp.level_of({**NORMAL, "kernel": 2}, s), "warn")
        self.assertEqual(mp.level_of({**NORMAL, "free_percent": 15}, s), "warn")
        self.assertEqual(mp.level_of({**NORMAL, "swap_gb": 33}, s), "critical")
        self.assertEqual(mp.level_of({**NORMAL, "kernel": 4}, s), "critical")
        self.assertEqual(mp.level_of({**NORMAL, "swap_gb": 33}, mp._settings({"critical": {"swap-gb": 64}})),
                         "warn")

    def test_read_metrics(self):
        values = {"vm.swapusage": "total = 36864.00M  used = 35317.56M  free = 1546.44M  (encrypted)",
                  "kern.memorystatus_vm_pressure_level": "2", "kern.memorystatus_level": "39"}
        self.assertEqual(mp.read_metrics(values.get), {"kernel": 2, "free_percent": 39, "swap_gb": 34.5})


class TickTest(unittest.TestCase):
    def test_pressure_is_confirmed_then_idle_gradle_daemon_is_killed_and_notified_once(self):
        state, notes = {}, Notes()
        table = procs(daemon(10))
        first = run(state, table, PRESSURE, notes)
        self.assertEqual((first["targets"], notes.sent), ([], []))
        second = run(state, table, PRESSURE, notes, now=1060)
        self.assertEqual([t["pid"] for t in second["targets"]], [10])
        self.assertEqual(len(notes.sent), 1)
        self.assertIn("fseventsd 38G", notes.sent[0][1])
        self.assertIn("sudo", notes.sent[0][1])
        run(state, table, PRESSURE, notes, now=1120)
        self.assertEqual(len(notes.sent), 1)
        run(state, table, PRESSURE, notes, now=1060 + 3600)
        self.assertEqual(len(notes.sent), 2)

    def test_escalation_notifies_again(self):
        state, notes = {}, Notes()
        run(state, {}, PRESSURE | {"swap_gb": 20}, notes)
        run(state, {}, PRESSURE | {"swap_gb": 20}, notes, now=1060)
        run(state, {}, PRESSURE, notes, now=1120)
        run(state, {}, PRESSURE, notes, now=1180)
        self.assertEqual([t for t, _ in notes.sent], ["psk: memory pressure", "psk: memory critical"])

    def test_building_daemon_and_build_tree_are_kept(self):
        state, notes = {}, Notes()
        table = procs(daemon(10), daemon(20, ppid=30),
                      stall.Proc(30, 1, 60, 1.0, "S", "java org.gradle.wrapper.GradleWrapperMain test"))
        for now in (1000, 1060, 1120):
            result = run(state, table, PRESSURE, notes, building=lambda pid: pid == 10, now=now)
        self.assertEqual(result["targets"], [])

    def test_kotlin_daemon_needs_two_quiet_ticks(self):
        state, notes = {}, Notes()
        cpu = iter([100.0, 140.0, 141.0, 142.0])
        results = [run(state, procs(daemon(40, KOTLIN, next(cpu))), PRESSURE, notes, now=1000 + 60 * i)
                   for i in range(4)]
        self.assertEqual([[t["pid"] for t in r["targets"]] for r in results], [[], [], [], [40]])

    def test_notify_action_kills_nothing(self):
        state, notes = {}, Notes()
        for now in (1000, 1060):
            result = run(state, procs(daemon(10)), PRESSURE, notes, now=now, action="notify")
        self.assertEqual(result["targets"], [])
        self.assertEqual(len(notes.sent), 1)

    def test_recovery_is_notified_once(self):
        state, notes = {}, Notes()
        run(state, {}, PRESSURE, notes)
        run(state, {}, PRESSURE, notes, now=1060)
        recovered = run(state, {}, NORMAL, notes, now=1120)
        run(state, {}, NORMAL, notes, now=1180)
        self.assertEqual([t for t, _ in notes.sent], ["psk: memory critical", "psk: memory recovered"])
        self.assertEqual(recovered["notices"][0]["kind"], "memory-recovered")

    def test_normal_memory_does_nothing(self):
        state, notes = {}, Notes()
        for now in (1000, 1060, 1120):
            result = run(state, procs(daemon(10)), NORMAL, notes, now=now)
        self.assertEqual((result, notes.sent), ({"targets": [], "notices": []}, []))
        self.assertEqual(state["level"], "normal")


class ReadOnlyIdleTrackerTest(unittest.TestCase):
    def test_manual_run_does_not_reset_daemon_idle_state(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "idle.json"
            proc = ProcessInfo(user="t", pid=10, ppid="1", cpu=0.0, mem=0, stat="S", start="", uptime="",
                               command=GRADLE, name="java", type="java", etime_seconds=7200,
                               cpu_time_seconds=100.0)
            IdleTracker(str(path), clock=lambda: 1000.0).annotate([proc])
            before = path.read_text()
            proc.cpu_time_seconds = 105.0
            IdleTracker(str(path), clock=lambda: 1030.0, persist=False).annotate([proc])
            self.assertEqual(path.read_text(), before)


if __name__ == "__main__":
    unittest.main()
