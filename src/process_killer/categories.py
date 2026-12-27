#!/usr/bin/env python3
"""
Kill category definitions.

Each category bundles a human label with a predicate that decides whether a
given process belongs to it. The `kill` command matches processes against the
selected categories and terminates the union.

Strategies:
- "terminate": signal the matched pid directly (SIGTERM -> SIGKILL).
- "reap_parent": the matched pid is a zombie and cannot be signalled; nudge its
  parent with SIGCHLD so the parent reaps it.
"""
from dataclasses import dataclass
import re
import shlex
import time
from typing import Callable, List, Optional

from .claude_sessions import live_claude_session_ids
from .footprint import footprint_kb
from .gradle_build import app_children, current_build, daemon_log, workers_busy
from . import orphan_trees
from .models import ProcessInfo
from .tail_output import disconnected_tail_identity

# Command substrings that identify a language server process (case-insensitive).
_LSP_MARKERS = (
    "language_servers",          # serena: ~/.serena/language_servers/...
    "language-server",           # typescript-language-server, etc.
    "languageserver",            # KotlinLanguageServer
    "langserver",                # pyright-langserver
    "rust-analyzer",
    "gopls",
    "jdtls",
    "pylsp",
    "pyright",
)

# Java main classes that identify Gradle / Kotlin daemon processes.
_KOTLIN_DAEMON_MARKER = "org.jetbrains.kotlin.daemon.kotlincompiledaemon"
_GRADLE_DAEMON_MARKERS = (
    "org.gradle.launcher.daemon.bootstrap.gradledaemon",
    _KOTLIN_DAEMON_MARKER,
)

# CPU% below this counts as "idle" for daemon categories.
_IDLE_CPU = 1.0

# gradle-idle: no build-level CPU use observed for this long (see idle_tracker).
GRADLE_IDLE_SECONDS = 3600

# gradle-stuck: a build running this long, or this long after the daemon ran out of memory, will not finish
# and keeps holding build locks (~/.gradle/shared-tree-lock) other builds wait on.
GRADLE_BUILD_MAX_SECONDS = 3600
GRADLE_EXHAUSTED_BUILD_SECONDS = 1800

# kotlin-idle: the Kotlin Gradle plugin starts a fresh compile daemon on demand.
KOTLIN_IDLE_SECONDS = 1800

# Serena restarts its language server on the next tool call, so an oversized idle one is restarted.
_SERENA_LS_MARKER = "/.serena/language_servers/"
LSP_OVERSIZE_KB = 3 * 1024 * 1024
LSP_OVERSIZE_IDLE_SECONDS = 1800

# A codex/claude process is only a cleanup target if orphaned (PPID 1) or this
# old — never a recent, actively-driven session.
STALE_SECONDS = 3 * 86400  # 3 days

# Command substrings that identify an OpenAI Codex CLI process.
_CODEX_MARKERS = (
    "@openai/codex",
    "codex-darwin",
    "/bin/codex",
    "codex resume",
    "codex.app",
)

# Codex app-server is a long-lived service: a leak only when orphaned with no live children.
_CODEX_APP_SERVER_MARKER = "codex app-server"

# A Claude session's scratchpad path in the command line names the session that started it.
_SCRATCHPAD_RE = re.compile(
    r"/tmp/claude-\d+/[^/\s]+/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/scratchpad/"
)
SCRATCHPAD_ORPHAN_IDLE_SECONDS = 3600


def _is_zombie(proc: ProcessInfo) -> bool:
    return "Z" in (proc.stat or "")


def _is_orphan_or_stale(proc: ProcessInfo) -> bool:
    return proc.ppid == "1" or proc.etime_seconds >= STALE_SECONDS


def _is_codex_app_server(proc: ProcessInfo) -> bool:
    return _CODEX_APP_SERVER_MARKER in (proc.command or "").lower()


