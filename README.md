# Process Killer

A clean CLI tool for process management

## Features

- Various sorting options (CPU, memory, uptime, etc.)
- Process search functionality
- Clean interface using rich
- Fast dependency management via uv
- Safe process termination (SIGTERM → SIGKILL)

## Screenshot

![Process Killer Screenshot](docs/psk-screenshot-01.png)

## Installation and Usage

```bash
# Install dependencies
uv sync

# Run method 1: Using script (recommended)
./psk

# Run method 2: Direct execution
uv run psk run

# Show help
./psk --help
```

## Usage

1. Select sorting method
   - General (CPU + Memory)
   - Memory usage
   - CPU usage
   - Uptime (oldest first)
   - Zombie processes
   - Process search

2. Select processes to terminate by number (comma-separated or range, e.g., 1,3,5 or 1-5)
3. Confirm and terminate processes

Apps listed in `~/.config/psk/config.json` (`{"excludes": ["Slack", "Cursor"]}`, path override `PSK_CONFIG`)
are hidden from the selection list. `psk run --excludes "A,B"` replaces that list for one run.

## Bulk kill by category (`psk kill`)

Terminate whole classes of processes at once instead of picking them one by
one. Run `psk kill` with no arguments for an interactive checkbox multi-select,
or pass categories directly for scripted, non-interactive use.

Categories:

- `zombie` — defunct (stat `Z`) processes; their parent is nudged (SIGCHLD) to reap them
- `lsp` — orphaned language servers (PPID 1): leaked serena / pyright / typescript / kotlin LSPs
- `orphan-tail` — `tail -f` / `tail -F` with PPID 1 whose stdout pipe consumer is confirmed gone in the kernel
- `gradle` — idle Gradle / Kotlin daemon JVMs (CPU < 1%); manual cleanup only, because active builds can briefly look idle
- `gradle-idle` — Gradle / Kotlin daemon JVMs with no build-level CPU use for 1h+. Cumulative CPU time is
  compared across runs (`~/.local/state/psk/idle.json`), so a daemon matches only after two observations
  an hour apart; active build trees stay protected
- `gradle-stuck` — Gradle daemons whose current build, read from the daemon's own log
  (`daemon-<pid>.out.log`), has run 1h+ with no app child (bootRun / JavaExec stays protected) and no worker
  JVM (test executor, worker daemon) using 1s+ CPU over a 10s sample, or 30m+
  after the daemon reported running out of heap/Metaspace. Such builds never finish and hold build locks
- `kotlin-idle` — Kotlin compile daemon JVMs with no compile CPU use for 30m+ (same cross-run tracking; idle
  housekeeping under 30 cpu-s/hour does not count as use). The Kotlin Gradle plugin starts a fresh one on the next compile
- `scratchpad-orphan` — PPID 1 processes whose command runs from a Claude session scratchpad
  (`/tmp/claude-<uid>/<project>/<session-id>/scratchpad/`) after that session stopped running
  (checked against `~/.claude/sessions/<pid>.json` pid + start time), idle 1h+ across runs
- `lsp-oversize` — serena-managed language servers (`~/.serena/language_servers/`, parent alive) at 3GB+
  macOS footprint and idle 30m+ across runs. Serena starts a fresh one on its next tool call
- `codex` — OpenAI Codex CLI processes that are orphaned (PPID 1) or ≥ 3 days old. `codex app-server`
  (daemon supervisor / server) is a long-lived service: only an orphaned one with no live children matches
- `claude` — Claude Code CLI processes that are orphaned (PPID 1) or ≥ 3 days old

`codex` / `claude` never match a recent, actively-driven session — only leaks
and long-stale processes.

```bash
psk kill                      # interactive: check categories, confirm
psk kill --list               # show categories and current match counts
psk kill -c lsp,gradle        # non-interactive, still confirms
psk kill -c lsp,zombie -y     # non-interactive, no prompt
psk kill -c gradle --dry-run  # preview only, kill nothing
psk kill -c codex,claude      # orphaned/stale only — review, then confirm
psk stale-ai                  # same codex/claude stale scan, with reasons
psk stale-ai --dry-run        # preview clearly stale AI processes only
```

Termination is SIGTERM first, then SIGKILL for survivors. The running process
and its ancestors are always excluded, so `kill` can never terminate itself.

`psk stale-ai` is the preferred command for Codex/Claude cleanup. It only
matches processes with known Codex/Claude command markers that are orphaned
(`PPID 1`) or at least 3 days old, prints the reason for each match, and asks
before termination unless `--yes` is explicitly passed.

## Cleanup daemon (`psk daemon`)

