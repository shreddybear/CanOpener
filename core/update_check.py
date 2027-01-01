from __future__ import annotations

"""Update check: is a newer app, or newer data pieces, out there?

One request to the GitHub releases API finds the newest app-* and data-*
release tags. When a newer data release exists, its published manifest.json
gives every piece's sha256, and the pieces whose checksum differs from the
bundled one are the only ones an update would download. When GitHub cannot
be reached, the check falls back silently to the bundled core/pieces.json —
the app works exactly as before, it just reports no updates.

Nothing about the user (no searches, no database contents) is ever sent:
the requests are a releases listing and, at most, one manifest download.
"""

import json
import pathlib
import time
import urllib.request

from . import pieces as pieces_mod
from .app_version import APP_TAG

_UA = "CanOpener (update check)"
_STATE_NAME = "canopener-update-check.json"


def _get(url: str, timeout: float = 20.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _tag_date(tag: str) -> int:
    # app-2026-12-31 -> 20261231 (for ordering); anything unparseable sorts first
    try:
        return int(tag.split("-", 1)[1].replace("-", ""))
    except (ValueError, IndexError):
        return 0


def latest_tags(repo: str, per_page: int = 50) -> tuple[str | None, str | None]:
    """One GitHub request: the newest app-* and data-* release tags.

    Raises on network or HTTP error — the caller treats that as offline.
    """
    data = json.loads(_get(f"https://api.github.com/repos/{repo}/releases?per_page={per_page}"))
    if not isinstance(data, list):
        raise RuntimeError("GitHub releases API did not answer with a release list")
    app_tag: str | None = None
    data_tag: str | None = None
    for rel in data:
        tag = rel.get("tag_name") or ""
        if tag.startswith("app-") and _tag_date(tag) > _tag_date(app_tag or ""):
            app_tag = tag
        elif tag.startswith("data-") and _tag_date(tag) > _tag_date(data_tag or ""):
            data_tag = tag
    return app_tag, data_tag


def fetch_manifest(data_tag: str, repo: str) -> dict[str, dict]:
    """The data release's published manifest.json, keyed by source_id.

    Each entry carries file / size / sha256 / records / mentions. Raises on
    network or HTTP error.
    """
    url = f"https://github.com/{repo}/releases/download/{data_tag}/manifest.json"
    m = json.loads(_get(url, timeout=30.0))
    out: dict[str, dict] = {}
    for p in m.get("pieces", []):
        sid = p.get("source_id")
        if not sid:
            continue
        out[sid] = {k: p.get(k) for k in ("file", "size", "sha256", "records", "mentions")}
    return out


def state_path(db_path: str | pathlib.Path) -> pathlib.Path:
    return pathlib.Path(db_path).parent / _STATE_NAME


def load_state(db_path: str | pathlib.Path) -> dict:
    try:
        return json.loads(state_path(db_path).read_text())
    except (OSError, ValueError):
        return {}


def _default_state() -> dict:
    return {
        "check_at_startup": True,  # the setting: on by default
        "checked_at": None,        # "Last checked <time>"
        "online": False,
        "latest_app_tag": None,
        "latest_data_tag": None,
        "app_update": False,
        "data_update": False,
        "updates": [],
    }


def state(db_path: str | pathlib.Path) -> dict:
    """The persisted check state merged over the defaults (an app that has
    never checked still answers with a coherent shape)."""
    return _default_state() | (load_state(db_path) or {})


def save_state(db_path: str | pathlib.Path, state: dict) -> None:
    state_path(db_path).write_text(json.dumps(state, indent=2) + "\n")


def get_setting(db_path: str | pathlib.Path) -> bool:
    s = load_state(db_path)
    return bool(s.get("check_at_startup", True))


def set_setting(db_path: str | pathlib.Path, value: bool) -> dict:
    s = load_state(db_path) or _default_state()
    s["check_at_startup"] = bool(value)
    save_state(db_path, s)
    return s


def check(db_path: str | pathlib.Path) -> dict:
    """Run the update check and persist the result next to the database.

    One request for the latest release tags; when a newer data release
    exists, one manifest download to find which pieces changed. Offline:
    fall back to the bundled manifest (no updates), still record when we
    last checked. Returns the new state.
    """
    repo = pieces_mod.REPO
    local_app_tag = APP_TAG
    local_data_tag = pieces_mod.TAG

    state = load_state(db_path) or _default_state()
    state.update(
        checked_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        online=False,
        latest_app_tag=None,
        latest_data_tag=None,
        app_update=False,
        data_update=False,
        updates=[],
    )
    try:
        app_tag, data_tag = latest_tags(repo)
        state["online"] = True
        state["latest_app_tag"] = app_tag
        state["latest_data_tag"] = data_tag
        state["app_update"] = bool(app_tag) and _tag_date(app_tag) > _tag_date(local_app_tag)
        # per-source updates only exist when a newer data release is out
        if data_tag and _tag_date(data_tag) > _tag_date(local_data_tag):
            remote = fetch_manifest(data_tag, repo)
            changes = []
            for sid, rm in sorted(remote.items()):
                local = pieces_mod.PIECES.get(sid)
                if local and rm.get("sha256") and rm["sha256"] != local["sha256"]:
                    changes.append(
                        {
                            "source_id": sid,
                            "new_tag": data_tag,
                            "new_file": rm.get("file"),
                            "new_sha": rm["sha256"],
                            "new_size": rm.get("size"),
                            "new_records": rm.get("records"),
                        }
                    )
            if changes:
                state["data_update"] = True
                state["updates"] = changes
            else:
                # newer release, identical pieces — nothing to update
                state["data_update"] = False
    except Exception as e:
        # offline (or GitHub changed its answers): fall back to the bundled
        # manifest — the app works as before, no updates are claimed
        state["online"] = False
        state["error"] = f"{type(e).__name__}: {e}"
    save_state(db_path, state)
    return state
