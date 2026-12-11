"""Chat engine registry: everything that differs between local servers.

The Chat tab talks to an OpenAI-compatible server and does not care which
binary provides it. Each engine supplies the differences in one small class:

* how a configured model value becomes the file to launch
  (``resolve_target``);
* the launch command and working directory (``command``);
* per-model extra flags, including thinking-mode flags (``launch_args``);
* how the thinking toggle is sent with a request (``thinking_payload``);
* how long to wait for the health probe, and what to call the engine in the
  UI (``health_timeout``, ``label``).

Adding an engine means subclassing :class:`ChatEngine`, registering an
instance in ``ENGINES`` and using its name in ``chat_models.json``
(``engine``).
"""

import os

from .config import (
    CHAT_API_KEY,
    CHAT_BASALT_PATH,
    CHAT_CHAT_FORMAT,
    CHAT_HOST,
    CHAT_LLAMACPP_PATH,
    CHAT_N_CTX,
    CHAT_N_GPU_LAYERS,
    CHAT_N_THREADS,
    CHAT_SERVER_PORT,
)
from .errors import AppError

# Hosts that only reach this machine. Anything else needs an API key.
_LOOPBACK_HOSTS = {"", "127.0.0.1", "localhost", "::1"}


def _is_loopback(host: str) -> bool:
    return (host or "").strip().lower() in _LOOPBACK_HOSTS


class ChatEngine:
    """Base class for an OpenAI-compatible chat server.

    Subclasses override the launch command and anything else that differs;
    the defaults suit a server that takes a model file and speaks the
    standard ``/v1/chat/completions`` API.
    """

    # Registry key, used in configs and in log file names.
    name = ""
    # Human-readable name for the Chat view and error messages.
    label = ""
    # Health probe used while the server starts.
    health_path = "/health"
    # Seconds to wait for the server to report ready (a large model pack can
    # take minutes to load).
    health_timeout = 180.0
    # True when the thinking toggle changes the launch flags, so the server
    # has to restart for the mode to change (llama.cpp); False when it is a
    # per-request field (basalt).
    launch_thinking = False
    # Value the API reports as its model name when the entry does not set
    # one. Only engines that expose the name use it.
    default_api_name = ""

    def expand_path(self, value: str) -> str:
        """Expand ``~`` and trim a configured path."""
        return os.path.expanduser((value or "").strip())

    def resolve_target(self, configured: str) -> str:
        """Resolve a configured ``path`` to the file the server is given."""
        target = self.expand_path(configured)
        if not os.path.isfile(target):
            raise AppError(f"{self.label} model file not found: {target}")
        return target

    def command(
        self, target: str, model: dict | None, extra_args: list
    ) -> tuple[list, str | None]:
        """Return ``(argv, cwd)`` that starts the server for ``target``.

        ``extra_args`` (the entry's ``args``) are appended last so a model can
        override the defaults.
        """
        raise NotImplementedError

    def launch_args(self, model: dict | None, enable_thinking: bool) -> list:
        """Return the extra launch flags for a model and thinking mode."""
        if not model:
            return []
        args = list(model["args"])
        if self.launch_thinking:
            args += (
                model["thinking_args"]
                if enable_thinking
                else model["non_thinking_args"]
            )
        return args

    def thinking_payload(self, enable_thinking: bool) -> dict:
        """Return request fields that switch thinking for this engine."""
        return {}

    def default_multimodal(self, model: dict) -> bool:
        """Whether image attachments are offered when the entry is silent."""
        return False


