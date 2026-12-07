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
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import webbrowser
import zlib
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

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
MAX_BODY_BYTES = 16 * 1024
SCREENSHOT_WIDTH = 1200
SCREENSHOT_HEIGHT = 750
APP_VERSION = "2.0.0"

STATIC_ROUTES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/static/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/static/favicon.png": ("favicon.png", "image/png"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
    "/static/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/favicon.png": ("favicon.png", "image/png"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
}

# Default alert thresholds (percent, °C). NaN / missing values never trigger.
DEFAULT_SETTINGS = {
    "thresholds": {
        "cpu": 90.0,
        "ram": 90.0,
        "gpu": 95.0,
        "gpu_temp": 85.0,
        "disk": 90.0,
        "ping_ms": 300.0,
    },
    "alerts_enabled": True,
    "desktop_notifications": False,
    "history_enabled": True,
    "history_minutes": 60,
}

THRESHOLD_KEYS = tuple(DEFAULT_SETTINGS["thresholds"])
THRESHOLD_LIMITS = {
    "cpu": (1.0, 100.0),
    "ram": (1.0, 100.0),
    "gpu": (1.0, 100.0),
    "gpu_temp": (30.0, 120.0),
    "disk": (1.0, 100.0),
    "ping_ms": (10.0, 10000.0),
}

# (columns, SQL expression, number of history points)
HISTORY_SERIES = {
    "ts": ("ts", "ts", None),
    "cpu": ("real", "cpu", 1),
    "ram": ("real", "ram", 1),
    "gpu": ("real", "gpu", 1),
    "gpu_temp": ("real", "gpu_temp", 1),
    "down": ("real", "net_down", 1),
    "up": ("real", "net_up", 1),
}
HISTORY_SPARK_BUCKETS = 60
HISTORY_RANGE_POINTS = 240


def _json_value(value):
    """JSON cannot carry NaN / inf; the UI uses null instead."""
    if value is None:
        return None
    if isinstance(value, float) and value != value:
        return None
    if isinstance(value, (float, int)):
        return value
    return value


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


def _fail(result: dict, message: str, code: int = 400) -> int:
    result["error"] = message
    result["status"] = code
    return code


def _coverage(px: float, py: float, center: float, half: float, radius: float) -> float:
    """Approximate anti-aliased coverage of a rounded square at one pixel centre."""
    qx = abs(px - center) - (half - radius)
    qy = abs(py - center) - (half - radius)
    outside = (max(qx, 0.0) ** 2 + max(qy, 0.0) ** 2) ** 0.5
    signed = outside + min(max(qx, qy), 0.0) - radius
    return max(0.0, min(1.0, 0.5 - signed))


def _segment_distance(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx = bx - ax
    dy = by - ay
    length = dx * dx + dy * dy
    if length == 0:
        return ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
    return ((px - (ax + t * dx)) ** 2 + (py - (ay + t * dy)) ** 2) ** 0.5


def _render_icon(size: int = 256) -> bytes:
    """Draw the PULSE glyph (rounded tile + heartbeat) as RGBA without image libraries."""
    s = float(size)
    tile = (9, 15, 24)
    glow = (94, 234, 212)
    accent = (94, 234, 212)
    radius = s * 0.23
    pulse = [(0.12, 0.54), (0.30, 0.54), (0.40, 0.25), (0.56, 0.79),
             (0.66, 0.42), (0.73, 0.54), (0.88, 0.54)]
    points = [(x * s, y * s) for x, y in pulse]
    stroke = max(2.0, s * 0.05)
    half = stroke / 2.0
    halo = half + max(2.0, s * 0.03)

    pixels = bytearray()
    for y in range(size):
        pixels.append(0)
        cy = y + 0.5
        for x in range(size):
            cx = x + 0.5
            cover = _coverage(cx, cy, s / 2.0, s / 2.0, radius)
            if cover <= 0.0:
                pixels.extend((0, 0, 0, 0))
                continue
            distance = min(
                _segment_distance(cx, cy, a[0], a[1], b[0], b[1])
                for a, b in zip(points, points[1:])
            )
            if distance <= half:
                color = accent
            elif distance <= halo:
                color = glow
            else:
                color = tile
            pixels.extend((color[0], color[1], color[2], int(round(255 * cover))))

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(pixels), 9))
        + chunk(b"IEND", b"")
    )


