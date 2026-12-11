"""Chat: stream replies from a local model.

Two engines can serve the Chat tab, chosen per model in
``configs/chat_models.json``:

* ``llama`` — a ``.gguf`` file (or a folder containing one) anywhere on disk,
  served by an external ``llama-server`` launched as a subprocess. Its path is
  configured in ``configs/constants.json`` and can also be changed from the
  Chat view.
* ``basalt`` — a ``.basalt`` model pack served by the basalt release binary
  (``bin/basalt.exe`` on Windows). ``chat_basalt_path`` points at it.

Either way the model is loaded **lazily** on the first message and can be
released with the **Unload** button, so the same app can chat and then run
ComfyUI image/music/video workflows without the LLM holding onto memory.
Which binary is started, how it is launched and how its model value is
resolved is described in ``comfyui_ui/chat_engines.py``; this module only
manages the process and streams the reply.

Both servers expose an OpenAI-compatible API, so the request/streaming path is
shared. Unloading terminates the process tree, which frees its RAM and VRAM at
once; that matters for basalt, whose ``serve`` runs the Python server and the
inference engine as children.

Basalt also speaks the same API to other local tools. Point OpenCode at
``http://<chat_host>:<chat_server_port>/v1`` (``127.0.0.1`` by default) and
send the model name configured as ``api_name`` (``basalt`` by default), which
is what ``--alias`` reports. Set ``chat_host``/``chat_api_key`` to share the
server with another device.
"""

import base64
import io
import json
import mimetypes
import os
import queue
import subprocess
import tempfile
import threading
import time

import requests

from .chat_engines import ChatEngine, get_engine
from .config import CHAT_API_KEY, CHAT_HOST, CHAT_SERVER_PORT
from .errors import AppError
from .models import DEFAULT_CHAT_MODEL_PATH, get_chat_model


def _engine_for(configured: str) -> ChatEngine:
    """Return the engine that serves a configured chat model."""
    entry = get_chat_model(configured or DEFAULT_CHAT_MODEL_PATH)
    return get_engine(entry["engine"] if entry else "llama")


def _client_host() -> str:
    """Address OpenSail itself connects to for the chat server.

    ``0.0.0.0`` is a bind address, not a destination; loopback reaches it.
    """
    host = (CHAT_HOST or "").strip()
    if host in ("", "0.0.0.0"):
        return "127.0.0.1"
    # IPv6 literals need brackets in a URL.
    if ":" in host and not host.startswith("["):
        return f"[{host}]"
    return host


def _auth_headers() -> dict:
    """Bearer token for a chat server started with an API key."""
    return {"Authorization": f"Bearer {CHAT_API_KEY}"} if CHAT_API_KEY else {}


def _terminate_tree(proc) -> None:
    """Stop a server process and every child it spawned.

    ``basalt serve`` runs its Python server and the inference engine as child
    processes, so terminating only the launcher would leave the model resident
    in RAM and VRAM. llama-server has no children, so this is safe for both.
    """
    if proc is None:
        return

    processes = []
    try:
        import psutil
    except ImportError:  # psutil is a declared dependency, but stay defensive
        psutil = None
    if psutil is not None:
        try:
            root = psutil.Process(proc.pid)
            # Deepest first: the engine and vision sidecar before the server.
            processes = list(reversed(root.children(recursive=True)))
            processes.append(root)
        except psutil.Error:
            processes = []

    for child in processes:
        try:
            child.terminate()
        except psutil.Error:
            pass

    if processes:
        _, alive = psutil.wait_procs(processes, timeout=10)
        for child in alive:
            try:
                child.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(alive, timeout=5)

    # Popen owns the launcher: reap it (and fall back if psutil was missing).
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


# Images with more pixels than this are scaled down before being sent, so the
# vision encoder is not fed an oversized image (slower, and rarely more
# accurate). 1 MP = 1,000,000 pixels.
_MAX_IMAGE_PIXELS = 1_000_000


def _encode_image(path: str) -> tuple[str, bytes] | None:
    """Return ``(mime, data)`` for a local image, downscaled to <= 1 MP.

    Images larger than ``_MAX_IMAGE_PIXELS`` are resized proportionally (with
    EXIF orientation applied first) so both dimensions shrink together. Falls
    back to the original bytes if Pillow is unavailable or cannot decode the
    file. Returns ``None`` for a missing/unreadable file.
    """
    if not path or not os.path.isfile(path):
        return None
    mime = mimetypes.guess_type(path)[0] or "image/png"
    try:
        from PIL import Image, ImageOps

        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img)
            width, height = img.size
            if width * height > _MAX_IMAGE_PIXELS:
                scale = (_MAX_IMAGE_PIXELS / (width * height)) ** 0.5
                size = (
                    max(1, int(width * scale)),
                    max(1, int(height * scale)),
                )
                img = img.resize(size, Image.Resampling.LANCZOS)
            as_jpeg = mime in ("image/jpeg", "image/jpg")
            if as_jpeg and img.mode in ("RGBA", "P", "LA"):
                img = img.convert("RGB")
            buffer = io.BytesIO()
            img.save(buffer, format="JPEG" if as_jpeg else "PNG")
            data = buffer.getvalue()
        return ("image/jpeg" if as_jpeg else "image/png"), data
    except Exception:  # noqa: BLE001
        # Not a decodable image (or Pillow missing): send the original bytes.
        try:
            with open(path, "rb") as f:
                return mime, f.read()
        except OSError:
            return None


