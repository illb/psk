"""Pick out process trees whose owning session has ended.

Same idea as tail orphans (`tail_output.py`), but it looks at different things. Three checks are used here.

- **Walk up to the root**: the supervisor (PPID 1) revives its children, so looking at children alone is not enough.
- **In use**: a tree with an established connection on its ports is kept.
- **Hanging off a live server**: a browser held by a reuse server is kept.
"""

from __future__ import annotations

import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional, Set, Tuple

_PORT = re.compile(r"\b(\d{4,5}):\d{4,5}\b")


def _ps() -> Dict[int, Tuple[int, str]]:
    out = subprocess.run(["ps", "-axwwo", "pid=,ppid=,command="],
                         capture_output=True, text=True, errors="replace").stdout
    table: Dict[int, Tuple[int, str]] = {}
    for line in out.splitlines():
        m = re.match(r"\s*(\d+)\s+(\d+)\s+(.*)", line)
        if m:
            table[int(m.group(1))] = (int(m.group(2)), m.group(3))
    return table


@lru_cache(maxsize=1)
def _cached_ps(token: int) -> Dict[int, Tuple[int, str]]:
    """Call ps only once per cycle. token is a value that changes every cycle."""
    return _ps()


def snapshot(token: int = 0) -> Dict[int, Tuple[int, str]]:
    return _cached_ps(token)


def ancestors(pid: int, table: Dict[int, Tuple[int, str]]) -> List[int]:
    """From the process itself up to just below PPID 1. Stops at a cycle."""
    chain, seen = [], set()
    while pid in table and pid not in seen:
        seen.add(pid)
        chain.append(pid)
        parent = table[pid][0]
        if parent <= 1:
            break
        pid = parent
    return chain


def orphan_root(pid: int, table: Dict[int, Tuple[int, str]], pattern: re.Pattern) -> Optional[int]:
    """Root of the ownerless tree this process belongs to. The root must be PPID 1 and match pattern."""
    chain = ancestors(pid, table)
    if not chain:
        return None
    root = chain[-1]
    entry = table.get(root)
    if entry is None or entry[0] > 1:
        return None
    return root if pattern.search(entry[1]) else None


def ports_of(command: str) -> Set[str]:
    return set(_PORT.findall(command))


def busy_ports(ports: Set[str]) -> Set[str]:
    """Ports with an established connection. If there is any, the tree is in use and must be kept."""
    if not ports:
        return set()
    out = subprocess.run(["netstat", "-an", "-p", "tcp"],
                         capture_output=True, text=True, errors="replace").stdout
    return {p for p in ports if re.search(rf"\.{p}\s+\S+\s+ESTABLISHED", out)}


def _tmux_sockets() -> List[str]:
    folder = Path(os.environ.get("TMUX_TMPDIR") or "/tmp") / f"tmux-{os.getuid()}"
    try:
        return [str(p) for p in folder.iterdir() if p.is_socket()]
    except OSError:
        return []


def _tmux_answers(*where: str) -> Optional[Dict[str, int]]:
    """{session name: server pid} for that server. None if it does not answer."""
    try:
        out = subprocess.run(["tmux", *where, "list-sessions", "-F", "#{pid} #{session_name}"],
                             capture_output=True, text=True, errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    rows = [line.split(" ", 1) for line in out.stdout.splitlines() if line.strip()]
    if out.returncode != 0 or not rows or any(len(r) != 2 or not r[0].isdigit() for r in rows):
        return None
    return {name: int(pid) for pid, name in rows}


@lru_cache(maxsize=1)
def _cached_tmux(token: int) -> Optional[Tuple[FrozenSet[int], FrozenSet[str]]]:
    main = _tmux_answers()
    if main is None:
        return None
    others = [found for sock in _tmux_sockets() if (found := _tmux_answers("-S", sock))]
    return (frozenset(pid for found in (main, *others) for pid in found.values()),
            frozenset(name for found in (main, *others) for name in found))


def live_tmux(token: int = 0) -> Optional[Tuple[FrozenSet[int], FrozenSet[str]]]:
    """(pids, session names) of tmux servers that answer. None if the default server cannot be read — we do not know what is alive."""
    return _cached_tmux(token)


def served_by(name: str, pid: int, table: Dict[int, Tuple[int, str]]) -> bool:
    """True if a live process named name is an ancestor of this process — that server is using it."""
    return any(name in table.get(p, (0, ""))[1] for p in ancestors(pid, table)[1:])
