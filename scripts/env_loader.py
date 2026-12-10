"""Lightweight .env loader (pure stdlib, never overrides already-exported OS env vars)."""

import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_dotenv(env_path=None):
    """Parse KEY=VALUE lines from .env into os.environ (without overwriting existing vars)."""
    path = Path(env_path) if env_path else (ROOT / '.env')
    if not path.exists():
        return {}
    loaded = {}
    for raw_line in path.read_text(encoding='utf-8').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        if line.startswith('export '):
            line = line[len('export '):].strip()
        key, val = line.split('=', 1)
        key = key.strip()
        val = val.strip()
        if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
            val = val[1:-1]
        if key and key not in os.environ and val:
            os.environ[key] = val
            loaded[key] = val
    return loaded
