"""Read ComfyUI generation metadata embedded in saved videos.

ComfyUI's SaveVideo node writes the API prompt and editor workflow as container
metadata tags (``prompt`` and ``workflow``). VideoHelperSuite's Video Combine
node instead writes a single ``comment`` tag holding a JSON object with the
same information. ffprobe reads those tags, and the prompt is turned into the
same summary rows the image gallery shows.

Any failure returns an empty dict rather than raising: metadata is a bonus, and
a video without it should still play normally.
"""

import json
import os
import shutil
import subprocess

from .audio import _resolve_ffmpeg
from .image_meta import metadata_from_fields, parse_json

# Container tags that hold ComfyUI data directly.
_PROMPT_KEYS = ("prompt", "workflow", "parameters")
# Tags shown as free text in the details section.
_TEXT_KEYS = ("comment", "description", "title")


def _resolve_ffprobe() -> str | None:
    """Return the ffprobe executable to use, or None when it is unavailable.

    ffprobe normally ships next to ffmpeg, which the video thumbnailer already
    needs, so it is looked up there before falling back to PATH.
    """
    ffmpeg = _resolve_ffmpeg()
    if ffmpeg:
        name = "ffprobe.exe" if os.name == "nt" else "ffprobe"
        candidate = os.path.join(os.path.dirname(ffmpeg), name)
        if os.path.isfile(candidate):
            return candidate
    return shutil.which("ffprobe")


def _clean_tags(raw) -> dict:
    """Return a tag mapping with only non-empty scalar values."""
    if not isinstance(raw, dict):
        return {}
    return {
        str(key): str(value)
        for key, value in raw.items()
        if isinstance(value, (str, int, float)) and str(value).strip()
    }


def _read_tags(path: str) -> dict:
    """Return the container metadata tags of a video file.

    Format tags are preferred over stream tags, and an unavailable ffprobe or
    an unreadable file simply yields no tags.
    """
    ffprobe = _resolve_ffprobe()
    if not ffprobe or not os.path.isfile(path):
        return {}

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_entries",
                "format_tags:stream_tags",
                path,
            ],
            capture_output=True,
            timeout=30,
            creationflags=creationflags,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if proc.returncode != 0:
        return {}

    try:
        data = json.loads(proc.stdout.decode("utf-8", "replace") or "{}")
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}

    tags = {}
    for stream in data.get("streams") or []:
        if isinstance(stream, dict):
            tags.update(_clean_tags(stream.get("tags")))
    tags.update(_clean_tags((data.get("format") or {}).get("tags")))
    return tags


def _metadata_from_tags(tags: dict) -> dict:
    """Map container tags onto the field names the image metadata uses."""
    fields = {}
    lowered = {key.lower(): value for key, value in tags.items()}
    for key in _PROMPT_KEYS:
        if key in lowered:
            fields[key] = lowered[key]
    for key in _TEXT_KEYS:
        if key in lowered:
            fields[key.capitalize()] = lowered[key]

    # VideoHelperSuite hides prompt/workflow inside one JSON comment blob.
    comment = lowered.get("comment")
    if comment:
        parsed = parse_json(comment)
        if isinstance(parsed, dict):
            for key in ("prompt", "workflow"):
                if key in parsed and key not in fields:
                    value = parsed[key]
                    fields[key] = (
                        value if isinstance(value, str) else json.dumps(value)
                    )
            # The comment only carried those keys, so do not show it twice.
            fields.pop("Comment", None)
    return fields


def extract_video_metadata_path(path: str) -> dict:
    """Return the ComfyUI metadata embedded in a video file.

    Recognised keys: ``prompt`` (API workflow), ``workflow`` (UI workflow),
    ``parameters`` and ``summary`` (readable rows built from ``prompt``), plus
    any comment/description/title tags. Keys are only present when the
    corresponding value exists.
    """
    return metadata_from_fields(_metadata_from_tags(_read_tags(path)))