def _image_content_part(path: str) -> dict | None:
    """Return an OpenAI ``image_url`` content part for a local image file.

    The image is inlined as a base64 data URI so the server needs no network
    access. Returns ``None`` for a missing/unreadable file.
    """
    encoded = _encode_image(path)
    if encoded is None:
        return None
    mime, data = encoded
    b64 = base64.b64encode(data).decode("ascii")
    return {
        "type": "image_url",
        "image_url": {"url": f"data:{mime};base64,{b64}"},
    }


def _history_to_message(item: dict) -> dict | None:
    """Convert a stored chat-history item to an OpenAI chat message.

    Plain string content is passed through. A multimodal list of text strings
    and ``{"path": ...}`` image entries is converted to OpenAI content parts.
    Returns ``None`` for items with no usable content.
    """
    if not isinstance(item, dict):
        return None
    role = item.get("role")
    content = item.get("content")
    if not role:
        return None
    if isinstance(content, str):
        return {"role": role, "content": content}
    if not isinstance(content, list):
        return None

    parts = []
    for part in content:
        if isinstance(part, str):
            if part:
                parts.append({"type": "text", "text": part})
        elif isinstance(part, dict) and part.get("path"):
            image = _image_content_part(part["path"])
            if image is not None:
                parts.append(image)
    if not parts:
        return None
    # Collapse text-only content back to a plain string.
    if all(part.get("type") == "text" for part in parts):
        return {"role": role, "content": "".join(p["text"] for p in parts)}
    return {"role": role, "content": parts}


def _user_to_message(message) -> dict:
    """Convert a new user message (text or a ``{text, files}`` dict)."""
    if isinstance(message, str):
        return {"role": "user", "content": message}
    text = (message or {}).get("text", "") or ""
    files = (message or {}).get("files", []) or []
    images = []
    for path in files:
        if isinstance(path, dict):
            path = path.get("path")
        image = _image_content_part(path)
        if image is not None:
            images.append(image)
    if not images:
        return {"role": "user", "content": text}
    parts = list(images)
    if text:
        parts.append({"type": "text", "text": text})
    return {"role": "user", "content": parts}