Run a periodic background cleanup so leaks never accumulate. Installed as a
macOS LaunchAgent (`$PSK_LABEL` (e.g. `com.example.psk-daemon`)), it runs
`zombie,lsp,lsp-oversize,orphan-tail,gradle-idle,gradle-stuck,kotlin-idle,scratchpad-orphan` every 30 minutes and at login/boot. The snapshot-based
`gradle`, `codex`, and `claude` are intentionally excluded from daemon termination by default. The
daemon may report clearly stale AI candidates in the log, but cleanup stays
manual via `psk stale-ai` so the user can confirm first.

```bash
# install + load (runs at boot thereafter), and stop + remove:
PSK_LABEL=com.example.psk-daemon ./deploy/install-daemon.sh
PSK_LABEL=com.example.psk-daemon ./deploy/uninstall-daemon.sh

# status and recent cycles:
launchctl list | grep "$PSK_LABEL"
tail -n 20 ~/Library/Logs/psk-daemon.log

# run standalone (no launchd):
psk daemon --once                          # one cycle, then exit
psk daemon --interval 1800 -c zombie,lsp,lsp-oversize,orphan-tail,gradle-idle,gradle-stuck,kotlin-idle,scratchpad-orphan
psk kill -c lsp-oversize --dry-run         # oversized idle serena language servers
psk kill -c gradle-idle --dry-run          # daemons idle 1h+ by cross-run CPU time
psk kill -c gradle-stuck --dry-run         # builds stuck 1h+ or after running out of memory
psk kill -c kotlin-idle --dry-run          # Kotlin compile daemons idle 30m+
psk kill -c scratchpad-orphan --dry-run    # leftovers of ended Claude sessions' scratchpads
psk kill -c orphan-tail --dry-run          # verify disconnected stdout pipes
psk kill -c gradle --dry-run               # inspect idle Gradle/Kotlin daemon candidates manually
psk daemon --no-check-stale-ai             # disable codex/claude stale reporting
```

### Policy hooks (`~/.config/psk/hooks.json`)

Personal policies live outside psk as hook commands. The daemon runs each hook on its own
interval (`event: tick`) and after any kill (`event: post-kill`, with the killed PIDs); a hook
reads a JSON payload on stdin and prints `{"targets": [{"pid": …, "reason": …}]}`. psk refuses
itself and its ancestors, other users' processes and `claude`/`codex`/`tmux`/`launchd`, then
sends SIGTERM → SIGKILL and writes `hook-target`/`signal`/`observed` audit records.
`--hooks ''` disables hooks.

`hooks/gradle_lock_stall.py` frees the shared Gradle lock (`/tmp/<project>-gradle.lock`)
when the holding build stopped making progress while others wait:

- tick: the holder's build (gradle client, its daemon found over the client's TCP connection,
  the daemon's workers) used under `active-cpu-seconds` CPU for `idle-minutes`, someone waits,
  and the holder is orphaned (PPID 1) or held the lock `max-hold-minutes` → the gradle client
  is killed; the daemon cancels the build, `lockf` exits and the lock frees. A holder is never
  picked on first sight.
- post-kill: when a killed process (for example a `gradle-stuck` daemon) belonged to a holder's
  build and the holder still holds the lock `release-wait-seconds` later → the holder and its
  remaining descendants are killed. Lock files are never removed.

`hooks/lock_deadlock.py` finds shared build locks (`/tmp/<project>-gradle.lock`,
`/tmp/<docker-build>.lock`) waiting on each other: a holder's tree waits for a lock whose
holder's tree waits, around the cycle, for the first lock (a nested `lockf` on the held lock is a
cycle of one).

- holder: has the lock file open and a live child, with no ancestor holding it open. waiter: a
  `lockf` on the lock without the file open, or a process with it open, no live child and no
  ancestor holding it (`host_lock` under an outer `lockf` does not wait).
- a cycle (keyed by holder PID + start time) seen on two ticks in a row is confirmed once: a
  `hook-notice` audit record and a macOS notification with each side's holder, owner session
  (ancestor `claude`/`codex` PID and cwd name, tmux pane) and waiter count.
- victim: inside the tree holding the lock with the most waiters, the one process waiting for the
  next lock — killing it ends that tree and its `lockf`, so the busier lock frees.
- `deadlock-action: notify` (default) only reports, with
  `.venv/bin/python -I hooks/lock_deadlock.py resolve <id>`, which re-detects and kills the victim
  only while the same cycle is there. `kill` kills it on confirmation.

`hooks/memory_pressure.py` watches system memory every tick and keeps the latest reading in
`~/.local/state/psk/memory-pressure.json` (level, kernel pressure level, free %, swap GB, the
largest processes while under pressure).