def _orphan_or_stale_reason(proc: ProcessInfo) -> str:
    if _is_codex_app_server(proc):
        return "orphaned app-server: PPID 1; no live children"
    reasons = []
    if proc.ppid == "1":
        reasons.append("orphaned: PPID 1")
    if proc.etime_seconds >= STALE_SECONDS:
        reasons.append("stale: >= 3 days")
    return "; ".join(reasons)


def _is_codex_leak(proc: ProcessInfo) -> bool:
    if _is_zombie(proc):
        return False
    command = (proc.command or "").lower()
    if not any(marker in command for marker in _CODEX_MARKERS):
        return False
    if _is_codex_app_server(proc):
        return proc.ppid == "1" and proc.live_children == 0
    return _is_orphan_or_stale(proc)


def _is_claude_leak(proc: ProcessInfo) -> bool:
    if _is_zombie(proc):
        return False
    # Match the claude CLI by executable name, not by any path that merely
    # contains "claude" (e.g. ~/.claude/skills/...): check the command's first
    # token basename, plus the explicit "claude-code" marker.
    command = (proc.command or "").lower()
    first = command.split()[0] if command.split() else ""
    base = first.rsplit("/", 1)[-1]
    is_claude_cli = base == "claude" or base.startswith("claude ") or "claude-code" in command
    if not is_claude_cli:
        return False
    return _is_orphan_or_stale(proc)


def _is_orphan_lsp(proc: ProcessInfo) -> bool:
    if _is_zombie(proc):
        return False
    if proc.ppid != "1":
        return False
    command = (proc.command or "").lower()
    return any(marker in command for marker in _LSP_MARKERS)


def _tail_follows(command: str) -> bool:
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    if not tokens or tokens[0].rsplit("/", 1)[-1] != "tail":
        return False

    following = False
    args = iter(tokens[1:])
    for token in args:
        # ps command strings may lose argument boundaries. Never scan filenames
        # for options; ambiguous or unsupported syntax stays out of the targets.
        if token == "--" or token == "-" or not token.startswith("-"):
            break
        if token in {"--follow", "--follow=name", "--follow=descriptor"}:
            following = True
        elif token in {"--quiet", "--silent", "--verbose", "--retry"}:
            continue
        elif token in {"--lines", "--bytes"}:
            if not next(args, "").lstrip("+-").isdigit():
                return False
        elif token.startswith(("--lines=", "--bytes=")):
            if not token.partition("=")[2].lstrip("+-").isdigit():
                return False
        elif token.startswith("--"):
            return False
        else:
            for index, flag in enumerate(token[1:], start=1):
                if flag in "fF":
                    following = True
                elif flag in "qv":
                    continue
                elif flag in "ncb":
                    count = token[index + 1:] or next(args, "")
                    if not count.lstrip("+-").isdigit():
                        return False
                    break
                else:
                    return False
    return following


def _is_orphan_tail(proc: ProcessInfo) -> bool:
    if _is_zombie(proc):
        return False
    if proc.ppid != "1":
        return False
    if not _tail_follows(proc.command or ""):
        return False
    identity = disconnected_tail_identity(proc.pid)
    if identity is None:
        return False
    if proc.tail_identity is not None and proc.tail_identity != identity:
        return False
    proc.tail_identity = identity
    return True


