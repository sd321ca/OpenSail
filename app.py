"""Entry point for the OpenSail dashboard.

Run with ``python app.py`` and visit http://127.0.0.1:7860. If
``configs/certs/cert.pem`` and ``configs/certs/key.pem`` exist, the app serves
HTTPS instead.
"""

import os
import subprocess
import sys

import uvicorn

from comfyui_ui.config import (
    BASE_DIR,
    SERVER_NAME,
    SERVER_PORT,
    SERVER_SSL_CERTFILE,
    SERVER_SSL_KEYFILE,
)
from comfyui_ui.server import app


def _resolve_path(path: str) -> str:
    """Expand ``~`` and make relative certificate paths project-relative."""
    path = os.path.expanduser((path or "").strip())
    if path and not os.path.isabs(path):
        path = os.path.join(BASE_DIR, path)
    return path


def _ssl_paths() -> tuple[str | None, str | None]:
    """Return the certificate/key paths when both files exist, else None."""
    certfile = _resolve_path(SERVER_SSL_CERTFILE)
    keyfile = _resolve_path(SERVER_SSL_KEYFILE)
    cert_exists = bool(certfile) and os.path.isfile(certfile)
    key_exists = bool(keyfile) and os.path.isfile(keyfile)
    if cert_exists and key_exists:
        return certfile, keyfile
    if cert_exists != key_exists:
        print(
            "TLS certificate/key pair is incomplete; serving HTTP. "
            f"Looked for: {certfile} and {keyfile}"
        )
    return None, None


def _relaunch() -> None:
    """Replace the current process with a fresh OpenSail interpreter.

    A restart has to re-import the configuration modules, so re-running the
    same uvicorn app in-process would keep the old settings. ``execv`` keeps
    the working directory, environment and console, and only runs after the
    old server has shut down and released its port.
    """
    script = os.path.abspath(__file__)
    args = [sys.executable, script, *sys.argv[1:]]
    print("Restarting OpenSail...")
    try:
        os.execv(sys.executable, args)
    except OSError as exc:
        # ``execv`` can be unavailable in unusual environments; start the
        # replacement as a child and let this process exit instead.
        print(f"Could not replace the process ({exc}); starting a new one.")
        subprocess.Popen(args, cwd=os.getcwd())


def main() -> None:
    port = int(SERVER_PORT)
    certfile, keyfile = _ssl_paths()
    scheme = "https" if certfile else "http"
    print(f"OpenSail is running at {scheme}://127.0.0.1:{port}")
    while True:
        config = uvicorn.Config(
            app,
            host=str(SERVER_NAME),
            port=port,
            log_level="info",
            ssl_certfile=certfile,
            ssl_keyfile=keyfile,
            # Do not let an open chat or speech stream hold the restart
            # hostage; the client reconnects on the next page load.
            timeout_graceful_shutdown=5,
        )
        server = uvicorn.Server(config)
        app.state.uvicorn_server = server
        app.state.restart_requested = False
        server.run()
        if not getattr(app.state, "restart_requested", False):
            break
        _relaunch()
        break


if __name__ == "__main__":
    main()
