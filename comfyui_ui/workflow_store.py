"""Create, edit, rename and delete workflow files in the workflows folder.

Workflows are ComfyUI API-format JSON: a mapping of node id to an object with
``class_type`` and ``inputs``. The Generate tab reads the same files through
:mod:`comfyui_ui.workflows`, so this module only owns the file lifecycle:
validation, atomic writes, and migrating each owner's saved input selection,
presets and notes when a file is renamed or deleted.

Any error is raised as :class:`~comfyui_ui.errors.AppError` so the API returns a
readable message instead of a traceback.
"""

import json
import os

from . import fields, notes, presets, storage
from .config import LOCAL_OWNER_ID, WORKFLOWS_DIR
from .errors import AppError
from .workflows import list_workflows

# Workflow files are small (a few hundred KB at most). The limit keeps a
# mistaken upload from filling the data folder and bounds the JSON parse.
MAX_WORKFLOW_BYTES = 2 * 1024 * 1024

# Characters Windows does not allow in a file name, plus control characters.
_INVALID_NAME_CHARS = frozenset('<>:"/\\|?*')

# Device names Windows reserves even when an extension follows.
_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{number}" for number in range(1, 10)}
    | {f"LPT{number}" for number in range(1, 10)}
)


def sanitize_name(value: str) -> str:
    """Return a safe ``.json`` filename for a new or renamed workflow."""
    raw = str(value or "").strip()
    if not raw:
        raise AppError("A workflow name is required.")

    # Treat both separators as path separators so a pasted path keeps only its
    # final component on every platform.
    name = os.path.basename(raw.replace("\\", "/"))
    if name in ("", ".", ".."):
        raise AppError("That workflow name is not valid.")
    if not name.lower().endswith(".json"):
        name += ".json"

    suffix = name[-5:]
    stem = name[:-5].strip()
    name = f"{stem}{suffix}"
    if not stem:
        raise AppError("A workflow name is required.")
    if stem.startswith("."):
        raise AppError("Workflow names cannot start with a dot.")
    if any(char in _INVALID_NAME_CHARS or ord(char) < 32 for char in name):
        raise AppError(
            'Workflow names cannot contain < > : " / \\ | ? * or control '
            "characters."
        )
    if len(name) > 120:
        raise AppError("That workflow name is too long.")
    if stem.endswith((" ", ".")):
        raise AppError("Workflow names cannot end with a space or a period.")
    if stem.split(".", 1)[0].upper() in _RESERVED_NAMES:
        raise AppError("That workflow name is reserved by Windows.")
    return name


def _new_path(name: str) -> str:
    """Return the absolute path for a new workflow file, refusing escapes."""
    root = os.path.abspath(WORKFLOWS_DIR)
    path = os.path.abspath(os.path.join(root, name))
    try:
        common = os.path.commonpath([root, path])
    except ValueError:  # Different drives on Windows.
        raise AppError("That workflow name is not valid.") from None
    if common != root:
        raise AppError("That workflow name is not valid.")
    return path


def workflow_path(name: str) -> str:
    """Return the absolute path of an existing workflow file."""
    if name not in list_workflows():
        raise AppError("Workflow not found.")
    return _new_path(name)


def summary(name: str) -> dict:
    """Return a workflow's filename, label, size and modification time."""
    path = os.path.join(WORKFLOWS_DIR, name)
    try:
        stat = os.stat(path)
    except OSError as exc:
        raise AppError("Workflow not found.") from exc
    return {
        "name": name,
        "label": os.path.splitext(name)[0],
        "size": stat.st_size,
        "modified": int(stat.st_mtime),
    }


def list_summaries() -> list[dict]:
    """Return one summary entry per workflow file, sorted by filename."""
    summaries = []
    for name in list_workflows():
        try:
            summaries.append(summary(name))
        except AppError:
            # The file disappeared between listing and stat; skip it.
            continue
    return summaries


def modified_seconds(name: str) -> int:
    """Return a workflow's modification time, used for edit conflicts."""
    return summary(name)["modified"]


def validate_workflow(data) -> None:
    """Raise ``AppError`` unless ``data`` is a ComfyUI API-format workflow."""
    if (
        isinstance(data, dict)
        and isinstance(data.get("nodes"), list)
        and isinstance(data.get("links"), list)
        and "class_type" not in data
    ):
        raise AppError(
            "That is a ComfyUI UI-format workflow. Open it in ComfyUI and use "
            "Save (API Format), then upload the exported JSON."
        )
    if not isinstance(data, dict) or not data:
        raise AppError("A workflow must be a non-empty JSON object.")
    for node_id, node in data.items():
        if not isinstance(node_id, str) or not node_id.strip():
            raise AppError("Every workflow node needs a string id.")
        if not isinstance(node, dict):
            raise AppError(f"Node {node_id} must be a JSON object.")
        class_type = node.get("class_type")
        if not isinstance(class_type, str) or not class_type.strip():
            raise AppError(f"Node {node_id} is missing its class_type.")
        if not isinstance(node.get("inputs"), dict):
            raise AppError(f"Node {node_id} is missing its inputs object.")


