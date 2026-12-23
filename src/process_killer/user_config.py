"""User settings `~/.config/psk/config.json` (`excludes`: app names hidden from the selection screen). PSK_CONFIG takes precedence."""

import json
import os
from pathlib import Path
from typing import List, Optional

DEFAULT_PATH = "~/.config/psk/config.json"


def config_path() -> Path:
    return Path(os.path.expanduser(os.environ.get("PSK_CONFIG") or DEFAULT_PATH))


def load_excludes(path: Optional[Path] = None) -> List[str]:
    p = path or config_path()
    if not p.is_file():
        return []
    data = json.loads(p.read_text(encoding="utf-8")) or {}
    return [str(x).strip() for x in data.get("excludes", []) if str(x).strip()]
