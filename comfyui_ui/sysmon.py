"""Measure how much a generation writes to physical disk.

The SSD wear caused by a run is the number of bytes written during it, not how
much of the page file is occupied at the end: a page can be written out once
and stay put, while churn can write the same amount with flat occupancy.  This
module samples the system-wide disk write counter (which includes page-file
writeback performed by the memory manager) and, when it can find ComfyUI's
process, that process's own file writes for attribution.

Sampling only runs while a job is in flight.  Everything is best-effort: if
``psutil`` is missing or a counter is unavailable the monitor reports nothing
and generation is unaffected.
"""

import os
import socket
import threading
import time
from typing import Callable, Optional
from urllib.parse import urlparse

from .config import (
    COMFY_MAIN,
    COMFY_URL,
    GENERATION_DISK_ALERT_MB,
    GENERATION_RESOURCE_SAMPLE_MS,
)

try:  # psutil is optional so an un-reinstalled environment still starts.
    import psutil
except ImportError:  # pragma: no cover - exercised by installs without it
    psutil = None  # type: ignore[assignment]

_BYTES_PER_MB = 1024 * 1024
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}


def _is_local_url(url: str) -> bool:
    """True when ``url`` points at this machine, so local counters apply."""
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return False
    if host in _LOCAL_HOSTS:
        return True
    if host == socket.gethostname().lower():
        return True
    try:
        addresses = {
            info[4][0]
            for info in socket.getaddrinfo(socket.gethostname(), None)
        }
    except OSError:
        return False
    return host in addresses


def _find_comfy_pid(managed_pid: Optional[Callable[[], Optional[int]]]) -> Optional[int]:
    """Locate the ComfyUI process: managed child, port listener or cmdline."""
    if managed_pid is not None:
        try:
            pid = managed_pid()
        except Exception:  # noqa: BLE001 - discovery must never break a run
            pid = None
        if pid:
            return int(pid)

    # A remote ComfyUI's process is not local, so attribution is impossible.
    if not _is_local_url(COMFY_URL):
        return None

    parsed = urlparse(COMFY_URL)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        for connection in psutil.net_connections(kind="inet"):
            if (
                connection.status == psutil.CONN_LISTEN
                and connection.laddr
                and connection.laddr.port == port
                and connection.pid
            ):
                return int(connection.pid)
    except Exception:  # noqa: BLE001 - access denied on some Windows setups
        pass

    target = os.path.basename(COMFY_MAIN).lower() if COMFY_MAIN else "main.py"
    try:
        for process in psutil.process_iter(["pid", "name", "cmdline"]):
            command = " ".join(process.info.get("cmdline") or []).lower()
            if target in command and "comfy" in command:
                return int(process.info["pid"])
    except Exception:  # noqa: BLE001 - process list can race with exits
        pass
    return None


class DiskWriteMonitor:
    """Sample disk writes for the lifetime of one generation."""

    def __init__(
        self,
        managed_pid: Optional[Callable[[], Optional[int]]] = None,
    ) -> None:
        self._managed_pid = managed_pid
        self._interval = max(0.5, GENERATION_RESOURCE_SAMPLE_MS / 1000.0)
        self._alert_bytes: Optional[int] = (
            GENERATION_DISK_ALERT_MB * _BYTES_PER_MB
            if GENERATION_DISK_ALERT_MB > 0
            else None
        )
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._available = psutil is not None
        self._started = 0.0
        self._finished = 0.0
        self._stopped = False
        self._baseline = 0
        self._last_write = 0
        self._last_time = 0.0
        self._write_total = 0
        self._peak_rate = 0.0
        self._process = None
        self._process_baseline: Optional[int] = None
        self._process_write: Optional[int] = None

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        """Capture baselines and begin sampling on a daemon thread."""
        if not self._available:
            return
        try:
            counters = psutil.disk_io_counters()
        except Exception:  # noqa: BLE001 - metrics are best-effort
            self._available = False
            return
        if counters is None:
            self._available = False
            return

        now = time.monotonic()
        self._started = now
        self._last_time = now
        self._baseline = int(counters.write_bytes)
        self._last_write = self._baseline
        self._write_total = 0
        self._capture_process()

        self._thread = threading.Thread(
            target=self._loop,
            name="opensail-disk-monitor",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        """Stop sampling and take a final reading, so the total is exact."""
        if not self._available or not self._started or self._stopped:
            return
        self._stopped = True
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(1.0, self._interval + 0.5))
        self._sample()
        with self._lock:
            self._finished = time.monotonic()

    # -- sampling ----------------------------------------------------------

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            self._sample()

    def _sample(self) -> None:
        try:
            counters = psutil.disk_io_counters()
        except Exception:  # noqa: BLE001 - keep the last good reading
            counters = None
        now = time.monotonic()
        with self._lock:
            if counters is not None:
                written = int(counters.write_bytes)
                total = written - self._baseline
                # Defend against a counter reset rather than reporting spikes.
                self._write_total = max(0, total)
                elapsed = now - self._last_time
                if elapsed > 0:
                    rate = max(0.0, (written - self._last_write) / elapsed)
                    if rate > self._peak_rate:
                        self._peak_rate = rate
                self._last_write = written
                self._last_time = now
            self._sample_process()

    def _capture_process(self) -> None:
        """Remember ComfyUI's I/O counter baseline, if it can be found."""
        if not self._available:
            return
        pid = _find_comfy_pid(self._managed_pid)
        if not pid:
            return
        try:
            process = psutil.Process(pid)
            counters = process.io_counters()
        except Exception:  # noqa: BLE001 - access is not guaranteed
            return
        self._process = process
        self._process_baseline = int(counters.write_bytes)
        self._process_write = 0

    def _sample_process(self) -> None:
        if self._process is None or self._process_baseline is None:
            return
        try:
            if not self._process.is_running():
                self._process = None
                return
            written = int(self._process.io_counters().write_bytes)
        except Exception:  # noqa: BLE001 - the process may have exited
            self._process = None
            return
        self._process_write = max(0, written - self._process_baseline)

    # -- reporting ---------------------------------------------------------

    def snapshot(self) -> Optional[dict]:
        """Return the current totals, or None when monitoring is unavailable."""
        with self._lock:
            if not self._started:
                return None
            end = self._finished or time.monotonic()
            elapsed = max(0.0, end - self._started)
            written = self._write_total
            process = self._process_write or 0
            # Physical counters only advance once the OS flushes its cache, so
            # a short run can report fewer bytes than the process wrote. Use
            # the larger figure as the best available estimate.
            total = max(written, process)
            return {
                "write_bytes": int(written),
                "total_write_bytes": int(total),
                "write_rate": round(total / elapsed, 1) if elapsed else 0.0,
                "peak_write_rate": round(self._peak_rate, 1),
                "process_write_bytes": self._process_write,
                "elapsed_ms": int(elapsed * 1000),
                "alert": self._alert_bytes is not None
                and total >= self._alert_bytes,
                "alert_mb": GENERATION_DISK_ALERT_MB,
            }
