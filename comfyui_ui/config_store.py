"""Read and edit the shared JSON settings in the ``configs`` folder.

The Other page exposes these files as a small text editor. Only the live
configuration files are listed: the committed ``*.example.json`` twins are the
defaults a fresh checkout starts from and are deliberately left out, so editing
them here would be misleading.

Most modules load their config once at start-up, so a saved change usually
applies on the next restart. ``samplers.json`` and ``schedulers.json`` are the
exception: they are re-read on every request that resolves dropdown choices.

Any error is raised as :class:`~comfyui_ui.errors.AppError` so the API returns
a readable message instead of a traceback.
"""

import json
import os

from . import storage
from .config import CONFIGS_DIR
from .errors import AppError

# Config files hold machine settings and model lists; 2 MB leaves plenty of
# room while keeping a mistaken paste from writing an enormous file.
MAX_CONFIG_BYTES = 2 * 1024 * 1024

# Files the app re-reads while it is running. Everything else is loaded at
# start-up, which is why the UI asks for a restart after saving.
LIVE_CONFIGS = frozenset({"samplers.json", "schedulers.json"})


def _is_config_name(name: str) -> bool:
    """Return whether ``name`` is a live configuration file we may edit."""
    lowered = name.lower()
    return (
        lowered.endswith(".json")
        and not lowered.endswith(".example.json")
        and os.path.isfile(os.path.join(CONFIGS_DIR, name))
    )


def list_configs() -> list[str]:
    """Return the sorted filenames of the editable configuration files."""
    if not os.path.isdir(CONFIGS_DIR):
        return []
    return sorted(
        name for name in os.listdir(CONFIGS_DIR) if _is_config_name(name)
    )


def config_path(name: str) -> str:
    """Return the absolute path of an existing configuration file."""
    if name not in list_configs():
        raise AppError("Configuration file not found.")
    return os.path.join(CONFIGS_DIR, name)


def summary(name: str) -> dict:
    """Return a configuration file's name, label, size and modification time."""
    path = config_path(name)
    try:
        stat = os.stat(path)
    except OSError as exc:
        raise AppError("Configuration file not found.") from exc
    return {
        "name": name,
        "label": os.path.splitext(name)[0],
        "size": stat.st_size,
        "modified": int(stat.st_mtime),
        "live": name.lower() in LIVE_CONFIGS,
    }


def list_summaries() -> list[dict]:
    """Return one summary entry per configuration file, sorted by filename."""
    summaries = []
    for name in list_configs():
        try:
            summaries.append(summary(name))
        except AppError:
            # The file disappeared between listing and stat; skip it.
            continue
    return summaries


def modified_seconds(name: str) -> int:
    """Return a configuration file's modification time, used for conflicts."""
    return summary(name)["modified"]


def _check_text_size(text: str) -> None:
    """Refuse text larger than the limit before parsing it."""
    if len(text.encode("utf-8")) > MAX_CONFIG_BYTES:
        megabytes = MAX_CONFIG_BYTES // (1024 * 1024)
        raise AppError(f"Configuration files must be {megabytes} MB or smaller.")


def parse_config_text(text: str):
    """Validate and parse a configuration JSON document."""
    body = (text or "").lstrip("\ufeff")
    _check_text_size(body)
    if not body.strip():
        raise AppError("The configuration file is empty.")
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise AppError(
            f"Invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})."
        ) from exc
    if not isinstance(data, (dict, list)):
        raise AppError(
            "A configuration file must be a JSON object or array."
        )
    return data


def read_config(name: str) -> dict:
    """Return a configuration file's raw text plus its summary."""
    path = config_path(name)
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as exc:
        raise AppError(f"Could not read the configuration file: {exc}") from exc
    return {**summary(name), "text": text}


def replace_config(name: str, text: str) -> dict:
    """Validate and overwrite an existing configuration file."""
    path = config_path(name)
    data = parse_config_text(text)
    try:
        storage.write_json_atomic(path, data)
    except OSError as exc:
        raise AppError(f"Could not save the configuration file: {exc}") from exc
    return summary(name)
