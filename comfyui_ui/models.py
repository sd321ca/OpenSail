"""Chat model alias registry.

The Chat tab's selectable models are described in ``configs/chat_models.json``
so aliases, paths and llama.cpp flags can be edited without touching code. The
file has a single top-level ``models`` key listing entries of the shape::

    {
        "alias": "Qwen3.5 4B",                        # shown in the dropdown
        "path": "C:/models/qwen3.5-4b/Qwen3.5.gguf",  # .gguf file or folder
        "mmproj": "C:/models/qwen3.5-4b/mmproj.gguf", # optional vision model
        "args": ["--load-mode", "mmap"],              # optional, every launch
        "thinking_args": ["--reasoning", "on"],       # optional, thinking on
        "non_thinking_args": ["--reasoning", "off"]   # optional, thinking off
    }

``mmproj`` is optional; set it for multimodal models so llama-server is
launched with ``--mmproj``. ``args``, ``thinking_args`` and
``non_thinking_args`` are optional extra llama-server arguments (a list of
strings, or a single command-line string). ``args`` always applies, while the
mode-specific lists are appended only when thinking is enabled/disabled, so a
model can use different sampling parameters per mode. Later arguments win, so
these can also override the defaults from ``constants.json`` (``-ngl``, ``-c``,
``--threads``, ...).

``CHAT_MODELS`` is a list of normalised model dicts used by the dashboard;
``CHAT_MODEL_BY_PATH`` maps the configured path to its entry and
``DEFAULT_CHAT_MODEL_PATH`` is the first entry's path.
"""

import json
import os
import shlex

from .config import MODELS_PATH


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
        models.append(
            {
                "alias": alias,
                "path": path,
                "mmproj": mmproj,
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


def model_extra_args(model: dict | None, enable_thinking: bool) -> list:
    """Return the extra llama-server arguments for a model and thinking mode.

    ``args`` applies every time; ``thinking_args`` or ``non_thinking_args`` is
    appended depending on ``enable_thinking``. Later flags take precedence in
    llama.cpp, so mode-specific values override the shared ones.
    """
    if not model:
        return []
    extra = list(model["args"])
    extra += (
        model["thinking_args"]
        if enable_thinking
        else model["non_thinking_args"]
    )
    return extra