def _load_settings(data_dir: Path) -> dict:
    defaults = json.loads(json.dumps(DEFAULT_SETTINGS))
    try:
        raw = json.loads((data_dir / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defaults
    if not isinstance(raw, dict):
        return defaults
    thresholds = raw.get("thresholds")
    if isinstance(thresholds, dict):
        for key in THRESHOLD_KEYS:
            value = _to_float(thresholds.get(key))
            if value is None:
                continue
            low, high = THRESHOLD_LIMITS[key]
            defaults["thresholds"][key] = _round(min(high, max(low, value)), 1)
    for key in ("alerts_enabled", "desktop_notifications", "history_enabled"):
        if isinstance(raw.get(key), bool):
            defaults[key] = raw[key]
    hours = _to_int(raw.get("history_minutes"))
    if hours is not None and 10 <= hours <= 720:
        defaults["history_minutes"] = hours
    return defaults


def _save_settings(data_dir: Path, settings: dict) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    target = data_dir / "settings.json"
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(tmp, target)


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


def integer_percent(value: float) -> str:
    return f"{value:.0f}"


def _lan_ip() -> str | None:
    """Best-effort primary LAN address (no packets are sent)."""
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return None
    finally:
        if sock is not None:
            sock.close()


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
            "temperature_memory": None,
            "vram_used": None,
            "vram_total": None,
            "fan_percent": None,
            "power_w": None,
            "power_limit_w": None,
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
        fields = [
            "index",
            "name",
            "utilization.gpu",
            "temperature.gpu",
            "memory.used",
            "memory.total",
            "fan.speed",
            "power.draw",
            "power.limit",
            "temperature.memory",
        ]
        text = ""
        for attempt in (fields, fields[:6]):
            command = [
                self._smi,
                "--query-gpu=" + ",".join(attempt),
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
            if completed.returncode == 0:
                text = completed.stdout.decode("utf-8", errors="replace")
                break
        else:
            message = (completed.stderr or completed.stdout).decode(
                "utf-8", errors="replace"
            )
            raise RuntimeError(message.strip() or "nvidia-smi returned an error")

        rows = [
            row
            for row in csv.reader(text.splitlines())
            if row and any(field.strip() for field in row)
        ]
        if not rows:
            raise RuntimeError("nvidia-smi did not report a GPU")
        if len(rows[0]) < 6:
            raise RuntimeError("unexpected nvidia-smi output")

        row = rows[0] + [""] * 12
        name = row[1].strip() or "NVIDIA GPU"
        utilization = _to_float(row[2])
        temperature = _to_float(row[3])
        used_mib = _to_int(row[4])
        total_mib = _to_int(row[5])
        fan_percent = _to_float(row[6])
        power_w = _to_float(row[7])
        power_limit_w = _to_float(row[8])
        temperature_memory = _to_float(row[9])

        if utilization is not None:
            utilization = _round(min(100.0, max(0.0, utilization)), 1)
        if temperature is not None:
            temperature = _round(temperature, 1)
        if temperature_memory is not None:
            temperature_memory = _round(temperature_memory, 1)
        if fan_percent is not None:
            fan_percent = _round(min(100.0, max(0.0, fan_percent)), 0)
        if power_w is not None:
            power_w = _round(power_w, 1)
        if power_limit_w is not None:
            power_limit_w = _round(power_limit_w, 1)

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
            "temperature_memory": temperature_memory,
            "vram_used": used_mib * 1024**2 if used_mib is not None else None,
            "vram_total": total_mib * 1024**2 if total_mib is not None else None,
            "fan_percent": fan_percent,
            "power_w": power_w,
            "power_limit_w": power_limit_w,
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
            "temperature_memory": None,
            "vram_used": vram_used,
            "vram_total": vram_total,
            "fan_percent": None,
            "power_w": None,
            "power_limit_w": None,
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
            "temperature_memory": None,
            "vram_used": None,
            "vram_total": None,
            "fan_percent": None,
            "power_w": None,
            "power_limit_w": None,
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
# History (SQLite) and settings
# ---------------------------------------------------------------------------


class SettingsStore:
    """JSON settings persisted in the local data directory."""

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir
        self._lock = threading.Lock()
        self._settings = _load_settings(data_dir)

    def get(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self._settings))

    def update(self, patch: dict) -> dict:
        with self._lock:
            current = json.loads(json.dumps(self._settings))
            thresholds = patch.get("thresholds")
            if isinstance(thresholds, dict):
                for key in THRESHOLD_KEYS:
                    if key not in thresholds:
                        continue
                    value = _to_float(thresholds[key])
                    if value is None:
                        raise ValueError(f"thresholds.{key} must be a number")
                    low, high = THRESHOLD_LIMITS[key]
                    if not low <= value <= high:
                        raise ValueError(
                            f"thresholds.{key} must be between {low} and {high}"
                        )
                    current["thresholds"][key] = _round(value, 1)
            for key in ("alerts_enabled", "desktop_notifications"):
                if key in patch:
                    if not isinstance(patch[key], bool):
                        raise ValueError(f"{key} must be a boolean")
                    current[key] = patch[key]
            for key in ("history_enabled", "history_minutes"):
                if key not in patch:
                    continue
                if not isinstance(patch[key], (int, float)) or isinstance(
                    patch[key], bool
                ):
                    raise ValueError(f"{key} must be a number")
                if key == "history_minutes":
                    if not 10 <= patch[key] <= 720:
                        raise ValueError("history_minutes must be between 10 and 720")
                    current[key] = int(patch[key])
                else:
                    current[key] = bool(patch[key])
            if current != self._settings:
                _save_settings(self._data_dir, current)
                self._settings = current
            return json.loads(json.dumps(current))


class HistoryStore:
    """Rolling time series kept in a local SQLite database."""

    def __init__(self, data_dir: Path) -> None:
        self._lock = threading.Lock()
        self._retain_minutes = 30
        self._batches = 0
        self._last_prune = 0.0
        self._error: str | None = None
        self._connection: sqlite3.Connection | None = None
        self.path = data_dir / "pulse.db"
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
            self._ensure_local_ignore()
            connection = sqlite3.connect(
                str(self.path), timeout=5.0, check_same_thread=False
            )
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS history ("
                "ts INTEGER PRIMARY KEY, cpu REAL, ram REAL, gpu REAL, "
                "gpu_temp REAL, net_down REAL, net_up REAL)"
            )
            connection.commit()
            self._connection = connection
        except sqlite3.Error as exc:
            self._error = f"SQLite недоступен: {exc}"
            print(f"[pulse] history disabled: {exc}", file=sys.stderr, flush=True)

    def _ensure_local_ignore(self) -> None:
        """Keep the data folder (local history) out of git — best effort."""
        try:
            ignore = self.path.parent / ".gitignore"
            if not ignore.exists():
                ignore.write_text("*\n", encoding="utf-8")
        except OSError:
            pass

    @property
    def available(self) -> bool:
        return self._connection is not None

    def purge(self) -> None:
        if self._connection is None:
            return
        with self._lock:
            self._connection.execute("DELETE FROM history")
            self._connection.commit()

    def close(self) -> None:
        with self._lock:
            connection, self._connection = self._connection, None
            if connection is not None:
                try:
                    connection.close()
                except sqlite3.Error:
                    pass

    def record(self, point: dict) -> None:
        connection = self._connection
        if connection is None:
            return
        row = tuple(_json_value(point.get(key)) for key in HISTORY_SERIES)
        with self._lock:
            try:
                connection.execute(
                    "INSERT OR REPLACE INTO history "
                    "(ts, cpu, ram, gpu, gpu_temp, net_down, net_up) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    row,
                )
                self._batches += 1
                if self._batches % 10 == 0:
                    connection.commit()
                    now = time.time()
                    if now - self._last_prune > 600:
                        self._last_prune = now
                        connection.execute(
                            "DELETE FROM history WHERE ts < ?",
                            (int(now) - self._retain_minutes * 60,),
                        )
                        connection.commit()
            except sqlite3.Error as exc:
                self._error = str(exc)

    @staticmethod
    def _aggregate(series_keys: list[str], rows: list[tuple], buckets: int) -> dict:
        out: dict[str, list] = {key: [] for key in HISTORY_SERIES}
        if not rows or not series_keys:
            return out

        points = max(1, buckets)
        low = rows[0][0]
        high = max(rows[-1][0], low + 1)
        width = (high - low) / points
        height = high - low

        sums = [[0.0, 0] for _ in series_keys]
        index = 0
        for bucket in range(points):
            start = low + bucket * width
            end = start + width
            if bucket == points - 1:
                end = high + 1
            for slot in sums:
                slot[0] = 0.0
                slot[1] = 0
            filled = False
            while index < len(rows) and rows[index][0] < end:
                filled = True
                if rows[index][0] >= start:
                    for position, value in enumerate(rows[index][1:]):
                        if value is not None:
                            sums[position][0] += float(value)
                            sums[position][1] += 1
                index += 1
            if not filled:
                continue
            out["ts"].append(int(round(low + bucket * width)))
            for position, key in enumerate(series_keys):
                total, count = sums[position]
                out[key].append(_round(total / count, 2) if count else None)

        # Traffic is stored as a rate; the range view sums it into byte totals.
        seconds = width if width > 0 else height
        for key, target in (("down", "bytes_down"), ("up", "bytes_up")):
            if key in series_keys:
                out[target] = [
                    int(round((value or 0.0) * seconds)) for value in out[key]
                ]
        return out

    def series(self, minutes: int = 60, buckets: int = 0) -> dict:
        empty = {key: [] for key in HISTORY_SERIES}
        connection = self._connection
        if connection is None:
            return {"available": False, "error": self._error, "points": empty}

        minutes = max(1, min(720, int(minutes)))
        buckets = max(0, min(HISTORY_RANGE_POINTS, int(buckets)))
        since = int(time.time()) - minutes * 60
        series_keys = [
            key for key in HISTORY_SERIES if HISTORY_SERIES[key][2] is not None
        ]

        with self._lock:
            try:
                select = "ts, " + ", ".join(
                    HISTORY_SERIES[key][1] for key in series_keys
                )
                rows = connection.execute(
                    f"SELECT {select} FROM history WHERE ts >= ? ORDER BY ts",
                    (since,),
                ).fetchall()
            except sqlite3.Error as exc:
                return {"available": False, "error": str(exc), "points": empty}

        points = self._aggregate(series_keys, rows, buckets or HISTORY_RANGE_POINTS)
        return {
            "available": True,
            "error": None,
            "range_minutes": minutes,
            "points": points,
        }

    def stats(self) -> dict:
        connection = self._connection
        if connection is None:
            return {"available": False, "error": self._error, "rows": 0}
        with self._lock:
            try:
                rows = connection.execute("SELECT COUNT(*) FROM history").fetchone()[0]
                oldest = connection.execute("SELECT MIN(ts) FROM history").fetchone()[0]
            except sqlite3.Error as exc:
                return {"available": False, "error": str(exc), "rows": 0}
        return {
            "available": True,
            "error": self._error,
            "rows": int(rows or 0),
            "oldest_ts": (int(oldest) * 1000) if oldest else None,
            "path": str(self.path),
        }


# ---------------------------------------------------------------------------
# System metrics
# ---------------------------------------------------------------------------


class SystemMonitor:
    def __init__(self, data_dir: Path | None = None) -> None:
        self._data_dir = data_dir or (ROOT / "data")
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
        self._settings = SettingsStore(self._data_dir)
        self._history = HistoryStore(self._data_dir)
        self._spark_lock = threading.Lock()
        self._sparks: dict[str, deque] = {
            "cpu": deque(maxlen=HISTORY_SPARK_BUCKETS),
            "ram": deque(maxlen=HISTORY_SPARK_BUCKETS),
            "gpu": deque(maxlen=HISTORY_SPARK_BUCKETS),
        }
        self._net_prev: dict[str, tuple[float, int, int]] = {}
        self._net_boot: dict[str, tuple[int, int]] = {}
        self._net_rate = {"up": 0.0, "down": 0.0}
        self._ping_last: dict[str, float | None] = {}
        self._active_alerts: dict[str, bool] = {}
        self._last_alert_ts = 0
        self.http_port = 8787
        self.shutdown_code: int | None = None

        self._alerts_lock = threading.Lock()
        self._alert_seq = 0
        self._alert_events: list[dict] = []
        self._alert_condition = threading.Condition(self._alerts_lock)
        self._alert_log: deque = deque(maxlen=50)
        self._shutdown_callbacks: list = []

        # Prime psutil's CPU counters so the first sample is meaningful.
        psutil.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None, percpu=True)
        self._prime_net_io()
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

    # -- settings / history -------------------------------------------------

    @property
    def data_dir(self) -> Path:
        return self._data_dir

    def settings(self) -> dict:
        return self._settings.get()

    def update_settings(self, patch: dict) -> dict:
        updated = self._settings.update(patch)
        with self._lock:
            if self._snapshot:
                self._snapshot["settings"] = updated
        return updated

    def history_series(self, minutes: int = 60, buckets: int = 0) -> dict:
        return self._history.series(minutes, buckets)

    def history_stats(self) -> dict:
        stats = self._history.stats()
        stats["enabled"] = self._settings.get()["history_enabled"]
        return stats

    def history_purge(self) -> None:
        self._history.purge()
        with self._spark_lock:
            for values in self._sparks.values():
                values.clear()

    def _prime_net_io(self) -> None:
        try:
            io = psutil.net_io_counters(pernic=True)
        except (OSError, AttributeError):
            return
        now = time.monotonic()
        for name, counters in io.items():
            self._net_prev[name] = (now, int(counters.bytes_sent), int(counters.bytes_recv))
            self._net_boot[name] = (int(counters.bytes_sent), int(counters.bytes_recv))

    def _sample_network(self) -> dict:
        now = time.monotonic()
        samples: list[tuple[float, int, int, str]] = []
        try:
            io = psutil.net_io_counters(pernic=True)
        except (OSError, AttributeError):
            return self._network_block(0.0, 0.0)

        for name, counters in io.items():
            sent = int(counters.bytes_sent)
            recv = int(counters.bytes_recv)
            previous = self._net_prev.get(name)
            if previous is None:
                self._net_prev[name] = (now, sent, recv)
                self._net_boot[name] = (sent, recv)
                continue
            previous_ts, previous_sent, previous_recv = previous
            elapsed = max(1e-3, now - previous_ts)
            if sent < previous_sent or recv < previous_recv:
                # Counters reset: record new baseline and skip this sample.
                self._net_prev[name] = (now, sent, recv)
                self._net_boot[name] = (sent, recv)
                continue
            up_rate = (sent - previous_sent) / elapsed
            down_rate = (recv - previous_recv) / elapsed
            samples.append((up_rate, down_rate, 0, name))
            self._net_prev[name] = (now, sent, recv)

        if not samples:
            return self._network_block(0.0, 0.0)

        # Pick the busiest interface for the "live" figure.
        top = max(samples, key=lambda item: item[0] + item[1])
        self._net_rate = {"up": top[0], "down": top[1]}
        total_up = sum(self._net_boot.get(name, (0, 0))[0] for name in io)
        total_down = sum(self._net_boot.get(name, (0, 0))[1] for name in io)
        return self._network_block(
            self._net_rate["up"],
            self._net_rate["down"],
            interface=top[3],
            total_up=total_up,
            total_down=total_down,
            interfaces=len(io),
        )

    def _network_block(
        self,
        up: float,
        down: float,
        interface: str | None = None,
        total_up: int = 0,
        total_down: int = 0,
        interfaces: int = 0,
    ) -> dict:
        return {
            "up_bps": _round(up, 0),
            "down_bps": _round(down, 0),
            "interface": interface,
            "total_up": total_up,
            "total_down": total_down,
            "interfaces": interfaces,
            "lan_ip": _lan_ip(),
        }

    def _sample_socks(self) -> dict:
        try:
            counts = psutil.net_connections(kind="inet")
        except (psutil.Error, OSError):
            return {"listening": None, "established": None}
        established = 0
        listening = 0
        for connection in counts:
            status = connection.status
            if status == psutil.CONN_LISTEN:
                listening += 1
            elif status == psutil.CONN_ESTABLISHED:
                established += 1
        return {"listening": listening, "established": established}

    # -- lifecycle ----------------------------------------------------------

    def request_shutdown(self, code: int = 0) -> None:
        self.shutdown_code = code
        self._stop.set()
        for callback in list(self._shutdown_callbacks):
            try:
                callback()
            except Exception:  # a broken callback must not block shutdown
                pass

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
        settings = self._settings.get()
        gpu = self._gpu.snapshot()
        network = self._sample_network()
        socks = self._sample_socks()
        pings = self._network.snapshot()

        cpu_percent = _round(total_cpu, 1)
        ram_percent = _round(memory.percent, 1)
        gpu_percent = _json_value(gpu.get("utilization"))

        with self._spark_lock:
            self._sparks["cpu"].append(cpu_percent)
            self._sparks["ram"].append(ram_percent)
            if gpu_percent is not None:
                self._sparks["gpu"].append(gpu_percent)
            sparks = {key: list(values) for key, values in self._sparks.items()}

        if settings["history_enabled"]:
            point = {
                "ts": int(wall),
                "cpu": cpu_percent,
                "ram": ram_percent,
                "gpu": gpu_percent,
                "gpu_temp": _json_value(gpu.get("temperature")),
                "net_down": network["down_bps"],
                "net_up": network["up_bps"],
            }
            self._history.record(point)

        self._evaluate_alerts(
            settings, cpu_percent, ram_percent, gpu, pings, wall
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
                "pid": os.getpid(),
                "python": platform.python_version(),
                "app_version": APP_VERSION,
                "port": self.http_port,
                "data_dir": str(self._data_dir),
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
                "percent": ram_percent,
            },
            "disks": self._disks(),
            "processes": processes,
            "process_count": process_count,
            "pings": pings,
            "gpu": gpu,
            "network": network,
            "sockets": socks,
            "sparklines": sparks,
            "settings": settings,
            "history": {
                "enabled": settings["history_enabled"],
                "available": self._history.available,
            },
        }

        with self._lock:
            self._seq += 1
            snapshot["seq"] = self._seq
            self._snapshot = snapshot

    # -- alerts -------------------------------------------------------------

    def _evaluate_alerts(
        self, settings: dict, cpu: float, ram: float, gpu: dict, pings: list, wall: float
    ) -> None:
        if not settings["alerts_enabled"]:
            self._active_alerts.clear()
            return

        thresholds = settings["thresholds"]
        conditions: dict[str, tuple[bool, str]] = {
            "cpu": (
                cpu >= thresholds["cpu"],
                f"CPU {integer_percent(cpu)} ≥ {thresholds['cpu']:.0f}%",
            ),
            "ram": (
                ram >= thresholds["ram"],
                f"RAM {integer_percent(ram)} ≥ {thresholds['ram']:.0f}%",
            ),
        }

        gpu_percent = _to_float(gpu.get("utilization"))
        if gpu_percent is not None:
            conditions["gpu"] = (
                gpu_percent >= thresholds["gpu"],
                f"GPU {integer_percent(gpu_percent)} ≥ {thresholds['gpu']:.0f}%",
            )
        gpu_temp = _to_float(gpu.get("temperature"))
        if gpu_temp is not None:
            conditions["gpu_temp"] = (
                gpu_temp >= thresholds["gpu_temp"],
                f"GPU {gpu_temp:.0f} °C ≥ {thresholds['gpu_temp']:.0f} °C",
            )

        try:
            disks = self._disks()
        except Exception:  # never let a failing disk break alerting
            disks = []
        for disk in disks:
            percent = _to_float(disk.get("percent"))
            if percent is not None and percent >= thresholds["disk"]:
                conditions[f"disk:{disk.get('mount')}"] = (
                    True,
                    f"Диск {disk.get('name')} занят на {percent:.0f}%",
                )

        latencies = [
            _to_float(ping.get("latency_ms"))
            for ping in pings
            if ping.get("status") == "ok"
        ]
        latencies = [value for value in latencies if value is not None]
        if latencies and max(latencies) >= thresholds["ping_ms"]:
            slowest = max(pings, key=lambda item: _to_float(item.get("latency_ms")) or 0)
            conditions["ping"] = (
                True,
                f"Пинг {slowest.get('host')} {integer_percent(max(latencies))} мс",
            )

        emitted = False
        for key, (active, message) in conditions.items():
            was_active = self._active_alerts.get(key, False)
            self._active_alerts[key] = active
            if active and not was_active:
                self._push_alert(key, message, wall)
                emitted = True
            elif not active and was_active:
                self._push_alert(key, message, wall, resolved=True)
                emitted = True

        if emitted:
            self._last_alert_ts = wall

    def _push_alert(
        self, key: str, message: str, wall: float, resolved: bool = False
    ) -> None:
        event = {
            "id": int(wall * 1000),
            "key": key,
            "message": message,
            "resolved": resolved,
            "ts": int(wall * 1000),
        }
        with self._alert_condition:
            self._alert_seq += 1
            event["seq"] = self._alert_seq
            self._alert_log.append(event)
            self._alert_events.append(event)
            del self._alert_events[:-50]
            self._alert_condition.notify_all()

    def wait_for_alert(self, last_seq: int, timeout: float = 15.0) -> dict | None:
        with self._alert_condition:
            deadline = time.monotonic() + timeout
            while True:
                for event in self._alert_events:
                    if event["seq"] > last_seq:
                        return event
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._alert_condition.wait(remaining)

    def alert_log(self) -> list[dict]:
        with self._alert_condition:
            return list(reversed(self._alert_log))[:20]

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

    def server_bind(self) -> None:
        # On Windows SO_REUSEADDR lets a second instance silently share the
        # port with a running servername, so the launcher would see the old
        # process forever and every request could hit the wrong server.
        # SO_EXCLUSIVEADDRUSE makes a second start fail loudly instead.
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                # SO_REUSEADDR and SO_EXCLUSIVEADDRUSE conflict on Windows.
                self.allow_reuse_address = False
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()

    def __init__(self, address: tuple[str, int], monitor: SystemMonitor) -> None:
        super().__init__(address, RequestHandler)
        self.monitor = monitor
        self.icon_cache: dict[int, bytes] = {}

    def icon(self, size: int) -> bytes:
        if size not in self.icon_cache:
            self.icon_cache[size] = _render_icon(size)
        return self.icon_cache[size]


class RequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Pulse/2.0"
    sys_version = ""
    disable_nagle_algorithm = True

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        if os.environ.get("PULSE_LOG") == "1":
            super().log_message(format, *args)

    def handle(self) -> None:
        # Browsers close EventSource/HTTP connections abruptly; not an error.
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError):
            pass

    @property
    def monitor(self) -> SystemMonitor:
        return self.server.monitor  # type: ignore[attr-defined]

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/api/stream":
            self._stream_events()
            return
        if path == "/api/events":
            last_seq = (_to_int((query.get("since") or ["0"])[0]) or 0)
            self._stream_alerts(last_seq)
            return
        if path == "/api/snapshot":
            self._send_json(self.monitor.snapshot())
            return
        if path == "/api/health":
            snapshot = self.monitor.snapshot()
            self._send_json(
                {
                    "ok": True,
                    "version": APP_VERSION,
                    "uptime_sec": snapshot.get("system", {}).get("uptime_sec", 0),
                    "seq": snapshot.get("seq", 0),
                    "pid": os.getpid(),
                }
            )
            return
        if path == "/api/settings":
            self._send_json({"settings": self.monitor.settings()})
            return
        if path == "/api/alerts":
            self._send_json({"alerts": self.monitor.alert_log()})
            return
        if path == "/api/history":
            minutes = _to_int((query.get("minutes") or ["60"])[0]) or 60
            buckets = _to_int((query.get("buckets") or ["0"])[0]) or 0
            payload = self.monitor.history_series(minutes, buckets)
            payload["stats"] = self.monitor.history_stats()
            self._send_json(payload)
            return
        if path == "/static/icon-512.png":
            self._send_bytes(self.server.icon(512), "image/png", cache=True)  # type: ignore[attr-defined]
            return
        if path in STATIC_ROUTES:
            self._send_static(*STATIC_ROUTES[path])
            return
        self.send_error(404, "Not found")

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        result: dict = {"ok": True}

        if path == "/api/settings":
            body = self._read_json()
            if body is None:
                return
            try:
                result["settings"] = self.monitor.update_settings(body)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)
                return
        elif path == "/api/history/purge":
            if self._read_body() is None:
                return
            self.monitor.history_purge()
            result["stats"] = self.monitor.history_stats()
        elif path in ("/api/server/restart", "/api/server/stop"):
            if self._read_body() is None:
                return
            self._send_json(
                {
                    "ok": True,
                    "action": "restart" if path.endswith("restart") else "stop",
                }
            )
            self._schedule_server_action(
                restart=path.endswith("restart")
            )
            return
        else:
            self.send_error(404, "Not found")
            return

        self._send_json(result)

    def _read_body(self) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send_json({"ok": False, "error": "invalid body"}, status=400)
            return None
        if length < 0 or length > MAX_BODY_BYTES:
            self._send_json({"ok": False, "error": "body too large"}, status=413)
            return None
        return self.rfile.read(length) if length else b""

    def _read_json(self) -> dict | None:
        raw = self._read_body()
        if raw is None:
            return None
        if not raw:
            return {}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_json({"ok": False, "error": "invalid JSON"}, status=400)
            return None
        if not isinstance(payload, dict):
            self._send_json({"ok": False, "error": "JSON object expected"}, status=400)
            return None
        return payload

    def _schedule_server_action(self, restart: bool) -> None:
        monitor = self.monitor
        server = self.server

        def run() -> None:
            time.sleep(0.35)
            monitor.request_shutdown(3 if restart else 0)
            server.shutdown()

        threading.Thread(target=run, daemon=True, name="server-action").start()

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
            "worker-src 'self'; manifest-src 'self'; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'",
        )

    def _send_bytes(
        self,
        data: bytes,
        content_type: str,
        cache: bool = False,
        status: int = 200,
    ) -> None:
        self.send_response(status)
        self._security_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header(
            "Cache-Control", "public, max-age=3600" if cache else "no-cache"
        )
        self.end_headers()
        self.wfile.write(data)

    def _send_static(self, filename: str, content_type: str) -> None:
        try:
            data = (STATIC_DIR / filename).read_bytes()
        except OSError:
            self.send_error(404, "Not found")
            return
        self._send_bytes(data, content_type)

    def _send_json(self, payload: dict, status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _stream_alerts(self, last_seq: int) -> None:
        monitor = self.monitor
        self.send_response(200)
        self._security_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "keep-alive")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            self._write_chunk("retry: 2000\n\n")
            while not monitor.stop_event.is_set():
                event = monitor.wait_for_alert(last_seq, timeout=20.0)
                if event is None:
                    self._write_chunk(": keep-alive\n\n")
                    continue
                last_seq = event["seq"]
                payload = json.dumps(event, ensure_ascii=False)
                self._write_chunk(
                    f"id: {event['seq']}\ndata: {payload}\n\n"
                )
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            pass
        finally:
            self.close_connection = True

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


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Pulse — local system monitor")
    parser.add_argument("--host", default="127.0.0.1", help="bind address")
    parser.add_argument("--port", type=int, default=8787, help="HTTP port")
    parser.add_argument(
        "--no-browser", action="store_true", help="do not open a browser tab"
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="folder for settings/history (default: ./data)",
    )
    parser.add_argument(
        "--no-auto-restart",
        action="store_true",
        help="do not restart the server when requested from the UI",
    )
    return parser.parse_args(argv)