class LlamaEngine(ChatEngine):
    """llama.cpp's ``llama-server`` with a GGUF file or folder."""

    name = "llama"
    label = "llama-server"
    launch_thinking = True

    def resolve_target(self, configured: str) -> str:
        path = self.expand_path(configured)
        if os.path.isdir(path):
            ggufs = sorted(
                name
                for name in os.listdir(path)
                if name.lower().endswith(".gguf")
            )
            if not ggufs:
                raise AppError(f"No .gguf file found in folder: {path}")
            path = os.path.join(path, ggufs[0])
        return super().resolve_target(path)

    def command(
        self, target: str, model: dict | None, extra_args: list
    ) -> tuple[list, str | None]:
        server_path = self.expand_path(CHAT_LLAMACPP_PATH)
        if not server_path or not os.path.isfile(server_path):
            raise AppError(
                "llama-server not found. Set `chat_llamacpp_path` in "
                "configs/constants.json to your llama-server executable."
            )

        cmd = [
            server_path,
            "-m", target,
            "-ngl", str(CHAT_N_GPU_LAYERS),
            "-c", str(CHAT_N_CTX),
            "--host", CHAT_HOST,
            "--port", str(CHAT_SERVER_PORT),
            "--jinja",
        ]
        if CHAT_API_KEY:
            cmd += ["--api-key", CHAT_API_KEY]
        if CHAT_N_THREADS:
            cmd += ["--threads", str(CHAT_N_THREADS)]
        if CHAT_CHAT_FORMAT:
            cmd += ["--chat-template", str(CHAT_CHAT_FORMAT)]

        # Multimodal models need their projector passed via --mmproj.
        mmproj = (model or {}).get("mmproj", "")
        if mmproj:
            mmproj = self.expand_path(mmproj)
            if not os.path.isfile(mmproj):
                raise AppError(f"mmproj file not found: {mmproj}")
            cmd += ["--mmproj", mmproj]

        cmd += extra_args
        return cmd, os.path.dirname(server_path) or None

    def thinking_payload(self, enable_thinking: bool) -> dict:
        return {
            "chat_template_kwargs": {
                "enable_thinking": bool(enable_thinking)
            }
        }

    def default_multimodal(self, model: dict) -> bool:
        return bool((model or {}).get("mmproj"))


class BasaltEngine(ChatEngine):
    """The basalt release binary serving a ``.basalt`` model pack."""

    name = "basalt"
    label = "Basalt"
    # Covers the Python server starting up. The model may still be loading
    # after /health answers; requests wait for it (basalt queues them).
    health_timeout = 900.0
    default_api_name = "basalt"

    def resolve_target(self, configured: str) -> str:
        # Mirror llama-server's folder support: a directory may hold one pack.
        path = self.expand_path(configured)
        if os.path.isdir(path):
            packs = sorted(
                name
                for name in os.listdir(path)
                if name.lower().endswith(".basalt")
            )
            if not packs:
                raise AppError(f"No .basalt file found in folder: {path}")
            path = os.path.join(path, packs[0])
        return super().resolve_target(path)

    def command(
        self, target: str, model: dict | None, extra_args: list
    ) -> tuple[list, str | None]:
        server_path = self.expand_path(CHAT_BASALT_PATH)
        if not server_path or not os.path.isfile(server_path):
            raise AppError(
                "basalt not found. Set `chat_basalt_path` in "
                "configs/constants.json to the basalt executable "
                "(basalt/bin/basalt.exe)."
            )
        if not _is_loopback(CHAT_HOST) and not CHAT_API_KEY:
            raise AppError(
                "basalt requires an API key when it listens beyond "
                "127.0.0.1. Set `chat_api_key` in configs/constants.json "
                "(and the same key in OpenCode), or set `chat_host` back to "
                "127.0.0.1."
            )

        cmd = [
            server_path,
            "serve",
            target,
            # The name the OpenAI API reports. External clients (OpenCode)
            # send it as their model id, so it must not change per pack.
            "--alias",
            str((model or {}).get("api_name") or self.default_api_name),
            "--host", CHAT_HOST,
            "--port", str(CHAT_SERVER_PORT),
            "--max-context", str(CHAT_N_CTX),
        ]
        # `--health-loading 503` would make /health mean "weights loaded", but
        # it is missing from older basalt builds (they reject it as an unknown
        # engine flag), so the server is considered ready when it answers and
        # the first request waits for the load, as basalt documents.
        if CHAT_API_KEY:
            cmd += ["--api-key", CHAT_API_KEY]
        cmd += extra_args
        # `basalt serve` changes into its own archive folder before it starts
        # the Python server, so the working directory only needs to be valid.
        return cmd, os.path.dirname(server_path) or None

    def thinking_payload(self, enable_thinking: bool) -> dict:
        # basalt switches thinking per request; the top-level field wins over
        # chat_template_kwargs when both are sent.
        return {"enable_thinking": bool(enable_thinking)}


# Registry key -> engine instance. The first entry is the fallback.
ENGINES = {
    LlamaEngine.name: LlamaEngine(),
    BasaltEngine.name: BasaltEngine(),
}
ENGINE_NAMES = tuple(ENGINES)


def get_engine(name: str) -> ChatEngine:
    """Return the engine registered under ``name``, or llama-server."""
    return ENGINES.get(str(name or "").strip().lower(), ENGINES["llama"])