- level: `critical` when the kernel level is 4, free ≤ `critical.free-percent` (10) or swap ≥
  `critical.swap-gb` (32); `warn` when the kernel level is 2, free ≤ `warn.free-percent` (20) or
  swap ≥ `warn.swap-gb` (16). A level held for `confirm-ticks` (2) is confirmed.
- confirmed: a `hook-notice` audit record and a macOS notification with free %, swap and the
  largest processes by footprint (system processes are named as restartable only with sudo);
  again on escalation or every `renotify-minutes` (60), and once on recovery.
- `action: kill` (default): Gradle daemons outside a gradle client tree whose daemon log shows no
  running build and no app child, and Kotlin compile daemons that used under
  `kotlin-active-cpu-seconds` (5) per tick, each seen idle on two ticks in a row. `notify` only reports.

Hooks may also print `"notices": [{…}]`; psk audits each as `hook-notice`.

```json
{"hooks": [{"name": "gradle-lock-stall",
  "command": ["<psk>/.venv/bin/python", "-I",
              "<psk>/hooks/gradle_lock_stall.py"],
  "interval-seconds": 120, "timeout-seconds": 60,
  "settings": {"locks": ["/tmp/<project>-gradle.lock"], "idle-minutes": 10,
               "max-hold-minutes": 30, "active-cpu-seconds": 2, "release-wait-seconds": 15}},
           {"name": "lock-deadlock",
  "command": ["<psk>/.venv/bin/python", "-I",
              "<psk>/hooks/lock_deadlock.py"],
  "interval-seconds": 120,
  "settings": {"locks": ["/tmp/<project>-gradle.lock", "/tmp/<docker-build>.lock"],
               "deadlock-action": "notify"}},
           {"name": "memory-pressure",
  "command": ["<psk>/.venv/bin/python", "-I",
              "<psk>/hooks/memory_pressure.py"],
  "interval-seconds": 60,
  "settings": {"action": "kill", "warn": {"free-percent": 20, "swap-gb": 16},
               "critical": {"free-percent": 10, "swap-gb": 32}}}]}
```

`orphan-tail` never kills on PPID 1 alone. Using macOS `libproc`, it checks the real process name and
parent PID, and cleans up automatically only when stdout is a write pipe with no peer at EOF.
Pipes with a remaining consumer, files, terminals, `/dev/null`, failed lookups and unsupported OSes are protected.
It re-checks the start time, pipe identity and connection state right before SIGTERM/SIGKILL.
The option parser does not interpret anything after `--` or the first file name; unsupported options are excluded.

Configure via env before install: `PSK_DAEMON_INTERVAL` (seconds),
`PSK_DAEMON_CATEGORIES` (comma-separated).

### Daemon kill audit log

- Default path: `~/Library/Logs/psk-daemon.log`. Change it with `--log`.
- The JSON after `audit` records the actor PID, target PID/PPID, category, executable name,
  known Gradle/Kotlin JVM role, signal, and the attempted/sent/failed/deferred-on-recheck result.
  Command arguments and environment variables are not stored, to avoid leaking credentials.
- `observed` is whether the PID was still alive after the signal; it is not proof of the OS-level cause of exit.
- `cycle-start` and `cycle-end` are linked by the same `cycle_id`. The `signals` in the completion record are
  the actual counts of attempted/sent/failed signals. A cycle without a completion record is treated as interrupted.
- `gradle-decision` records, for each Gradle/Kotlin PID known at scan time, whether it was selected, its active category and `idle_seconds`.
  Entries excluded by build-tree protection also record `protected` and `active-gradle-build`.
  Each record is the judgment for that snapshot; it proves nothing about PIDs created later or past interruptions.
- If writing the audit file fails, cleanup stops. No signal is sent before its attempt record is written.
- `killed` is the number of ordinary processes gone after the kill signal. Zombies are not included.
  `reap_signals` is the number of SIGCHLD signals actually sent to parents, not the number of zombies reaped.
- Only daemon signals are audited in this file. Manual CLI runs and kills by other tools are not included.
- The file is append-only for now. There is no size/age rotation, retention limit or automatic deletion.
  launchd's `.out` stores a duplicate of the same output, and `.err` is not rotated automatically either.

## Global skill

This project ships its own skill in `skill/SKILL.md`. Install it to let both
Claude Code and Codex drive `psk` via the `/psk` skill — it symlinks `skill/`
into `~/.claude/skills/psk` and `~/.codex/skills/psk`:

```bash
./deploy/install-skill.sh      # register for Claude + Codex
./deploy/uninstall-skill.sh    # remove
```

The skill is self-contained here (not part of any other skills repo), so
updating `skill/SKILL.md` updates the installed skill immediately.