def run_server(
    monitor: SystemMonitor, host: str, port: int, open_browser: bool
) -> int:
    server = MonitorServer((host, port), monitor)
    monitor.http_port = port
    monitor.start()
    display_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    url = f"http://{display_host}:{port}"

    print(f"Pulse is running at {url}", flush=True)
    print("Press Ctrl+C to stop.", flush=True)

    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    monitor._shutdown_callbacks.append(server.shutdown)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nStopping Pulse...", flush=True)
    finally:
        monitor._shutdown_callbacks.clear()
        monitor.stop()
        server.server_close()
        monitor._history.close()
        if monitor.shutdown_code == 3:
            print("Restarting Pulse...", flush=True)
        else:
            print("Pulse stopped.", flush=True)

    return monitor.shutdown_code or 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    data_dir = Path(args.data_dir).expanduser().resolve() if args.data_dir else None
    monitor = SystemMonitor(data_dir)
    for _ in range(20 if not args.no_auto_restart else 1):
        try:
            code = run_server(monitor, args.host, args.port, not args.no_browser)
        except OSError as exc:
            raise SystemExit(
                f"Cannot start Pulse on {args.host}:{args.port}: {exc}"
            ) from exc
        if code != 3 or args.no_auto_restart:
            return code
        monitor = SystemMonitor(data_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