class ChatModel:
    """Lazy manager for the external chat server (llama-server or basalt).

    The model is loaded into memory (and, with layers offloaded, VRAM) when
    the server starts, and released when the process tree is terminated, so the
    same app can chat and then run ComfyUI image/music/video workflows without
    the LLM holding onto VRAM.

    A lock guards loading/unloading so concurrent chat requests cannot spawn
    two servers at once.
    """

    def __init__(self, path: str | None = None):
        self.path = path or DEFAULT_CHAT_MODEL_PATH
        self._server = None
        self._base_url: str | None = None
        self._engine = _engine_for(self.path)
        self._loaded_path: str | None = None
        self._loaded_args: list = []
        self._log_file = None
        self._log_path: str | None = None
        self._cancel_event = threading.Event()
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        """True while the server process is live."""
        return self._server is not None and self._server.poll() is None

    @property
    def loaded_name(self) -> str | None:
        """Base name of the loaded model file, or None when nothing is loaded."""
        if not self.loaded or not self._loaded_path:
            return None
        return os.path.basename(self._loaded_path)

    def status(self) -> str:
        """A short human-readable status line for the Chat view."""
        if not self.loaded:
            return "No model loaded."
        return f"Loaded ({self._engine.label}): {self._loaded_path}"

    def needs_load(
        self, path: str | None = None, enable_thinking: bool = False
    ) -> bool:
        """True when the running server does not match this model/mode."""
        configured = path or self.path
        engine = _engine_for(configured)
        model = get_chat_model(configured)
        try:
            resolved = engine.resolve_target(configured)
        except AppError:
            return True
        if not self.loaded or resolved != self._loaded_path:
            return True
        if engine.name != self._engine.name:
            return True
        return engine.launch_args(model, enable_thinking) != self._loaded_args

    def load(
        self, path: str | None = None, enable_thinking: bool = False
    ) -> str:
        """Start (or restart) the engine and return a status message.

        ``path`` is the configured value from ``chat_models.json``; its extra
        arguments are applied together with the flags for ``enable_thinking``.
        When those flags change, the server is restarted so the new mode takes
        effect (llama.cpp only; basalt switches thinking per request).
        """
        configured = path or self.path
        engine = _engine_for(configured)
        model = get_chat_model(configured)
        resolved = engine.resolve_target(configured)
        extra_args = engine.launch_args(model, enable_thinking)
        with self._lock:
            if (
                self.loaded
                and resolved == self._loaded_path
                and engine.name == self._engine.name
                and extra_args == self._loaded_args
            ):
                return self.status()
            # Close a dead launcher too, so its children (basalt's engine)
            # cannot keep holding memory behind a fresh server.
            if self._server is not None:
                self._close_locked()
            self._engine = engine
            self._start_locked(resolved, engine, extra_args, model)
            self._loaded_path = resolved
            self._loaded_args = extra_args
            self.path = configured
        return self.status()

    def _start_locked(
        self,
        path: str,
        engine: ChatEngine,
        extra_args: list,
        model: dict | None,
    ) -> None:
        """Spawn the engine for ``path`` and wait for it to become ready."""
        cmd, workdir = engine.command(path, model, extra_args)

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # Capture the server's output so a startup failure can report the
        # real reason (e.g. an unsupported model architecture) rather than just
        # an exit code. The log is removed when the server is closed.
        self._log_path = os.path.join(
            tempfile.gettempdir(),
            f"{engine.name}_server_{CHAT_SERVER_PORT}.log",
        )
        self._log_file = open(
            self._log_path, "w", encoding="utf-8", errors="replace"
        )
        try:
            self._server = subprocess.Popen(
                cmd,
                cwd=workdir,
                stdout=self._log_file,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
        except OSError as exc:
            self._close_log()
            raise AppError(f"Failed to start {engine.label}: {exc}") from exc

        self._base_url = (
            f"http://{_client_host()}:{CHAT_SERVER_PORT}"
        )
        self._wait_for_server(timeout=engine.health_timeout)

    def _log_tail(self, lines: int = 12) -> str:
        """Return the last few lines of the server's captured output."""
        if not self._log_path:
            return ""
        try:
            with open(
                self._log_path, "r", encoding="utf-8", errors="replace"
            ) as f:
                return "".join(f.readlines()[-lines:]).strip()
        except OSError:
            return ""

    def _close_log(self) -> None:
        """Close and remove the server log file (if any)."""
        log_file, self._log_file = self._log_file, None
        if log_file is not None:
            try:
                log_file.close()
            except OSError:
                pass
        log_path, self._log_path = self._log_path, None
        if log_path and os.path.isfile(log_path):
            try:
                os.remove(log_path)
            except OSError:
                pass

    def _wait_for_server(self, timeout: float = 180.0) -> None:
        """Block until the server answers its health check, or raise."""
        deadline = time.monotonic() + timeout
        health = f"{self._base_url}{self._engine.health_path}"
        while time.monotonic() < deadline:
            if self._server is not None and self._server.poll() is not None:
                code = self._server.returncode
                tail = self._log_tail()
                self._close_locked()
                message = (
                    f"{self._engine.label} exited during startup "
                    f"(code {code})."
                )
                if tail:
                    message += f"\n\n{tail}"
                raise AppError(message)
            try:
                resp = requests.get(
                    health, timeout=2, headers=_auth_headers()
                )
                if resp.status_code == 200:
                    return
            except requests.RequestException:
                pass
            time.sleep(0.3)
        tail = self._log_tail()
        self._close_locked()
        message = (
            f"Timed out waiting for {self._engine.label} to become ready."
        )
        if tail:
            message += f"\n\n{tail}"
        raise AppError(message)

    def _close_locked(self) -> None:
        """Terminate the server and reclaim its memory. Lock must be held."""
        # Interrupt any request that is still streaming.
        self._cancel_event.set()
        proc, self._server = self._server, None
        self._base_url = None
        _terminate_tree(proc)
        self._close_log()
        self._loaded_path = None
        self._loaded_args = []

    def unload(self) -> str:
        """Stop the server and return a status message."""
        with self._lock:
            # Close whenever a launcher was started: it may have died while a
            # child (basalt's engine) is still alive and holding memory.
            if self._server is None:
                return self.status()
            path = self._loaded_path
            self._close_locked()
        return f"Unloaded: {path}" if path else "No model loaded."

    def cancel(self) -> None:
        """Request that the in-flight reply stop streaming.

        The streaming loop polls this flag and closes the HTTP request, which
        also stops the engine from generating the rest of the reply.
        """
        self._cancel_event.set()

    def reset_cancel(self) -> None:
        """Clear a cancel request before starting a new reply."""
        self._cancel_event.clear()

    @property
    def cancelled(self) -> bool:
        """True while the current reply has been asked to stop."""
        return self._cancel_event.is_set()

    def stream(self, messages: list, enable_thinking: bool | None = None):
        """Yield the assistant reply for ``messages``, one chunk at a time.

        ``messages`` is an OpenAI-style list of ``{"role", "content"}`` dicts.
        Yields the **cumulative** reply text (not deltas), which is what the
        dashboard's streaming endpoint forwards to the browser.

        ``enable_thinking`` toggles the reasoning block for models whose chat
        template supports it (e.g. Qwen3.5). ``None`` leaves the model default.
        """
        if not self.loaded:
            self.load()
        # The server clears the flag when a request starts, but it may have
        # been set while the model was loading. Check again so Stop pressed
        # during a lazy load does not start generating anyway.
        if self._cancel_event.is_set():
            return
        yield from self._stream_server(messages, enable_thinking)

    def _stream_server(self, messages: list, enable_thinking: bool | None):
        """Stream a completion, polling ``_cancel_event`` so Stop is responsive.

        The HTTP response is read on a background thread into a queue and the
        generator drains that queue with a short timeout, re-checking the
        cancel flag each time — so a stalled generation can still be aborted
        promptly rather than only at the next token.
        """
        if self._cancel_event.is_set():
            return

        payload: dict = {"messages": messages, "stream": True}
        if enable_thinking is not None:
            payload.update(self._engine.thinking_payload(enable_thinking))
        url = f"{self._base_url}/v1/chat/completions"

        chunks: "queue.Queue[str | None]" = queue.Queue()
        state: dict = {"resp": None, "error": None, "closing": False}
        state_lock = threading.Lock()

        def _close_response() -> None:
            """Close the HTTP response exactly once, from any thread."""
            with state_lock:
                resp = state.get("resp")
                if resp is None or state.get("closed"):
                    return
                state["closed"] = True
            try:
                resp.close()
            except Exception:  # noqa: BLE001
                pass

        def _read() -> None:
            try:
                resp = requests.post(
                    url,
                    json=payload,
                    stream=True,
                    timeout=(10, None),
                    headers=_auth_headers(),
                )
                state["resp"] = resp
                # The servers stream UTF-8, but requests defaults text/*
                # responses that omit a charset to ISO-8859-1, which would
                # mangle non-ASCII characters (e.g. curly quotes). Force UTF-8.
                resp.encoding = "utf-8"
                if resp.status_code != 200:
                    state["error"] = AppError(
                        f"{self._engine.label} error "
                        f"{resp.status_code}: {resp.text}"
                    )
                    return
                for line in resp.iter_lines(decode_unicode=True):
                    if self._cancel_event.is_set():
                        break
                    chunks.put(line)
            except Exception as exc:  # noqa: BLE001
                # A close triggered by cancel() or by the end of the stream is
                # expected, not an error.
                if not self._cancel_event.is_set() and not state["closing"]:
                    state["error"] = exc
            finally:
                # Close from the thread doing the reading. Closing the response
                # from the consumer while urllib3 is still mid-read used to
                # raise "'NoneType' object has no attribute 'readline'" (and can
                # block on Windows).
                _close_response()
                chunks.put(None)

        reader = threading.Thread(
            target=_read, name="chat-server-stream", daemon=True
        )
        reader.start()

        text = ""
        try:
            while not self._cancel_event.is_set():
                try:
                    line = chunks.get(timeout=0.2)
                except queue.Empty:
                    continue
                if line is None:
                    break
                if not line:
                    continue
                if line.startswith("data: "):
                    line = line[len("data: "):]
                if line == "[DONE]":
                    break
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                content = delta.get("content")
                if content:
                    text += content
                    yield text
        finally:
            # Abort the HTTP request so the engine stops generating too.
            state["closing"] = True
            # Give the reader a moment to finish the response on its own: if
            # the server ends the stream normally there is no need to close it
            # from here at all, which avoids the cross-thread race above.
            reader.join(timeout=1.0)
            if reader.is_alive():
                # The server has not finished the response; close it from a
                # helper thread so a blocked close cannot stall the reply.
                threading.Thread(
                    target=_close_response,
                    name="chat-server-close",
                    daemon=True,
                ).start()

        error = state.get("error")
        if error is not None and not self._cancel_event.is_set():
            if isinstance(error, AppError):
                raise error
            message = f"Lost connection to {self._engine.label}: {error}"
            # A load failure ends the basalt server mid-request; its captured
            # output is the only useful explanation.
            if self._server is not None and self._server.poll() is not None:
                tail = self._log_tail()
                if tail:
                    message += f"\n\n{tail}"
            raise AppError(message)