def _check_text_size(text: str) -> None:
    """Refuse text larger than the upload limit before parsing it."""
    if len(text.encode("utf-8")) > MAX_WORKFLOW_BYTES:
        megabytes = MAX_WORKFLOW_BYTES // (1024 * 1024)
        raise AppError(f"Workflow files must be {megabytes} MB or smaller.")


def decode_upload(content: bytes) -> str:
    """Decode uploaded workflow bytes as UTF-8 JSON text."""
    if len(content) > MAX_WORKFLOW_BYTES:
        megabytes = MAX_WORKFLOW_BYTES // (1024 * 1024)
        raise AppError(f"Workflow files must be {megabytes} MB or smaller.")
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AppError("Workflow files must be UTF-8 JSON.") from exc


def parse_workflow_text(text: str):
    """Validate and parse a workflow JSON document."""
    body = (text or "").lstrip("\ufeff")
    _check_text_size(body)
    if not body.strip():
        raise AppError("The workflow file is empty.")
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise AppError(
            f"Invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})."
        ) from exc
    validate_workflow(data)
    return data


def _write(path: str, data) -> None:
    """Write a parsed workflow atomically."""
    try:
        storage.write_json_atomic(path, data)
    except OSError as exc:
        raise AppError(f"Could not save the workflow: {exc}") from exc


def read_workflow(name: str) -> dict:
    """Return a workflow's raw text plus its file summary."""
    path = workflow_path(name)
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as exc:
        raise AppError(f"Could not read the workflow: {exc}") from exc
    return {**summary(name), "text": text}


def create_workflow(name: str, text: str) -> dict:
    """Validate and save a new workflow file."""
    filename = sanitize_name(name)
    if filename.casefold() in {
        existing.casefold() for existing in list_workflows()
    }:
        raise AppError(f"A workflow named {filename} already exists.")
    path = _new_path(filename)
    if os.path.exists(path):
        raise AppError(f"A workflow named {filename} already exists.")
    _write(path, parse_workflow_text(text))
    return summary(filename)


def replace_workflow(name: str, text: str) -> dict:
    """Validate and overwrite an existing workflow file."""
    path = workflow_path(name)
    _write(path, parse_workflow_text(text))
    return summary(name)


def rename_workflow(name: str, new_name: str) -> tuple[str, list[str]]:
    """Rename a workflow file and migrate per-owner workspace entries.

    Returns the new filename and any workspace warnings; the file rename is the
    primary operation, so a failed workspace write does not undo it.
    """
    old_path = workflow_path(name)
    filename = sanitize_name(new_name)
    if filename == name:
        return name, []

    existing = {
        item.casefold() for item in list_workflows() if item != name
    }
    if filename.casefold() in existing:
        raise AppError(f"A workflow named {filename} already exists.")

    new_path = _new_path(filename)
    try:
        if filename.casefold() == name.casefold():
            # Case-only rename: Windows needs the file to move away first.
            temporary = old_path + ".rename"
            os.replace(old_path, temporary)
            os.replace(temporary, new_path)
        else:
            os.replace(old_path, new_path)
    except OSError as exc:
        raise AppError(f"Could not rename the workflow: {exc}") from exc

    return filename, _migrate_workspace(name, filename)


def delete_workflow(name: str) -> list[str]:
    """Permanently delete a workflow file and its per-owner workspace entries."""
    path = workflow_path(name)
    try:
        os.remove(path)
    except OSError as exc:
        raise AppError(f"Could not delete the workflow: {exc}") from exc
    return _migrate_workspace(name, None)


def _owner_ids() -> list[int]:
    """Return every owner whose workspace files may mention a workflow."""
    return sorted(set(storage.list_owners()) | {LOCAL_OWNER_ID})


def _migrate_workspace(old_name: str, new_name: str | None) -> list[str]:
    """Move or drop a workflow's per-owner entries, collecting warnings."""
    warnings = []
    handlers = (
        (
            "input selection",
            fields.rename_workflow_fields,
            fields.delete_workflow_fields,
        ),
        (
            "presets",
            presets.rename_workflow_presets,
            presets.delete_workflow_presets,
        ),
        (
            "notes",
            notes.rename_workflow_notes,
            notes.delete_workflow_notes,
        ),
    )
    for owner_id in _owner_ids():
        for label, rename_entry, delete_entry in handlers:
            try:
                if new_name is None:
                    delete_entry(owner_id, old_name)
                else:
                    rename_entry(owner_id, old_name, new_name)
            except Exception as exc:  # noqa: BLE001 - file rename already done
                warnings.append(f"owner {owner_id} {label}: {exc}")
    return warnings
