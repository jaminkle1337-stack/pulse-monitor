#!/usr/bin/env python3
"""Pulse — a tiny local real-time system monitor.

Standard-library HTTP server + Server-Sent Events. psutil supplies the
cross-platform system metrics. The UI is plain HTML/CSS/JS.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

# pythonw.exe (used by the Desktop launcher) starts with no stdio streams.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

ROOT = Path(__file__).resolve().parent
VENDOR = ROOT / "vendor"
if VENDOR.is_dir():
    sys.path.insert(0, str(VENDOR))

try:
    import psutil
except ImportError as exc:  # pragma: no cover - friendly setup message
    raise SystemExit(
        "psutil is required. Install it with: pip install -r requirements.txt"
    ) from exc


STATIC_DIR = ROOT / "static"
PING_TARGETS = ("google.com", "deepseek.com", "8.8.8.8")
MAX_PROCESSES = 5
PING_INTERVAL = 2.5
ICMP_RETRY_AFTER = 120.0
CREATE_NO_WINDOW = 0x08000000
GPU_INTERVAL_NVIDIA = 2.0
GPU_INTERVAL_WMI = 5.0
GPU_INTERVAL_RETRY = 10.0

STATIC_ROUTES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/static/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _run_ping(ip: str) -> tuple[float | None, str | None]:
    """Return ICMP round-trip time in ms, or (None, error)."""
    if os.name == "nt":
        command = ["ping", "-n", "1", "-w", "1200", ip]
        creationflags = CREATE_NO_WINDOW
    else:
        command = ["ping", "-c", "1", "-W", "1", ip]
        creationflags = 0

    try:
        completed = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=3.0,
            creationflags=creationflags,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)

    encoding = "oem" if os.name == "nt" else "utf-8"
    try:
        output = completed.stdout.decode(encoding, errors="replace")
    except LookupError:
        output = completed.stdout.decode("utf-8", errors="replace")

    if completed.returncode == 0:
        # English "time=12ms" / "time<1ms"; Russian "время=12мс".
        match = re.search(
            r"[=<]\s*(\d+(?:[.,]\d+)?)\s*(?:ms|мс)", output, re.IGNORECASE
        )
        if match:
            return float(match.group(1).replace(",", ".")), None

    return None, "ICMP unavailable"


def _tcp_ping(ip: str, port: int) -> tuple[float | None, str | None]:
    """Fallback latency: time to complete a TCP handshake."""
    started = time.perf_counter()
    try:
        with socket.create_connection((ip, port), timeout=1.5):
            elapsed = (time.perf_counter() - started) * 1000.0
        return round(elapsed, 1), None
    except OSError as exc:
        return None, str(exc)


def _cpu_model() -> str:
    if os.name == "nt":
        try:
            import winreg

            key_path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
                value = str(winreg.QueryValueEx(key, "ProcessorNameString")[0])
            return " ".join(value.split()) or "CPU"
        except (OSError, ImportError):
            pass
    return platform.processor() or platform.machine() or "CPU"


def _os_label() -> str:
    if sys.platform.startswith("win"):
        try:
            build = int(platform.version().split(".")[-1])
            return "Windows 11" if build >= 22000 else f"Windows {platform.release()}"
        except ValueError:
            return f"Windows {platform.release()}"
    if sys.platform == "darwin":
        return f"macOS {platform.mac_ver()[0]}"
    return f"{platform.system()} {platform.release()}".strip()


def _round(value: float, digits: int = 1) -> float:
    return round(float(value), digits)


def _to_float(value) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _to_int(value) -> int | None:
    number = _to_float(value)
    return int(number) if number is not None else None


def _gpu_vendor(name: str) -> str:
    upper = name.upper()
    if "NVIDIA" in upper:
        return "NVIDIA"
    if "AMD" in upper or "RADEON" in upper:
        return "AMD"
    if "INTEL" in upper or "ARC" in upper or "IRIS" in upper or "UHD" in upper:
        return "Intel"
    return "GPU"


def _find_nvidia_smi() -> str | None:
    candidates = [
        shutil.which("nvidia-smi"),
        os.path.join(
            os.environ.get("SystemRoot", r"C:\Windows"),
            "System32",
            "nvidia-smi.exe",
        ),
        r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
    ]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def _find_powershell() -> str | None:
    if os.name != "nt":
        return None
    candidates = [
        shutil.which("powershell"),
        os.path.join(
            os.environ.get("SystemRoot", r"C:\Windows"),
            "System32",
            "WindowsPowerShell",
            "v1.0",
            "powershell.exe",
        ),
    ]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


# ---------------------------------------------------------------------------
# Network latency probes
# ---------------------------------------------------------------------------


class NetworkMonitor:
    """One lightweight worker per target; ICMP first, TCP 443/80 as fallback."""

    def __init__(self, targets: tuple[str, ...], stop_event: threading.Event) -> None:
        self._targets = targets
        self._stop = stop_event
        self._lock = threading.Lock()
        self._retry_icmp = {host: 0.0 for host in targets}
        self._results: dict[str, dict] = {
            host: {
                "host": host,
                "ip": None,
                "latency_ms": None,
                "status": "pending",
                "method": None,
                "error": None,
            }
            for host in targets
        }

    def start(self) -> None:
        for host in self._targets:
            threading.Thread(
                target=self._worker,
                args=(host,),
                name=f"ping-{host}",
                daemon=True,
            ).start()

    def _worker(self, host: str) -> None:
        while not self._stop.is_set():
            started = time.monotonic()
            result = self._measure(host)
            with self._lock:
                self._results[host] = result
            elapsed = time.monotonic() - started
            self._stop.wait(max(0.5, PING_INTERVAL - elapsed))

    def _measure(self, host: str) -> dict:
        result = {
            "host": host,
            "ip": None,
            "latency_ms": None,
            "status": "offline",
            "method": None,
            "error": None,
        }

        try:
            ip = socket.gethostbyname(host)
        except OSError as exc:
            result["status"] = "dns"
            result["error"] = str(exc)
            return result

        result["ip"] = ip
        now = time.monotonic()

        if now >= self._retry_icmp[host]:
            latency, error = _run_ping(ip)
            if latency is not None:
                result.update(
                    latency_ms=latency, status="ok", method="icmp", error=None
                )
                return result
            self._retry_icmp[host] = now + ICMP_RETRY_AFTER
            result["error"] = error

        # ICMP is blocked on some networks (and in sandboxes); a TCP handshake
        # is a useful, honest substitute as long as the UI labels it as such.
        for port in (443, 80):
            latency, error = _tcp_ping(ip, port)
            if latency is not None:
                result.update(
                    latency_ms=latency,
                    status="ok",
                    method="tcp",
                    error=None,
                )
                return result
            result["error"] = error

        return result

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [dict(self._results[host]) for host in self._targets]


# ---------------------------------------------------------------------------
# GPU metrics
# ---------------------------------------------------------------------------


class GpuMonitor:
    """Poll NVIDIA's CLI or Windows WMI; never install extra libraries."""

    _WMI_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$gpus = @(Get-CimInstance Win32_VideoController | Where-Object {
    $_.Name -and $_.Name -notmatch 'Microsoft Basic|Remote|Virtual|VMware|Parsec|DisplayLink'
})
if ($gpus.Count -eq 0) {
    [pscustomobject]@{ available = $false; note = 'no-gpu' } | ConvertTo-Json -Compress
    exit 0
}
$classRoot = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
$keys = @(Get-ChildItem $classRoot | Where-Object { $_.PSChildName -match '^\d{4}$' })
$candidates = @()
foreach ($gpu in $gpus) {
    $total = 0
    foreach ($key in $keys) {
        $props = Get-ItemProperty $key.PSPath
        if ($props.DriverDesc -eq $gpu.Name -and $props.'HardwareInformation.qwMemorySize') {
            $total = [int64]$props.'HardwareInformation.qwMemorySize'
            break
        }
    }
    if ($total -le 0 -and $gpu.AdapterRAM) { $total = [int64]$gpu.AdapterRAM }
    $candidates += [pscustomobject]@{ Name = [string]$gpu.Name; Total = $total }
}
$gpu = $candidates | Sort-Object Total -Descending | Select-Object -First 1
$vendor = 'GPU'
if ($gpu.Name -match 'NVIDIA') { $vendor = 'NVIDIA' }
elseif ($gpu.Name -match 'AMD|Radeon') { $vendor = 'AMD' }
elseif ($gpu.Name -match 'Intel|Arc|Iris|UHD') { $vendor = 'Intel' }
$engines = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine)
$util = $null
if ($engines.Count -gt 0) {
    $sum = ($engines | Where-Object { $_.Name -match 'engtype_3D' } | Measure-Object -Property UtilizationPercentage -Sum).Sum
    if ($null -ne $sum) { $util = [math]::Round([math]::Min(100, [double]$sum), 1) }
}
$mem = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory)
$used = $null
if ($mem.Count -gt 0) {
    $max = ($mem | Measure-Object -Property DedicatedUsage -Maximum).Maximum
    if ($null -ne $max) { $used = [int64]$max }
}
$totalValue = $null
if ($gpu.Total -gt 0) { $totalValue = [int64]$gpu.Total }
[pscustomobject]@{
    available = $true
    name = $gpu.Name
    vendor = $vendor
    utilization = $util
    temperature = $null
    vram_used = $used
    vram_total = $totalValue
    source = 'WMI'
    count = $gpus.Count
} | ConvertTo-Json -Compress
"""

    def __init__(self, stop_event: threading.Event) -> None:
        self._stop = stop_event
        self._lock = threading.Lock()
        self._smi = _find_nvidia_smi()
        self._powershell = _find_powershell()
        if self._smi:
            self._mode = "nvidia"
            self._interval = GPU_INTERVAL_NVIDIA
        elif self._powershell:
            self._mode = "wmi"
            self._interval = GPU_INTERVAL_WMI
        else:
            self._mode = "unsupported"
            self._interval = GPU_INTERVAL_RETRY
        self._state = {
            "available": None,
            "name": None,
            "vendor": None,
            "utilization": None,
            "temperature": None,
            "vram_used": None,
            "vram_total": None,
            "source": None,
            "count": 0,
            "note": "Определение видеокарты…",
        }

    def start(self) -> None:
        threading.Thread(target=self._loop, name="gpu-sampler", daemon=True).start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                state = self._read()
            except Exception as exc:
                state = self._unavailable(
                    f"Датчики GPU недоступны: {self._short_error(exc)}"
                )
                self._interval = GPU_INTERVAL_RETRY
            with self._lock:
                self._state = state
            self._stop.wait(max(1.0, self._interval))

    def _read(self) -> dict:
        errors: list[str] = []

        if self._mode == "nvidia" and self._smi:
            try:
                state = self._read_nvidia()
                self._interval = GPU_INTERVAL_NVIDIA
                return state
            except Exception as exc:
                errors.append(self._short_error(exc))
                self._mode = "wmi" if self._powershell else "unsupported"

        if self._mode == "wmi" and self._powershell:
            try:
                state = self._read_wmi()
                self._interval = GPU_INTERVAL_WMI
                return state
            except Exception as exc:
                errors.append(self._short_error(exc))

        self._interval = GPU_INTERVAL_RETRY
        detail = f": {'; '.join(errors[:2])}" if errors else ""
        return self._unavailable(f"Датчики GPU недоступны{detail}")

    def _read_nvidia(self) -> dict:
        assert self._smi is not None
        command = [
            self._smi,
            "--query-gpu=index,name,utilization.gpu,temperature.gpu,memory.used,memory.total",
            "--format=csv,noheader,nounits",
        ]
        completed = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5.0,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
        if completed.returncode != 0:
            message = (completed.stderr or completed.stdout).decode(
                "utf-8", errors="replace"
            )
            raise RuntimeError(message.strip() or "nvidia-smi returned an error")

        text = completed.stdout.decode("utf-8", errors="replace")
        rows = [
            row
            for row in csv.reader(text.splitlines())
            if row and any(field.strip() for field in row)
        ]
        if not rows:
            raise RuntimeError("nvidia-smi did not report a GPU")
        if len(rows[0]) < 6:
            raise RuntimeError("unexpected nvidia-smi output")

        row = rows[0]
        name = row[1].strip() or "NVIDIA GPU"
        utilization = _to_float(row[2])
        temperature = _to_float(row[3])
        used_mib = _to_int(row[4])
        total_mib = _to_int(row[5])

        if utilization is not None:
            utilization = _round(min(100.0, max(0.0, utilization)), 1)
        if temperature is not None:
            temperature = _round(temperature, 1)

        note_parts = ["nvidia-smi"]
        if temperature is None:
            note_parts.append("температура н/д")
        if utilization is None:
            note_parts.append("загрузка н/д")

        return {
            "available": True,
            "name": name,
            "vendor": _gpu_vendor(name),
            "utilization": utilization,
            "temperature": temperature,
            "vram_used": used_mib * 1024**2 if used_mib is not None else None,
            "vram_total": total_mib * 1024**2 if total_mib is not None else None,
            "source": "nvidia-smi",
            "count": len(rows),
            "note": " · ".join(note_parts),
        }

    def _read_wmi(self) -> dict:
        assert self._powershell is not None
        completed = subprocess.run(
            [
                self._powershell,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                self._WMI_SCRIPT,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=9.0,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
        text = completed.stdout.decode("utf-8", errors="replace")
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end < start:
            message = completed.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(message or "PowerShell/WMI did not return GPU data")

        payload = json.loads(text[start : end + 1])
        if not payload.get("available"):
            return self._unavailable("Видеокарта не найдена через WMI")

        name = str(payload.get("name") or "").strip()
        if not name:
            return self._unavailable("WMI не вернул модель видеокарты")

        utilization = _to_float(payload.get("utilization"))
        if utilization is not None:
            utilization = _round(min(100.0, max(0.0, utilization)), 1)
        temperature = _to_float(payload.get("temperature"))
        vram_used = _to_int(payload.get("vram_used"))
        vram_total = _to_int(payload.get("vram_total"))
        if vram_total is not None and vram_total <= 0:
            vram_total = None

        note_parts = ["WMI"]
        if temperature is None:
            note_parts.append("температура н/д")
        if utilization is None:
            note_parts.append("загрузка н/д")
        if vram_used is None:
            note_parts.append("VRAM н/д")

        return {
            "available": True,
            "name": name,
            "vendor": str(payload.get("vendor") or _gpu_vendor(name)),
            "utilization": utilization,
            "temperature": temperature,
            "vram_used": vram_used,
            "vram_total": vram_total,
            "source": str(payload.get("source") or "WMI"),
            "count": _to_int(payload.get("count")) or 0,
            "note": " · ".join(note_parts),
        }

    @staticmethod
    def _unavailable(note: str) -> dict:
        return {
            "available": False,
            "name": None,
            "vendor": None,
            "utilization": None,
            "temperature": None,
            "vram_used": None,
            "vram_total": None,
            "source": None,
            "count": 0,
            "note": note,
        }

    @staticmethod
    def _short_error(exc: Exception) -> str:
        message = " ".join(str(exc).split())
        return message[:180] or exc.__class__.__name__

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._state)


# ---------------------------------------------------------------------------
# System metrics
# ---------------------------------------------------------------------------


class SystemMonitor:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._snapshot: dict = {}
        self._seq = 0
        self._prev_wall = time.monotonic()
        self._prev_proc_cpu: dict[tuple[int, float], float] = {}
        self._total_memory = psutil.virtual_memory().total
        self._cores = psutil.cpu_count(logical=True) or 1
        self._cores_physical = psutil.cpu_count(logical=False) or self._cores
        self._host = socket.gethostname()
        self._os = _os_label()
        self._cpu_model = _cpu_model()
        self._boot_time = psutil.boot_time()
        self._network = NetworkMonitor(PING_TARGETS, self._stop)
        self._gpu = GpuMonitor(self._stop)

        # Prime psutil's CPU counters so the first sample is meaningful.
        psutil.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None, percpu=True)
        self._collect()

    def start(self) -> None:
        self._network.start()
        self._gpu.start()
        threading.Thread(
            target=self._loop, name="metrics-sampler", daemon=True
        ).start()

    def stop(self) -> None:
        self._stop.set()

    @property
    def stop_event(self) -> threading.Event:
        return self._stop

    def _loop(self) -> None:
        while not self._stop.wait(1.0):
            try:
                self._collect()
            except Exception as exc:  # keep the monitor alive
                print(f"[pulse] metrics error: {exc}", file=sys.stderr, flush=True)

    def _collect(self) -> None:
        wall = time.time()
        monotonic_now = time.monotonic()
        memory = psutil.virtual_memory()
        total_cpu = _round(psutil.cpu_percent(interval=None), 1)
        per_core = [
            _round(value, 1)
            for value in psutil.cpu_percent(interval=None, percpu=True)
        ]
        processes, process_count = self._sample_processes(
            monotonic_now, memory.total
        )

        snapshot = {
            "ts": int(wall * 1000),
            "seq": self._seq,
            "system": {
                "hostname": self._host,
                "os": self._os,
                "cpu_model": self._cpu_model,
                "uptime_sec": max(0, int(wall - self._boot_time)),
                "boot_time": int(self._boot_time),
            },
            "cpu": {
                "percent": total_cpu,
                "cores": self._cores,
                "physical_cores": self._cores_physical,
                "per_core": per_core,
            },
            "memory": {
                "total": memory.total,
                "used": memory.total - memory.available,
                "available": memory.available,
                "percent": _round(memory.percent, 1),
            },
            "disks": self._disks(),
            "processes": processes,
            "process_count": process_count,
            "pings": self._network.snapshot(),
            "gpu": self._gpu.snapshot(),
        }

        with self._lock:
            self._seq += 1
            snapshot["seq"] = self._seq
            self._snapshot = snapshot

    def _sample_processes(
        self, now: float, total_memory: int
    ) -> tuple[list[dict], int]:
        elapsed = max(now - self._prev_wall, 0.25)
        current_cpu: dict[tuple[int, float], float] = {}
        rows: list[dict] = []

        for proc in psutil.process_iter():
            try:
                pid = proc.pid
                if pid == 0:  # System Idle Process is not a workload
                    continue
                with proc.oneshot():
                    name = proc.name() or f"PID {pid}"
                    created = float(proc.create_time())
                    cpu_times = proc.cpu_times()
                    try:
                        rss = float(proc.memory_info().rss)
                    except psutil.Error:
                        rss = 0.0
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            except OSError:
                continue

            cpu_total = float(cpu_times.user + cpu_times.system)
            key = (pid, created)
            previous = self._prev_proc_cpu.get(key)
            if previous is None:
                cpu_percent = 0.0
            else:
                delta = max(0.0, cpu_total - previous)
                cpu_percent = min(
                    100.0, delta / elapsed / self._cores * 100.0
                )

            current_cpu[key] = cpu_total
            rows.append(
                {
                    "pid": pid,
                    "name": name,
                    "cpu": _round(cpu_percent, 1),
                    "mem_mb": _round(rss / (1024 * 1024), 1),
                    "mem_percent": _round(
                        (rss / total_memory * 100.0) if total_memory else 0.0, 2
                    ),
                }
            )

        self._prev_proc_cpu = current_cpu
        self._prev_wall = now
        rows.sort(key=lambda item: (-item["cpu"], -item["mem_mb"]))
        return rows[:MAX_PROCESSES], len(rows)

    @staticmethod
    def _disks() -> list[dict]:
        disks: list[dict] = []
        seen: set[str] = set()
        for partition in psutil.disk_partitions(all=False):
            mount = partition.mountpoint
            if not mount or mount in seen:
                continue
            seen.add(mount)
            try:
                usage = psutil.disk_usage(mount)
            except (OSError, PermissionError):
                continue
            name = os.path.basename(mount.rstrip("\\/")) or mount
            disks.append(
                {
                    "mount": mount,
                    "name": name,
                    "fstype": partition.fstype or "—",
                    "total": usage.total,
                    "used": usage.used,
                    "free": usage.free,
                    "percent": _round(usage.percent, 1),
                }
            )
        disks.sort(key=lambda item: item["mount"].lower())
        return disks[:8]

    def snapshot(self) -> dict:
        with self._lock:
            return self._snapshot

    def snapshot_json(self) -> str:
        with self._lock:
            return json.dumps(self._snapshot, ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------


class MonitorServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    block_on_close = False
    request_queue_size = 32

    def __init__(self, address: tuple[str, int], monitor: SystemMonitor) -> None:
        super().__init__(address, RequestHandler)
        self.monitor = monitor


class RequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Pulse/1.0"
    sys_version = ""
    disable_nagle_algorithm = True

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        if os.environ.get("PULSE_LOG") == "1":
            super().log_message(format, *args)

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path

        if path == "/api/stream":
            self._stream_events()
            return
        if path == "/api/snapshot":
            self._send_json(self.server.monitor.snapshot())  # type: ignore[attr-defined]
            return
        if path == "/api/health":
            snapshot = self.server.monitor.snapshot()  # type: ignore[attr-defined]
            self._send_json(
                {
                    "ok": True,
                    "uptime_sec": snapshot.get("system", {}).get("uptime_sec", 0),
                    "seq": snapshot.get("seq", 0),
                }
            )
            return
        if path in STATIC_ROUTES:
            self._send_static(*STATIC_ROUTES[path])
            return
        self.send_error(404, "Not found")

    def do_HEAD(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path in STATIC_ROUTES:
            filename, content_type = STATIC_ROUTES[path]
            try:
                data = (STATIC_DIR / filename).read_bytes()
            except OSError:
                self.send_error(404, "Not found")
                return
            self.send_response(200)
            self._security_headers()
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return
        self.send_error(404, "Not found")

    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'",
        )

    def _send_static(self, filename: str, content_type: str) -> None:
        try:
            data = (STATIC_DIR / filename).read_bytes()
        except OSError:
            self.send_error(404, "Not found")
            return
        self.send_response(200)
        self._security_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self._security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _write_chunk(self, text: str) -> None:
        data = text.encode("utf-8")
        self.wfile.write(f"{len(data):X}\r\n".encode("ascii"))
        self.wfile.write(data)
        self.wfile.write(b"\r\n")
        self.wfile.flush()

    def _stream_events(self) -> None:
        monitor: SystemMonitor = self.server.monitor  # type: ignore[attr-defined]
        self.send_response(200)
        self._security_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        try:
            self._write_chunk("retry: 1500\n\n")
            while not monitor.stop_event.is_set():
                snapshot = monitor.snapshot()
                if snapshot:
                    seq = snapshot.get("seq", 0)
                    payload = monitor.snapshot_json()
                    self._write_chunk(f"id: {seq}\ndata: {payload}\n\n")
                if monitor.stop_event.wait(1.0):
                    break
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            pass
        finally:
            self.close_connection = True


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Pulse — local system monitor")
    parser.add_argument("--host", default="127.0.0.1", help="bind address")
    parser.add_argument("--port", type=int, default=8787, help="HTTP port")
    parser.add_argument(
        "--no-browser", action="store_true", help="do not open a browser tab"
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    monitor = SystemMonitor()
    try:
        server = MonitorServer((args.host, args.port), monitor)
    except OSError as exc:
        raise SystemExit(
            f"Cannot start Pulse on {args.host}:{args.port}: {exc}"
        ) from exc

    monitor.start()
    display_host = "127.0.0.1" if args.host in {"0.0.0.0", "::"} else args.host
    url = f"http://{display_host}:{args.port}"

    print(f"Pulse is running at {url}", flush=True)
    print("Press Ctrl+C to stop.", flush=True)

    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nStopping Pulse...", flush=True)
    finally:
        monitor.stop()
        server.server_close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
