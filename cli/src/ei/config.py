"""Global config, repo context cache and secure session token storage."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

DEFAULT_API_URL = os.getenv("EI_API_URL", "http://localhost:8000")


def global_dir() -> Path:
    base = Path(os.environ.get("EI_HOME", ""))
    if base:
        return base
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", str(Path.home()))) / "ei"
    return Path.home() / ".ei"


def config_path() -> Path:
    return global_dir() / "config.json"


def credentials_path() -> Path:
    return global_dir() / "credentials.json"


def repo_context_path(repo: Path) -> Path:
    return repo / ".ei" / "context.json"


def load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def save_json(path: Path, payload: dict[str, Any], *, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if private and os.name != "nt":
        path.touch(mode=0o600)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if private and os.name != "nt":
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)


def get_config() -> dict[str, Any]:
    data = load_json(config_path())
    data.setdefault("api_base_url", DEFAULT_API_URL)
    return data


def set_config(**values: Any) -> dict[str, Any]:
    data = get_config()
    data.update({k: v for k, v in values.items() if v is not None})
    save_json(config_path(), data)
    return data


def store_token(token: str, *, api_url: str, email: str) -> None:
    try:
        import keyring

        keyring.set_password("engineering-intelligence-cli", f"{api_url}|{email}", token)
        return
    except Exception:
        pass
    data = load_json(credentials_path())
    data[f"{api_url}|{email}"] = token
    save_json(credentials_path(), data, private=True)


def get_token(*, api_url: str, email: str | None = None) -> str | None:
    if email:
        key = f"{api_url}|{email}"
        try:
            import keyring

            value = keyring.get_password("engineering-intelligence-cli", key)
            if value:
                return value
        except Exception:
            pass
        return load_json(credentials_path()).get(key)
    # Fallback: first token for this endpoint
    data = load_json(credentials_path())
    for k, v in data.items():
        if k.startswith(f"{api_url}|") and isinstance(v, str):
            return v
    return None


def clear_token(*, api_url: str, email: str | None = None) -> None:
    data = load_json(credentials_path())
    if email:
        key = f"{api_url}|{email}"
        data.pop(key, None)
        try:
            import keyring

            keyring.delete_password("engineering-intelligence-cli", key)
        except Exception:
            pass
    else:
        for k in list(data):
            if k.startswith(f"{api_url}|"):
                data.pop(k, None)
    save_json(credentials_path(), data, private=True)
