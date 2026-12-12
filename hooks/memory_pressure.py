"""psk hook: system memory pressure.

tick: reads the kernel pressure level, free memory and swap; records them in memory-pressure.json and
the audit log. A warn/critical level held for `confirm-ticks` ticks raises a macOS notification with the
largest processes, and with `action: kill` (default) returns Gradle daemons not running a build and
Kotlin compile daemons not compiling, seen that way on two ticks in a row. Recovery is notified once.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT))
from gradle_lock_stall import Proc, _load, _save, snapshot  # noqa: E402
from src.process_killer import gradle_build  # noqa: E402

_STATE_FILE = "memory-pressure.json"
_LEVELS = {"normal": 0, "warn": 1, "critical": 2}
_GRADLE_DAEMON = "org.gradle.launcher.daemon.bootstrap.gradledaemon"
_KOTLIN_DAEMON = "org.jetbrains.kotlin.daemon.kotlincompiledaemon"
_GRADLE_CLIENTS = ("org.gradle.wrapper.gradlewrappermain", "org.gradle.launcher.gradlemain", "gradle-cli-main")
_MEM = re.compile(r"^([\d.]+)([BKMGT]?)")
_UNIT = {"": 1, "B": 1, "K": 1 << 10, "M": 1 << 20, "G": 1 << 30, "T": 1 << 40}

DEFAULTS = {
    "action": "kill",
    "confirm-ticks": 2,
    "notify-macos": True,
    "renotify-minutes": 60,
    "top": 5,
    "warn": {"free-percent": 20, "swap-gb": 16},
    "critical": {"free-percent": 10, "swap-gb": 32},
    "kotlin-active-cpu-seconds": 5,
}


def _settings(raw: dict) -> dict:
    merged = {**DEFAULTS, **raw}
    for key in ("warn", "critical"):
        merged[key] = {**DEFAULTS[key], **raw.get(key, {})}
    return merged


def _sysctl(name: str) -> str:
    return subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, timeout=10).stdout.strip()


def read_metrics(sysctl: Callable[[str], str] = _sysctl) -> dict:
    swap = sysctl("vm.swapusage")
    used = re.search(r"used = ([\d.]+)M", swap)
    return {
        "kernel": int(sysctl("kern.memorystatus_vm_pressure_level") or 1),
        "free_percent": int(sysctl("kern.memorystatus_level") or 100),
        "swap_gb": round(float(used.group(1)) / 1024, 1) if used else 0.0,
    }


def level_of(metrics: dict, settings: dict) -> str:
    def over(limits: dict) -> bool:
        return metrics["free_percent"] <= limits["free-percent"] or metrics["swap_gb"] >= limits["swap-gb"]

    if metrics["kernel"] >= 4 or over(settings["critical"]):
        return "critical"
    if metrics["kernel"] >= 2 or over(settings["warn"]):
        return "warn"
    return "normal"


def _bytes(value: str) -> int:
    match = _MEM.match(value)
    return int(float(match.group(1)) * _UNIT[match.group(2)]) if match else 0


def top_processes(limit: int) -> List[dict]:
    """Largest by footprint (compressed pages included); top also sees root processes."""
    out = subprocess.run(["top", "-l", "1", "-o", "mem", "-n", str(limit), "-stats", "pid,uid,mem,command"],
                         capture_output=True, text=True, timeout=30).stdout
    rows, started = [], False
    for line in out.splitlines():
        if line.startswith("PID"):
            started = True
            continue
        fields = line.split(None, 3)
        if started and len(fields) == 4 and fields[0].isdigit():
            rows.append({"pid": int(fields[0]), "uid": int(fields[1]), "gb": round(_bytes(fields[2]) / (1 << 30), 1),
                         "name": fields[3].strip()})
    return rows[:limit]


def _in_build_tree(pid: int, procs: Dict[int, Proc]) -> bool:
    seen = set()
    while pid in procs and pid not in seen:
        seen.add(pid)
        command = procs[pid].command.lower()
        if "bootrun" in command or any(marker in command for marker in _GRADLE_CLIENTS):
            return True
        pid = procs[pid].ppid
    return False


def _gradle_building(pid: int) -> bool:
    log = gradle_build.daemon_log(pid)
    return log is None or gradle_build.current_build(log) is not None or bool(gradle_build.app_children(pid))


def idle_daemons(procs: Dict[int, Proc], previous: dict, settings: dict,
                 gradle_building: Callable[[int], bool] = _gradle_building) -> Dict[str, dict]:
    """{pid: {start, cpu, idle}} for Gradle/Kotlin daemon JVMs; idle means not working on this tick."""
    now = time.time()
    current = {}
    for proc in procs.values():
        command = proc.command.lower()
        kotlin = _KOTLIN_DAEMON in command
        if not (kotlin or _GRADLE_DAEMON in command) or _in_build_tree(proc.pid, procs):
            continue
        start = round(now - proc.etime)
        prev = previous.get(str(proc.pid))
        same = prev is not None and abs(prev["start"] - start) <= 5
        if kotlin:
            idle = same and proc.cpu - prev["cpu"] < settings["kotlin-active-cpu-seconds"]
        else:
            idle = not gradle_building(proc.pid)
        current[str(proc.pid)] = {"start": start, "cpu": proc.cpu, "idle": idle,
                                  "streak": (prev["streak"] + 1 if same and idle else int(idle))}
    return current


def _gb(rows: List[dict]) -> str:
    return ", ".join(f"{row['name']} {row['gb']:g}G" for row in rows)


def _notify_macos(title: str, message: str) -> None:
    script = f"display notification {json.dumps(message)} with title {json.dumps(title)}"
    try:
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


def tick(raw_settings: dict, state: dict, procs: Dict[int, Proc], metrics: dict,
         top_of: Callable[[int], List[dict]] = top_processes, notify=_notify_macos,
         gradle_building: Callable[[int], bool] = _gradle_building, now: Optional[float] = None) -> dict:
    settings = _settings(raw_settings)
    now = time.time() if now is None else now
    level = level_of(metrics, settings)
    previous_level = state.get("level", "normal")
    streak = state.get("streak", 0) + 1 if level != "normal" and level == previous_level else int(level != "normal")
    confirmed = level != "normal" and streak >= settings["confirm-ticks"]
    daemons = idle_daemons(procs, state.get("daemons", {}), settings, gradle_building)
    was_alerted = state.get("alerted")
    targets, notices = [], []
    top = top_of(settings["top"]) if confirmed else []

    if confirmed:
        if settings["action"] == "kill":
            targets = [{"pid": int(pid), "reason": f"memory {level}: idle "
                        + ("kotlin compile daemon" if _KOTLIN_DAEMON in procs[int(pid)].command.lower()
                           else "gradle daemon (no build)")}
                       for pid, entry in daemons.items() if entry["streak"] >= 2 and int(pid) in procs]
        escalated = _LEVELS[level] > _LEVELS.get(was_alerted or "normal", 0)
        due = now - state.get("notified_at", 0) >= settings["renotify-minutes"] * 60
        if escalated or due:
            state["notified_at"] = now
            system = [row for row in top if row["uid"] != os.getuid()]
            message = (f"free {metrics['free_percent']}% · swap {metrics['swap_gb']:g}G · "
                       f"top processes: {_gb(top)}")
            if targets:
                message += f" — cleaned up {len(targets)} idle Gradle/Kotlin daemons"
            if system:
                message += f" — system processes ({_gb(system[:2])}) can only be restarted with sudo"
            notices.append({"kind": "memory-pressure", "level": level, **metrics, "top": _gb(top),
                            "targets": [t["pid"] for t in targets], "action": settings["action"]})
            if settings["notify-macos"]:
                notify(f"psk: memory {'critical' if level == 'critical' else 'pressure'}", message)
        state["alerted"] = level if escalated or not was_alerted else was_alerted
    elif was_alerted and level == "normal":
        notices.append({"kind": "memory-recovered", **metrics})
        if settings["notify-macos"]:
            notify("psk: memory recovered", f"free {metrics['free_percent']}% · swap {metrics['swap_gb']:g}G")
        state.pop("alerted", None)
        state.pop("notified_at", None)

    state.update({"level": level, "streak": streak, "metrics": metrics, "checked_at": now,
                  "daemons": daemons, **({"top": top} if top else {})})
    return {"targets": targets, "notices": notices}


def main() -> int:
    payload = json.load(sys.stdin)
    if payload.get("event") != "tick":
        json.dump({"targets": []}, sys.stdout)
        return 0
    path = Path(os.path.expanduser(payload.get("state_dir") or "~/.local/state/psk")) / _STATE_FILE
    state = _load(path)
    result = tick(payload.get("settings", {}), state, snapshot(), read_metrics())
    _save(path, state)
    json.dump(result, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
