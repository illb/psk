---
description: "Kill leaked/stale processes by category (zombies, orphaned LSPs, idle Gradle daemons, orphaned/stale codex & claude) and manage the psk cleanup daemon"
argument-hint: "[list | kill -c <cats> | daemon status] ..."
allowed-tools: Bash, Read
---

Use the `psk` CLI to find and terminate whole classes of leaked or stale
processes, and to inspect the background cleanup daemon. `psk` is a global
command; call it directly.

## Preview before killing (always do this first)

```bash
psk kill --list                      # categories + how many processes each matches
psk kill -c <categories> --dry-run   # show exactly what would be killed
```

## Kill

```bash
psk kill                             # interactive checkbox multi-select + confirm
psk kill -c zombie,lsp -y            # always-safe set, no prompt
psk kill -c codex,claude             # orphaned/stale only — review, then confirm
psk stale-ai                         # codex/claude stale scan with reasons + confirm
```

Termination is SIGTERM first, then SIGKILL for survivors. The running process
and its ancestors are always excluded, so `psk` can never kill itself or the
session invoking it.

## Categories

| Key      | Targets                                                              | Safety |
|----------|---------------------------------------------------------------------|--------|
| `zombie` | Defunct (stat `Z`) processes; parent is nudged (SIGCHLD) to reap them | safe |
| `lsp`    | Orphaned language servers (PPID 1): leaked serena/pyright/ts/kotlin  | safe |
| `orphan-tail` | PPID 1 follow-mode tail whose stdout pipe has no peer + EOF, confirmed in the kernel | verified auto |
| `gradle` | Idle Gradle / Kotlin daemon JVMs (CPU < 1%)                  | manual |
| `gradle-idle` | Gradle / Kotlin daemons with no build CPU for 1h+ (cumulative CPU compared across runs) | daemon auto |
| `gradle-stuck` | Gradle daemons whose current build (daemon log) ran 1h+ with no app child (bootRun) and no worker JVM (tests) using CPU over a 10s sample, or 30m+ after running out of heap/Metaspace | daemon auto |
| `kotlin-idle` | Kotlin compile daemons with no compile CPU for 30m+ (housekeeping < 30 cpu-s/hour ignored) | daemon auto |
| `scratchpad-orphan` | PPID 1 processes from a Claude session scratchpad whose session is no longer running, idle 1h+ | daemon auto |
| `lsp-oversize` | Serena language servers (parent alive) at 3GB+ footprint, idle 30m+; serena restarts them on demand | daemon auto |
| `codex`  | OpenAI Codex CLI processes that are orphaned (PPID 1) or ≥ 3 days old; `codex app-server` only when orphaned with no live children | orphan/stale only |
| `claude` | Claude Code CLI processes that are orphaned (PPID 1) or ≥ 3 days old  | orphan/stale only |

`codex` / `claude` never match a recent, actively-driven session — only leaks
and long-stale processes.

Use `psk stale-ai` for Codex/Claude cleanup when the user asks to clean stale
AI workers. It only targets known Codex/Claude command markers that are
orphaned (`PPID 1`) or at least 3 days old, prints a reason for each candidate,
and asks before terminating unless the user explicitly approved `--yes`.

## Cleanup daemon

A LaunchAgent (`$PSK_LABEL` (e.g. `com.example.psk-daemon`)) runs the verified cleanup set (`zombie,lsp,lsp-oversize,orphan-tail,gradle-idle,gradle-stuck,kotlin-idle,scratchpad-orphan`)
every 30 minutes and at login/boot. Snapshot `gradle` is manual-only because active builds can
briefly look idle while tasks hand off between daemon JVMs; `gradle-idle` instead needs 1h without
build-level CPU growth between observations (state: `~/.local/state/psk/idle.json`).

```bash
launchctl list | grep "$PSK_LABEL"          # is it loaded? (status 0 = ok)
tail -n 20 ~/Library/Logs/psk-daemon.log           # recent cleanup cycles

# install / start (idempotent) and stop / remove:
PSK_LABEL=<label> <psk>/deploy/install-daemon.sh
PSK_LABEL=<label> <psk>/deploy/uninstall-daemon.sh
```

Policy hooks (`~/.config/psk/hooks.json`) run on their own interval and after kills.
`gradle-lock-stall` (every 2 min) kills the gradle client of a build that holds
`/tmp/<project>-gradle.lock` with no build CPU for 10m while others wait and the holder is
orphaned or 30m+ old; after any kill it also frees a lock still held by a killed build's holder.
`lock-deadlock` (every 2 min) confirms Gradle/docker locks waiting on each other (two ticks),
audits a `hook-notice` and posts a macOS notification with both owners; it kills nothing by
default — the user runs the printed
`<psk>/.venv/bin/python -I <psk>/hooks/lock_deadlock.py resolve <id>`,
which re-detects and kills only the one waiter in the busier lock's tree.
`memory-pressure` (every 1 min) records free %, swap and the kernel pressure level in
`~/.local/state/psk/memory-pressure.json`; a warn/critical level held two ticks posts a macOS
notification with the largest processes and (default `action: kill`) kills Gradle daemons not
running a build and Kotlin daemons not compiling; recovery is notified once.
Audit: `grep '"hook"' ~/Library/Logs/psk-daemon.log`. Details: README "Policy hooks".

The daemon deliberately does NOT auto-terminate `codex` / `claude`. It may log
clearly stale AI candidates and the review command (`psk stale-ai`), but
termination stays manual so the user can confirm first.

## Rules

- Always preview with `--list` / `--dry-run` before terminating.
- The always-safe set (`zombie`, `lsp`) is low-risk and may be run with `-y`.
- For `gradle`, preview with `psk kill -c gradle --dry-run` and avoid daemon
  auto-kill unless the candidates are clearly idle.
- Check `orphan-tail` first with `psk kill -c orphan-tail --dry-run`.
  It never kills on PPID 1 alone; it confirms in the macOS kernel that the stdout pipe has no peer and is at EOF.
  Connected consumers, files, terminals, `/dev/null` and failed lookups are protected, and it re-checks right before SIGTERM/SIGKILL.
- For `codex` / `claude`, show the dry-run, explain what will be killed, and get
  user approval before terminating — do not pass `-y` blindly.
- Prefer `psk stale-ai --dry-run` before asking the user to approve stale
  Codex/Claude cleanup.
- Summarize the result (how many terminated per category) concisely.