def _cycle_token() -> int:
    """A value that changes every cycle — so ps is called only once per cycle (30-second buckets)."""
    return int(time.time() // 30)


_PORTFORWARD = re.compile(r"port-forward")
_TMUX_NEW = re.compile(r"\btmux\b.*\bnew-session\b")
# The desktop app (ego lite) and tests share one binary, so app helpers are left out — only headless ones are picked.
_BROWSER = re.compile(r"chrome-headless-shell|playwright.*headless")
_BROWSER_SERVER = "browser-reuse-server"


def _orphan_tree_member(proc: ProcessInfo, pattern: re.Pattern) -> bool:
    """The supervisor revives its children, so take the whole tree — only when the root is PPID 1 and matches pattern."""
    table = orphan_trees.snapshot(_cycle_token())
    return orphan_trees.orphan_root(proc.pid, table, pattern) is not None


def _is_orphan_portforward(proc: ProcessInfo) -> bool:
    if _is_zombie(proc) or proc.etime_seconds < 86400:
        return False
    if not _orphan_tree_member(proc, _PORTFORWARD):
        return False
    table = orphan_trees.snapshot(_cycle_token())
    root = orphan_trees.orphan_root(proc.pid, table, _PORTFORWARD)
    ports = orphan_trees.ports_of(table.get(root, (0, ""))[1]) | orphan_trees.ports_of(proc.command or "")
    return not orphan_trees.busy_ports(ports)


def _is_tmux_leftover(proc: ProcessInfo) -> bool:
    if _is_zombie(proc) or proc.ppid != "1" or proc.etime_seconds < 86400:
        return False
    if not _TMUX_NEW.search(proc.command or ""):
        return False
    named = re.search(r"-s\s+(\S+)", proc.command or "")
    live = orphan_trees.live_tmux(_cycle_token())
    if not named or live is None:
        return False
    # The server's command line keeps the name of its first session. That session may close while the server holds others.
    servers, sessions = live
    return proc.pid not in servers and named.group(1) not in sessions


def _is_orphan_browser(proc: ProcessInfo) -> bool:
    if _is_zombie(proc) or proc.etime_seconds < 1800:
        return False
    if not _BROWSER.search(proc.command or ""):
        return False
    table = orphan_trees.snapshot(_cycle_token())
    if orphan_trees.served_by(_BROWSER_SERVER, proc.pid, table):
        return False          # a live reuse server still holds it, so a test is using it
    # The tree root must be a browser too. If the root is an app or a shell, that app is using it.
    return orphan_trees.orphan_root(proc.pid, table, _BROWSER) is not None


def is_gradle_daemon_jvm(proc: ProcessInfo) -> bool:
    if _is_zombie(proc):
        return False
    command = (proc.command or "").lower()
    first = command.split()[0] if command.split() else ""
    base = first.rsplit("/", 1)[-1]
    if base not in {"java", "java.exe"}:
        return False
    return any(marker in command for marker in _GRADLE_DAEMON_MARKERS)


def is_kotlin_daemon_jvm(proc: ProcessInfo) -> bool:
    return is_gradle_daemon_jvm(proc) and _KOTLIN_DAEMON_MARKER in (proc.command or "").lower()


def _is_idle_gradle(proc: ProcessInfo) -> bool:
    return proc.cpu < _IDLE_CPU and is_gradle_daemon_jvm(proc)


def is_serena_language_server(proc: ProcessInfo) -> bool:
    return not _is_zombie(proc) and _SERENA_LS_MARKER in (proc.command or "").lower()


def _is_oversize_serena_lsp(proc: ProcessInfo) -> bool:
    if proc.ppid == "1" or proc.cpu >= _IDLE_CPU or not is_serena_language_server(proc):
        return False
    if proc.idle_seconds is None or proc.idle_seconds < LSP_OVERSIZE_IDLE_SECONDS:
        return False
    proc.footprint_kb = footprint_kb(proc.pid)
    return proc.footprint_kb is not None and proc.footprint_kb >= LSP_OVERSIZE_KB


def _oversize_reason(proc: ProcessInfo) -> str:
    return (f"footprint {(proc.footprint_kb or 0) / 1048576:.1f}G >= "
            f"{LSP_OVERSIZE_KB / 1048576:g}G; idle {(proc.idle_seconds or 0) // 60}m")


def scratchpad_session_id(proc: ProcessInfo) -> Optional[str]:
    match = _SCRATCHPAD_RE.search(proc.command or "")
    return match.group(1) if match else None


def is_scratchpad_process(proc: ProcessInfo) -> bool:
    return not _is_zombie(proc) and scratchpad_session_id(proc) is not None


def _is_scratchpad_orphan(proc: ProcessInfo) -> bool:
    if proc.ppid != "1" or proc.cpu >= _IDLE_CPU or not is_scratchpad_process(proc):
        return False
    if proc.idle_seconds is None or proc.idle_seconds < SCRATCHPAD_ORPHAN_IDLE_SECONDS:
        return False
    live = live_claude_session_ids()
    return live is not None and scratchpad_session_id(proc) not in live


def _scratchpad_orphan_reason(proc: ProcessInfo) -> str:
    session = (scratchpad_session_id(proc) or "?")[:8]
    return f"PPID 1; session {session} ended; idle {(proc.idle_seconds or 0) // 60}m"


def _is_long_idle_gradle(proc: ProcessInfo) -> bool:
    return (_is_idle_gradle(proc) and proc.idle_seconds is not None
            and proc.idle_seconds >= GRADLE_IDLE_SECONDS)


def _stuck_build_reason(proc: ProcessInfo, now: float) -> Optional[str]:
    if not is_gradle_daemon_jvm(proc) or is_kotlin_daemon_jvm(proc):
        return None
    log = daemon_log(proc.pid)
    build = current_build(log) if log is not None else None
    # A log left by an earlier process with the same pid starts before this one.
    if build is None or build.started < now - proc.etime_seconds - 60:
        return None
    running = int(now - build.started)
    if build.exhausted and running >= GRADLE_EXHAUSTED_BUILD_SECONDS:
        return f"build {running // 60}m, daemon out of JVM {build.exhausted}"
    if running >= GRADLE_BUILD_MAX_SECONDS and not app_children(proc.pid) and not workers_busy(proc.pid):
        return f"build running {running // 3600}h {running % 3600 // 60}m"
    return None


def _is_stuck_gradle_build(proc: ProcessInfo) -> bool:
    proc.stuck_build = _stuck_build_reason(proc, time.time())
    return proc.stuck_build is not None


def _is_idle_kotlin_daemon(proc: ProcessInfo) -> bool:
    return (proc.cpu < _IDLE_CPU and is_kotlin_daemon_jvm(proc) and proc.idle_seconds is not None
            and proc.idle_seconds >= KOTLIN_IDLE_SECONDS)


@dataclass(frozen=True)
class KillCategory:
    """A selectable group of processes to terminate."""
    key: str
    label: str
    description: str
    strategy: str                         # "terminate" | "reap_parent"
    matcher: Callable[[ProcessInfo], bool]
    reason: Optional[Callable[[ProcessInfo], str]] = None


CATEGORIES: List[KillCategory] = [
    KillCategory(
        key="zombie",
        label="Zombie processes",
        description="Defunct processes (stat Z). Cannot be killed directly; "
                    "their parent is nudged (SIGCHLD) to reap them.",
        strategy="reap_parent",
        matcher=_is_zombie,
    ),
    KillCategory(
        key="lsp",
        label="Orphaned language servers (PPID 1)",
        description="Leaked LSP processes (serena / pyright / typescript / kotlin ...) "
                    "reparented to launchd after their session died.",
        strategy="terminate",
        matcher=_is_orphan_lsp,
    ),
    KillCategory(
        key="orphan-tail",
        label="Disconnected orphaned log followers",
        description="PPID 1 tail followers with a kernel-verified disconnected "
                    "stdout pipe. Live readers and unverified outputs are protected.",
        strategy="terminate",
        matcher=_is_orphan_tail,
        reason=lambda proc: "PPID 1; stdout pipe has no peer and is at EOF",
    ),
    KillCategory(
        key="portforward-orphan",
        label="Orphaned k8s port-forwards",
        description="Whole trees whose supervisor is PPID 1, older than a day, with no established "
                    "connection on the ports they expose. The tree is taken together because the "
                    "supervisor restarts a child that is killed alone.",
        strategy="terminate",
        matcher=_is_orphan_portforward,
        reason=lambda proc: "PPID 1 tree; 1d+; no established connection on its ports",
    ),
    KillCategory(
        key="tmux-leftover",
        label="tmux starters whose session is gone",
        description="PPID 1 `tmux new-session -s NAME` older than a day whose NAME is not in "
                    "`tmux list-sessions`. A server that still answers is never matched.",
        strategy="terminate",
        matcher=_is_tmux_leftover,
        reason=lambda proc: "PPID 1; 1d+; its -s session is not listed",
    ),
    KillCategory(
        key="browser-orphan",
        label="Orphaned headless browser test processes",
        description="chrome-headless-shell / ego helpers whose tree root is PPID 1 and that no live "
                    "browser-reuse-server holds, idle-safe at 30m+. Running tests keep their server, "
                    "so their browsers are protected.",
        strategy="terminate",
        matcher=_is_orphan_browser,
        reason=lambda proc: "tree root is PPID 1; no live browser-reuse-server above it",
    ),
    KillCategory(
        key="lsp-oversize",
        label="Oversized idle serena language servers",
        description="Serena-managed language servers (parent alive) at 3GB+ footprint and idle "
                    "30m+. Serena starts a fresh one on its next tool call.",
        strategy="terminate",
        matcher=_is_oversize_serena_lsp,
        reason=_oversize_reason,
    ),
    KillCategory(
        key="gradle",
        label="Idle Gradle/Kotlin daemons",
        description="Gradle / Kotlin daemon JVMs sitting idle (CPU < 1%). "
                    "Manual cleanup only because active builds can briefly look idle.",
        strategy="terminate",
        matcher=_is_idle_gradle,
    ),
    KillCategory(
        key="gradle-idle",
        label="Long-idle Gradle/Kotlin daemons",
        description="Gradle / Kotlin daemon JVMs with no build-level CPU use for 1h+, "
                    "tracked across cycles. Active build trees are protected.",
        strategy="terminate",
        matcher=_is_long_idle_gradle,
        reason=lambda proc: f"no build CPU for {(proc.idle_seconds or 0) // 60}m",
    ),
    KillCategory(
        key="gradle-stuck",
        label="Stuck Gradle builds",
        description="Gradle daemons whose current build (from the daemon log) has run 1h+ with no app "
                    "child (bootRun) and no busy worker JVM (tests), or 30m+ after the daemon ran out of "
                    "heap/Metaspace.",
        strategy="terminate",
        matcher=_is_stuck_gradle_build,
        reason=lambda proc: proc.stuck_build or "stuck build",
    ),
    KillCategory(
        key="kotlin-idle",
        label="Idle Kotlin compile daemons",
        description="Kotlin compile daemon JVMs with no compile CPU use for 30m+, tracked across "
                    "cycles. The Kotlin Gradle plugin starts a fresh one on the next compile.",
        strategy="terminate",
        matcher=_is_idle_kotlin_daemon,
        reason=lambda proc: f"no compile CPU for {(proc.idle_seconds or 0) // 60}m",
    ),
    KillCategory(
        key="scratchpad-orphan",
        label="Orphaned Claude scratchpad processes",
        description="PPID 1 processes running from a Claude session scratchpad whose session is no "
                    "longer running (~/.claude/sessions), idle 1h+ across cycles.",
        strategy="terminate",
        matcher=_is_scratchpad_orphan,
        reason=_scratchpad_orphan_reason,
    ),
    KillCategory(
        key="codex",
        label="Orphaned / stale codex",
        description="OpenAI Codex CLI processes that are orphaned (PPID 1) or "
                    "older than 3 days. Active recent sessions are never matched.",
        strategy="terminate",
        matcher=_is_codex_leak,
        reason=_orphan_or_stale_reason,
    ),
    KillCategory(
        key="claude",
        label="Orphaned / stale claude",
        description="Claude Code CLI processes that are orphaned (PPID 1) or "
                    "older than 3 days. Active recent sessions are never matched.",
        strategy="terminate",
        matcher=_is_claude_leak,
        reason=_orphan_or_stale_reason,
    ),
]

CATEGORY_BY_KEY = {category.key: category for category in CATEGORIES}


def category_keys() -> List[str]:
    return [category.key for category in CATEGORIES]
