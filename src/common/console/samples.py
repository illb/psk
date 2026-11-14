"""Sample messages taken from real CLI output, used by the showcase and tests."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Sample:
    name: str
    markup: str
    """Message as callers write it today (line color only)."""
    marked: str
    """Same message with values marked by theme names ([value], [path], ...)."""
    plain: str
    """Visible text; every mode must render exactly these characters."""


SAMPLES: tuple[Sample, ...] = (
    Sample(
        "deploy-done",
        "[green]✅ Deployed 2/2 Alert Rules in folder 'app-vector-alerts'[/green]",
        "[ok]✅ Deployed [value]2/2[/value] Alert Rules in folder [path]'app-vector-alerts'[/path][/ok]",
        "✅ Deployed 2/2 Alert Rules in folder 'app-vector-alerts'",
    ),
    Sample(
        "quota",
        "[yellow]⚠️  CPU quota over 80% - waited 1,234ms[/yellow]",
        "[warn]⚠️  CPU quota over [value]80%[/value] - waited [value]1,234ms[/value][/warn]",
        "⚠️  CPU quota over 80% - waited 1,234ms",
    ),
    Sample(
        "paren-call",
        "[cyan]3 slow calls (queue of 12) (avg 4.5s)[/cyan]",
        "[cyan][value]3[/value] slow calls (queue of [value]12[/value]) (avg [value]4.5s[/value])[/cyan]",
        "3 slow calls (queue of 12) (avg 4.5s)",
    ),
    Sample(
        "no-line-color",
        "TT record value count over 20,000, users above 1,000 values (7-day avg)",
        "TT record value count over [value]20,000[/value], users above [value]1,000[/value] values (7-day avg)",
        "TT record value count over 20,000, users above 1,000 values (7-day avg)",
    ),
    Sample(
        "path-url-const",
        "config=/etc/app/app.yaml url=https://grafana.example/d/abc?var-x=1 dryRun=True owner=None",
        "[key]config[/key]=[path]/etc/app/app.yaml[/path] [key]url[/key]=https://grafana.example/d/abc?var-x=1 "
        "[key]dryRun[/key]=True [key]owner[/key]=None",
        "config=/etc/app/app.yaml url=https://grafana.example/d/abc?var-x=1 dryRun=True owner=None",
    ),
    Sample(
        "key-colon",
        "Grafana URL: https://grafana.example/d/x?var-a=1 env: production compared 8: matched 8, drifted 0 at 12:30",
        "Grafana URL: [path]https://grafana.example/d/x?var-a=1[/path] env: [value]production[/value] "
        "compared 8: matched [value]8[/value], drifted [value]0[/value] at 12:30",
        "Grafana URL: https://grafana.example/d/x?var-a=1 env: production compared 8: matched 8, drifted 0 at 12:30",
    ),
    Sample(
        "error",
        "[red]✗ Lookup failed: HTTP 503 (retry 3/3, last error 'timeout after 30s')[/red]",
        "[err]✗ Lookup failed: HTTP [value]503[/value] (retry [value]3/3[/value], last error 'timeout after 30s')[/err]",
        "✗ Lookup failed: HTTP 503 (retry 3/3, last error 'timeout after 30s')",
    ),
)

# A string that already carries ANSI codes, e.g. a pre-rendered table cell.
ANSI_SAMPLE = "\x1b[38;5;208mwarn 12\x1b[0m done 3/4"
ANSI_SAMPLE_PLAIN = "warn 12 done 3/4"
