"""Chat model alias registry.

The Chat tab's selectable models are described in ``configs/chat_models.json``
so aliases, paths and engine flags can be edited without touching code. The
file has a single top-level ``models`` key listing entries of the shape::

    {
        "alias": "Qwen3.5 4B",                        # shown in the dropdown
        "path": "C:/models/qwen3.5-4b/Qwen3.5.gguf",  # .gguf file or folder
        "mmproj": "C:/models/qwen3.5-4b/mmproj.gguf", # optional vision model
        "args": ["--load-mode", "mmap"],              # optional, every launch
        "thinking_args": ["--reasoning", "on"],       # optional, thinking on
        "non_thinking_args": ["--reasoning", "off"]   # optional, thinking off
    }

``path`` names the model a llama-server launch loads. With ``engine`` set to
``"basalt"`` it is instead a ``.basalt`` model pack (or a folder containing
one), and the optional ``api_name`` is the name the API reports
(``--alias``), which external clients such as OpenCode send as their model id.

``mmproj`` is optional; set it for multimodal models so llama-server is
launched with ``--mmproj``. ``multimodal`` overrides the image-attachment
switch for engines that carry their own vision support. ``args``,
``thinking_args`` and ``non_thinking_args`` are optional extra server arguments
(a list of strings, or a single command-line string). ``args`` always applies,
while the mode-specific lists are appended only when thinking is
enabled/disabled, so a llama.cpp model can use different sampling parameters
per mode. Basalt switches thinking per request, so only ``args`` is used there.
Later arguments win, so these can also override the defaults from
``constants.json`` (``chat_n_ctx``, ``-ngl``, ``--threads``, ...).

``CHAT_MODELS`` is a list of normalised model dicts used by the dashboard;
``CHAT_MODEL_BY_PATH`` maps the configured path to its entry and
``DEFAULT_CHAT_MODEL_PATH`` is the first entry's path.
"""

import json
import os
import shlex

from .chat_engines import ENGINE_NAMES, get_engine
from .config import MODELS_PATH


def _engine(value) -> str:
    """Normalise an engine name, falling back to llama-server."""
    name = str(value or "").strip().lower()
    return name if name in ENGINE_NAMES else "llama"


def _arg_list(value) -> list:
    """Normalise a user-supplied llama-server argument value to a list.

    Accepts a JSON array of strings or a single command-line style string
    (quotes are handled, backslashes are kept literal so Windows paths work).
    Anything else yields an empty list.
    """
    if isinstance(value, str):
        if not value.strip():
            return []
        lexer = shlex.shlex(value, posix=True)
        lexer.whitespace_split = True
        # Do not treat backslashes as escape characters: ``C:\\models`` and
        # regex-like tensor patterns must survive intact.
        lexer.escape = ""
        return list(lexer)
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item) != ""]
    return []


def load_chat_models() -> list:
    """Return normalised model dicts from chat_models.json.

    Entries missing an alias or a path are skipped; optional keys default to
    ``""`` / empty lists. A missing file yields an empty list, so the rest of
    the app still starts.
    """
    if not os.path.isfile(MODELS_PATH):
        return []
    with open(MODELS_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    models = []
    for entry in data.get("models", []):
        if not isinstance(entry, dict):
            continue
        alias = str(entry.get("alias", "")).strip()
        path = str(entry.get("path", "")).strip()
        mmproj = str(entry.get("mmproj", "")).strip()
        if not (alias and path):
            continue
        engine = _engine(entry.get("engine"))
        engine_impl = get_engine(engine)
        multimodal = entry.get("multimodal")
        if multimodal is None:
            multimodal = engine_impl.default_multimodal(entry)
        models.append(
            {
                "alias": alias,
                "path": path,
                "engine": engine,
                "api_name": str(entry.get("api_name", "")).strip()
                or engine_impl.default_api_name,
                "mmproj": mmproj,
                "multimodal": bool(multimodal),
                "args": _arg_list(entry.get("args")),
                "thinking_args": _arg_list(entry.get("thinking_args")),
                "non_thinking_args": _arg_list(
                    entry.get("non_thinking_args")
                ),
            }
        )
    return models


# Normalised model entries loaded once at import time.
CHAT_MODELS = load_chat_models()

# Quick lookup used when launching llama-server for a configured model path.
CHAT_MODEL_BY_PATH = {model["path"]: model for model in CHAT_MODELS}

# Dropdown choices: the alias is displayed, the path is the value.
CHAT_MODEL_CHOICES = [(model["alias"], model["path"]) for model in CHAT_MODELS]

# Model path -> multimodal projector path (only for entries that set one).
CHAT_MODEL_MMPROJ = {
    model["path"]: model["mmproj"] for model in CHAT_MODELS if model["mmproj"]
}

# Path of the first configured model, used as the initial dropdown selection.
DEFAULT_CHAT_MODEL_PATH = CHAT_MODELS[0]["path"] if CHAT_MODELS else ""


def get_chat_model(path: str) -> dict | None:
    """Return the entry for a configured model path, or ``None``.

    ``path`` is the value from ``chat_models.json`` (the dropdown value), not
    the resolved ``.gguf`` file, so a folder-based entry still matches.
    """
    if not path:
        return None
    return CHAT_MODEL_BY_PATH.get(path)
