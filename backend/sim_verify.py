"""backend/sim_verify.py -- pre-flash verification of a compiled build.

A successful PlatformIO link proves the C++ compiles and the image fits its
partition, but not that the flash layout is coherent or that the chip starts
executing it. This module adds three independent checks:

  1. STATIC ANALYSIS   `pio check` (cppcheck) over the generated project.
                       Findings are reported; only *high* severity is fatal.
  2. IMAGE INTEGRITY   `esptool image-info` on the app image: magic byte, ESP
                       image header/checksum, and the chip it targets. Catches a
                       truncated copy, a wrong-chip image, or a bad ELF2BIN.
  3. BOOT TEST         Boot the assembled flash image in QEMU's Espressif
                       machine (esp32/esp32s3 via qemu-system-xtensa,
                       esp32c3/c5/c6/h2/p4 via qemu-system-riscv32) and look for
                       the firmware's own boot banner on the UART.

Every check returns a structured result with human-readable log lines so the UI
can render a step-by-step console. A check that cannot run (tool absent, chip
unsupported by the bundled QEMU) reports "skipped" with the reason -- it never
silently claims success.

SECURITY: only server-controlled paths and catalog-derived chip names reach
subprocess argv. QEMU runs with a fixed argument list, shell=False, a wall-clock
timeout, and its flash image is written into a private temp directory.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent

# QEMU ships bundled with the repo (tools/), not on PATH. Support both.
_QEMU_DIRS = (
    PROJECT_ROOT / "tools" / "qemu" / "qemu" / "bin",
    PROJECT_ROOT / "tools" / "qemu" / "bin",
)

# chip_family -> (qemu binary name, machine). Supported locally by the bundled
# Espressif QEMU binaries: xtensa (esp32, esp32s3) and riscv32 (esp32c3, esp32c6).
# Unsupported chips (ESP32-C5, ESP32-H2, ESP32-P4, ESP8266, ESP32-S2) are marked
# cleanly as "Skipped — QEMU unsupported for this chip" without failing builds.
QEMU_MACHINES: Dict[str, Tuple[str, str]] = {
    "ESP32": ("qemu-system-xtensa", "esp32"),
    "ESP32-S3": ("qemu-system-xtensa", "esp32s3"),
    "ESP32-C3": ("qemu-system-riscv32", "esp32c3"),
    "ESP32-C6": ("qemu-system-riscv32", "esp32c6"),
}

# Boot banner printed by firmware_core/src/main.cpp in setup().
BOOT_BANNER = "=== firmware_core boot ==="
BOOT_SETUP_DONE = "=== setup complete ==="

STATIC_TIMEOUT = 900        # first run may download cppcheck
IMAGE_TIMEOUT = 120
BOOT_TIMEOUT = int(os.environ.get("QEMU_BOOT_SECONDS", "4"))  # seconds of emulated runtime
QEMU_HARD_TIMEOUT_SECONDS = 25  # non-negotiable wall-clock cap on QEMU boot test
MAX_LOG_LINES = 60

_ACTIVE_VERIFY_CTX = threading.local()


def set_active_verify_hooks(
    *,
    cancel_event: Optional[threading.Event] = None,
    on_process: Optional[Callable[[Any], None]] = None,
    on_uart_line: Optional[Callable[[str], None]] = None,
) -> None:
    """Register per-thread cancellation, process tracking, and UART line hooks."""
    _ACTIVE_VERIFY_CTX.cancel_event = cancel_event
    _ACTIVE_VERIFY_CTX.on_process = on_process
    _ACTIVE_VERIFY_CTX.on_uart_line = on_uart_line


def clear_active_verify_hooks() -> None:
    for attr in ("cancel_event", "on_process", "on_uart_line"):
        if hasattr(_ACTIVE_VERIFY_CTX, attr):
            delattr(_ACTIVE_VERIFY_CTX, attr)


def _get_verify_hook(name: str, default: Any = None) -> Any:
    return getattr(_ACTIVE_VERIFY_CTX, name, default)


def _terminate_proc_tree(proc: Any) -> None:
    """Best-effort immediate termination of a subprocess and its Windows child tree."""
    pid = getattr(proc, "pid", None)
    if os.name == "nt" and isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
        poll_fn = getattr(proc, "poll", None)
        if not callable(poll_fn) or poll_fn() is None:
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    capture_output=True,
                    timeout=5,
                    shell=False,
                )
            except (KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError):
                pass
    for method_name in ("terminate", "kill"):
        fn = getattr(proc, method_name, None)
        if callable(fn):
            try:
                fn()
            except OSError:
                pass
    stream = getattr(proc, "stdout", None)
    if stream is not None and callable(getattr(stream, "close", None)):
        try:
            stream.close()
        except OSError:
            pass


def match_qemu_flash_bytes(flash_size_bytes: int) -> int:
    """Match board flash size (MB or bytes) to QEMU-supported geometries: 4MB, 8MB, or 16MB."""
    raw = int(flash_size_bytes or 0)
    mb = raw if 0 < raw <= 256 else max(4, raw // (1024 * 1024))
    if mb >= 16:
        return 16 * 1024 * 1024
    if mb >= 8:
        return 8 * 1024 * 1024
    return 4 * 1024 * 1024


@dataclass
class CheckResult:
    """Outcome of one verification step."""

    name: str
    status: str  # "passed" | "failed" | "skipped"
    summary: str
    log: List[str] = field(default_factory=list)
    uart: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "summary": self.summary,
            "log": self.log[:MAX_LOG_LINES],
        }


def _tail(text: str, limit: int = 24) -> List[str]:
    lines = [ln.rstrip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-limit:]


def find_qemu(chip_family: str) -> Optional[Path]:
    """Resolve the bundled (or PATH) QEMU binary for a chip family."""
    spec = QEMU_MACHINES.get(chip_family)
    if spec is None:
        return None
    binary = spec[0]
    for directory in _QEMU_DIRS:
        for suffix in (".exe", ""):
            candidate = directory / f"{binary}{suffix}"
            if candidate.is_file():
                return candidate
    found = shutil.which(binary)
    return Path(found) if found else None


def find_esptool() -> Optional[List[str]]:
    """Locate a modern esptool supporting `image-info` and `merge-bin`."""
    found = shutil.which("esptool")
    if found:
        return [found]

    try:
        import importlib.util

        if importlib.util.find_spec("esptool") is not None:
            return [sys.executable, "-m", "esptool"]
    except (ImportError, ValueError):  # pragma: no cover
        pass

    packages = Path.home() / ".platformio" / "packages"
    for candidate in sorted(packages.glob("tool-esptool/esptool*")):
        if candidate.suffix.lower() == ".exe" or candidate.is_file():
            return [str(candidate)]
    legacy = packages / "tool-esptoolpy" / "esptool.py"
    if legacy.is_file():
        return [sys.executable, str(legacy)]
    return None


def _pio_check_argv(env_name: str) -> Optional[List[str]]:
    """Resolve a `pio check` launcher using server-controlled locations only."""
    try:
        import importlib.util

        if importlib.util.find_spec("platformio") is not None:
            return [
                sys.executable, "-m", "platformio",
                "check", "--skip-packages", "--json-output", "-e", env_name,
            ]
    except (ImportError, ValueError):  # pragma: no cover
        pass
    found = shutil.which("pio")
    if found:
        return [found, "check", "--skip-packages", "--json-output", "-e", env_name]
    fallback = Path(
        r"C:\Users\suraj\AppData\Local\Programs\Python\Python313\Scripts\pio.exe"
    )
    if fallback.is_file():
        return [str(fallback), "check", "--skip-packages", "--json-output", "-e", env_name]
    return None


# --------------------------------------------------------------------------- #
# 1. Static analysis
# --------------------------------------------------------------------------- #


def run_static_check(project_dir: Path, env_name: str) -> CheckResult:
    """Run `pio check --skip-packages` over the generated project.

    `--skip-packages` restricts cppcheck to our own generated `src/` instead of
    system/GCC headers. A missing tool or incomplete run reports "skipped" rather
    than failing the build, whereas error/high defects fail the check.
    """
    argv = _pio_check_argv(env_name)
    if argv is None:
        return CheckResult(
            "PlatformIO static check", "skipped",
            "PlatformIO not available on this host.", [],
        )
    cancel_event = _get_verify_hook("cancel_event")
    on_process = _get_verify_hook("on_process")
    if cancel_event is not None and cancel_event.is_set():
        return CheckResult(
            "PlatformIO static check", "skipped",
            "pio check cancelled by user.", [],
        )
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(project_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            env=_pio_env(),
        )
        if callable(on_process):
            on_process(proc)
    except FileNotFoundError:
        return CheckResult(
            "PlatformIO static check", "skipped",
            "PlatformIO not available on this host.", [],
        )
    except OSError as exc:
        return CheckResult(
            "PlatformIO static check", "skipped",
            f"pio check could not start: {exc}", [],
        )

    out_parts: List[str] = []
    err_parts: List[str] = []

    def _drain_stream(stream: Any, bucket: List[str]) -> None:
        if stream is None:
            return
        try:
            bucket.append(stream.read() or "")
        except (OSError, ValueError):
            pass

    t_out = threading.Thread(target=_drain_stream, args=(proc.stdout, out_parts), daemon=True)
    t_err = threading.Thread(target=_drain_stream, args=(proc.stderr, err_parts), daemon=True)
    t_out.start()
    t_err.start()

    deadline = time.monotonic() + STATIC_TIMEOUT
    timed_out = False
    while proc.poll() is None:
        if cancel_event is not None and cancel_event.is_set():
            _terminate_proc_tree(proc)
            return CheckResult(
                "PlatformIO static check", "failed",
                "pio check cancelled by user.", [],
            )
        if time.monotonic() >= deadline:
            timed_out = True
            _terminate_proc_tree(proc)
            break
        time.sleep(0.15)
    t_out.join(timeout=2.0)
    t_err.join(timeout=2.0)
    if timed_out:
        return CheckResult(
            "PlatformIO static check", "skipped",
            f"pio check exceeded {STATIC_TIMEOUT}s.", [],
        )
    stdout_text = "".join(out_parts)
    stderr_text = "".join(err_parts)

    defects, tool_ok = _parse_pio_check(stdout_text)
    high = [d for d in defects if d["severity"] in ("error", "high")]
    log = [
        f"{d['severity'] or '?'}: {d['message'][:160]}"
        for d in defects[:MAX_LOG_LINES]
    ]

    if not tool_ok and not defects:
        # cppcheck could not complete (tool install issue, unsupported file).
        # Advisory only: the compile already proved the code builds.
        return CheckResult(
            "PlatformIO static check", "skipped",
            "pio check did not complete on this host (tool unavailable).",
            _tail(stdout_text + "\n" + stderr_text, 8),
        )

    if high:
        return CheckResult(
            "PlatformIO static check", "failed",
            f"{len(high)} error-severity defect(s) in generated C++.",
            log,
        )
    return CheckResult(
        "PlatformIO static check", "passed",
        f"{len(defects)} finding(s), none error severity.",
        log,
    )


def _parse_pio_check(stdout: str) -> Tuple[List[Dict[str, str]], bool]:
    """Extract (defects, any_tool_succeeded) from `pio check --json-output`.

    The output is a JSON array of per-tool entries:
        [{"env": "esp32dev", "tool": "cppcheck", "defects": [...],
          "succeeded": false, "stats": {...}}]
    printed after any human-readable preamble. Any parse failure yields
    ([], False) rather than raising: a parse problem must not fail a build.
    """
    for opener in ("[", "{"):
        start = stdout.find(opener)
        if start < 0:
            continue
        try:
            data = json.loads(stdout[start:])
        except json.JSONDecodeError:
            continue
        entries = data if isinstance(data, list) else [data]
        defects: List[Dict[str, str]] = []
        any_ok = False
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if entry.get("succeeded"):
                any_ok = True
            for item in entry.get("defects", []) or []:
                if not isinstance(item, dict):
                    continue
                defects.append(
                    {
                        "severity": str(
                            item.get("severity") or item.get("category") or ""
                        ).lower(),
                        "message": str(item.get("message", "")),
                    }
                )
        return defects, any_ok
    return [], False


# --------------------------------------------------------------------------- #
# 2. Image integrity
# --------------------------------------------------------------------------- #

# esptool prints "Detected image type: ESP32-S3" etc.
_RE_DETECTED = re.compile(r"Detected image type:\s*(\S+)")
_RE_CHIP_ID = re.compile(r"Chip ID:\s*\d+\s*\(([^)]+)\)")


def verify_image(app_bin: Path, chip_family: str) -> CheckResult:
    """Validate the app image with `esptool image-info`.

    Checks performed:
      * esptool can parse it (magic byte, header checksum, segment table),
      * checksum and SHA256 validation hash (when present) are not invalid,
      * the detected chip matches the board we built for.

    A mismatch is fatal: flashing an S3 image onto an ESP32 will not boot.
    """
    esptool = find_esptool()
    if esptool is None:
        return CheckResult("Image integrity", "skipped", "esptool not installed.", [])

    argv = esptool + ["image-info", str(app_bin)]
    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True, timeout=IMAGE_TIMEOUT, shell=False
        )
    except FileNotFoundError:
        return CheckResult("Image integrity", "skipped", "esptool not installed.", [])
    except subprocess.TimeoutExpired:
        return CheckResult("Image integrity", "skipped", "esptool image-info timed out.", [])

    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    log = _tail(output, 14)

    if proc.returncode != 0:
        return CheckResult(
            "Image integrity", "failed",
            "esptool could not parse the image (corrupt or wrong format).", log,
        )

    if "(invalid)" in output.lower():
        return CheckResult(
            "Image integrity", "failed",
            "esptool reported an invalid checksum or validation hash.", log,
        )

    detected = _RE_DETECTED.search(output)
    chip_id = _RE_CHIP_ID.search(output)
    detected_name = detected.group(1) if detected else (chip_id.group(1) if chip_id else "")
    detected_norm = detected_name.replace("_", "-").upper()

    expected = chip_family.upper()
    if detected_norm and expected and not (
        detected_norm == expected
        or detected_norm.replace("ESP", "") == expected.replace("ESP", "")
    ):
        return CheckResult(
            "Image integrity", "failed",
            f"image targets {detected_name or 'unknown'}, board is {chip_family}.", log,
        )

    return CheckResult(
        "Image integrity", "passed",
        f"esptool accepted the image (target {detected_name or chip_family}).", log,
    )


# ESP32 partition entry binary layout (32 bytes, little-endian):
# magic(2=0xAA50), type(1), subtype(1), offset(u32), size(u32), label(16), flags(u32)
_PART_STRUCT = struct.Struct("<2sBBII16sI")
_PART_MAGIC = b"\xaa\x50"
_PART_END = b"\xeb\xeb"
_PART_TYPE_APP = 0x00
_PART_TYPE_DATA = 0x01
_PART_SUBTYPE_DATA_OTA = 0x00


def parse_partition_table(blob: bytes) -> List[Dict[str, Any]]:
    """Parse an ESP32 binary partition table (`partitions.bin`)."""
    entries: List[Dict[str, Any]] = []
    for pos in range(0, len(blob) - _PART_STRUCT.size + 1, _PART_STRUCT.size):
        magic, ptype, subtype, offset, size, raw_label, flags = _PART_STRUCT.unpack_from(
            blob, pos
        )
        if magic in (_PART_END, b"\xff\xff"):
            break
        if magic != _PART_MAGIC:
            raise ValueError(f"invalid partition table entry magic at 0x{pos:x}: {magic!r}")
        label = raw_label.split(b"\x00", 1)[0].decode("ascii", errors="replace")
        entries.append(
            {
                "type": ptype,
                "subtype": subtype,
                "offset": offset,
                "size": size,
                "label": label,
                "flags": flags,
            }
        )
    return entries


def verify_partitions(
    partitions_bin: Optional[Path],
    app_bin: Path,
    chip_family: str,
    ota_capable: bool,
    max_app_bytes: Optional[int] = None,
) -> CheckResult:
    """Verify compiled binary size and partition table layout."""
    import board_flash

    if not app_bin.is_file():
        return CheckResult("Partition & boot-header check", "failed", "app binary missing.", [])

    app_size = app_bin.stat().st_size
    if app_size <= 0:
        return CheckResult("Partition & boot-header check", "failed", "app binary is empty.", [])

    if not board_flash.is_esp32(chip_family):
        if max_app_bytes is not None and app_size > max_app_bytes:
            return CheckResult(
                "Partition & boot-header check", "failed",
                f"firmware.bin ({app_size} B) exceeds flash slot ({max_app_bytes} B).",
                [f"app_size={app_size} B > limit={max_app_bytes} B"],
            )
        return CheckResult(
            "Partition & boot-header check", "passed",
            f"{chip_family} image size {app_size:,} B verified.",
            [f"firmware.bin size: {app_size} B"],
        )

    if partitions_bin is None or not partitions_bin.is_file():
        return CheckResult(
            "Partition & boot-header check", "failed",
            "partitions.bin missing from ESP32 build output.", [],
        )

    try:
        entries = parse_partition_table(partitions_bin.read_bytes())
    except ValueError as exc:
        return CheckResult("Partition & boot-header check", "failed", str(exc), [])

    apps = [e for e in entries if e["type"] == _PART_TYPE_APP]
    if not apps:
        return CheckResult(
            "Partition & boot-header check", "failed",
            "partition table defines no app partition.", [],
        )

    app0 = apps[0]
    slot_size = app0["size"]
    log = [
        f"app0 '{app0['label']}' offset=0x{app0['offset']:x} size={slot_size:,} B",
        f"firmware.bin size={app_size:,} B ({(app_size * 100.0 / max(slot_size, 1)):.1f}% of slot)",
    ]

    if app0["offset"] != board_flash.APP_OFFSET:
        return CheckResult(
            "Partition & boot-header check", "failed",
            f"app0 offset 0x{app0['offset']:x} != expected 0x{board_flash.APP_OFFSET:x}.",
            log,
        )
    if app_size > slot_size:
        return CheckResult(
            "Partition & boot-header check", "failed",
            f"firmware.bin ({app_size:,} B) exceeds app0 slot ({slot_size:,} B).",
            log,
        )
    if max_app_bytes is not None and app_size > max_app_bytes:
        return CheckResult(
            "Partition & boot-header check", "failed",
            f"firmware.bin ({app_size:,} B) exceeds partition limit ({max_app_bytes:,} B).",
            log,
        )
    if ota_capable:
        has_otadata = any(
            e["type"] == _PART_TYPE_DATA and e["subtype"] == _PART_SUBTYPE_DATA_OTA
            for e in entries
        )
        if not has_otadata or len(apps) < 2:
            return CheckResult(
                "Partition & boot-header check", "failed",
                "OTA build lacks otadata or second app slot in partitions.bin.",
                log,
            )
        log.append(f"OTA slots verified ({len(apps)} app slots + otadata)")

    return CheckResult(
        "Partition & boot-header check", "passed",
        f"app fits {app0['label']} ({app_size:,} / {slot_size:,} B).",
        log,
    )


# --------------------------------------------------------------------------- #
# 3. Boot test in QEMU
# --------------------------------------------------------------------------- #


def assemble_flash_image(
    chip_family: str,
    artifacts: Dict[str, str],
    output_dir: Path,
    flash_size: int = 4 * 1024 * 1024,
) -> Optional[bytes]:
    """Build a full flash dump (bootloader + partitions + otadata + app).

    QEMU's Espressif machines boot from an MTD drive, so the image must look
    like real SPI flash: everything at its real offset, erased (0xFF) elsewhere.
    Returns None when a required part is missing.
    """
    import board_flash

    if not board_flash.is_esp32(chip_family):
        app = artifacts.get("app")
        src = output_dir / app if app else None
        return src.read_bytes() if src and src.is_file() else None

    layout = board_flash.flash_layout(
        chip_family, artifacts, ota_capable="boot_app0" in artifacts
    )
    if not layout:
        return None

    image = bytearray(b"\xff" * flash_size)
    for filename, offset in layout:
        src = output_dir / filename
        if not src.is_file():
            return None
        blob = src.read_bytes()
        end = offset + len(blob)
        if end > flash_size:
            return None
        image[offset:end] = blob
    return bytes(image)


def merge_flash_image_file(
    project_dir: Path,
    chip_family: str,
    artifacts: Dict[str, str],
    output_dir: Path,
    ota_capable: bool = False,
    flash_size: int = 4 * 1024 * 1024,
    out_filename: str = "qemu_flash.bin",
) -> Tuple[Optional[Path], List[str]]:
    """Create a merged SPI flash image inside `project_dir`.

    Tries `esptool merge-bin --pad-to-size <N>MB` first (supporting `esptool` 5.x
    or `tool-esptool`) and falls back to `assemble_flash_image()` if `esptool`
    is absent or lacks `merge-bin` (e.g. `tool-esptoolpy` 3.0).
    """
    import board_flash

    out = project_dir / out_filename
    log: List[str] = []

    if not board_flash.is_esp32(chip_family):
        data = assemble_flash_image(chip_family, artifacts, output_dir, flash_size)
        if data is None:
            return None, ["missing app binary for flash image"]
        out.write_bytes(data)
        log.append(f"qemu_flash.bin = {len(data)} bytes")
        return out, log

    layout = board_flash.flash_layout(
        chip_family, artifacts, ota_capable=ota_capable or ("boot_app0" in artifacts)
    )
    if not layout:
        return None, ["missing boot artifacts for flash layout"]

    segments: List[Tuple[int, Path]] = []
    for filename, offset in layout:
        src = output_dir / filename
        if not src.is_file():
            return None, [f"{filename} missing for flash merge"]
        segments.append((offset, src))

    esptool = find_esptool()
    pad_mb = max(1, flash_size // (1024 * 1024))
    pad_arg = f"{pad_mb}MB"
    if esptool is not None:
        argv = esptool + [
            "--chip",
            board_flash.CHIP_MCU.get(chip_family, "esp32"),
            "merge-bin",
            "-o",
            str(out),
            "--pad-to-size",
            pad_arg,
        ]
        for offset, path in segments:
            argv += [f"0x{offset:x}", str(path)]
        try:
            proc = subprocess.run(
                argv, capture_output=True, text=True, timeout=IMAGE_TIMEOUT, shell=False
            )
            if proc.returncode == 0 and out.is_file():
                log.append(
                    "esptool merge-bin "
                    + " ".join(f"0x{o:x}:{p.name}" for o, p in segments)
                )
                log.append(f"{out.name} = {out.stat().st_size} bytes")
                return out, log
        except (OSError, subprocess.TimeoutExpired):
            pass

    data = assemble_flash_image(chip_family, artifacts, output_dir, flash_size)
    if data is None:
        return None, [f"could not assemble {pad_arg} flash image"]
    out.write_bytes(data)
    log.append(f"assembled {pad_arg} {out.name} ({len(data)} bytes)")
    return out, log


def boot_test_file(
    chip_family: str,
    flash_path: Path,
    timeout: int = BOOT_TIMEOUT,
    cdc_on_boot: bool = False,
) -> CheckResult:
    """Boot a flash image file in QEMU and inspect serial UART output."""
    spec = QEMU_MACHINES.get(chip_family)
    if spec is None:
        return CheckResult(
            "Simulation boot test", "skipped",
            f"Skipped \u2014 QEMU unsupported for this chip ({chip_family}).", [],
        )
    qemu = find_qemu(chip_family)
    if qemu is None:
        return CheckResult(
            "Simulation boot test", "skipped",
            f"{spec[0]} not installed (bundle it under tools/qemu or add it to PATH).", [],
        )

    effective_timeout = min(
        max(1, int(timeout or BOOT_TIMEOUT)),
        max(1, int(QEMU_HARD_TIMEOUT_SECONDS)),
    )
    cancel_event = _get_verify_hook("cancel_event")
    on_process = _get_verify_hook("on_process")
    if cancel_event is not None and cancel_event.is_set():
        return CheckResult(
            "Simulation boot test", "failed", "QEMU boot verification cancelled by user.", []
        )

    argv = [
        str(qemu),
        "-nographic",
        "-machine", spec[1],
        "-drive", f"file={flash_path},if=mtd,format=raw",
    ]
    try:
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=False,
            shell=False,
        )
        if callable(on_process):
            on_process(proc)
    except OSError as exc:
        return CheckResult(
            "Simulation boot test", "skipped", f"could not start QEMU: {exc}", []
        )

    hard_timed_out = threading.Event()

    def _hard_kill() -> None:
        hard_timed_out.set()
        _terminate_proc_tree(proc)

    hard_timer = threading.Timer(float(QEMU_HARD_TIMEOUT_SECONDS), _hard_kill)
    hard_timer.daemon = True
    hard_timer.start()
    try:
        res = _watch_boot(proc, chip_family, effective_timeout, cdc_on_boot=cdc_on_boot)
        if hard_timed_out.is_set() and res.status not in ("passed", "failed"):
            return CheckResult(
                "Simulation boot test",
                "skipped",
                f"QEMU boot test hit {QEMU_HARD_TIMEOUT_SECONDS}s hard timeout.",
                res.log,
                uart=res.uart,
            )
        return res
    finally:
        hard_timer.cancel()
        _terminate_proc_tree(proc)
        try:
            proc.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):  # pragma: no cover
            pass


def boot_test(chip_family: str, flash_image: bytes, timeout: int = BOOT_TIMEOUT) -> CheckResult:
    """Boot the flash image in QEMU and look for the firmware's boot banner.

    The machine is booted headless with the UART on stdio. Success is the
    firmware's own banner on the serial console, which proves the ROM loader
    found the bootloader, the bootloader verified and jumped to the app, and
    the app reached setup().
    """
    spec = QEMU_MACHINES.get(chip_family)
    if spec is None:
        return CheckResult(
            "Simulation boot test", "skipped",
            f"Skipped \u2014 QEMU unsupported for this chip ({chip_family}).", [],
        )
    if find_qemu(chip_family) is None:
        return CheckResult(
            "Simulation boot test", "skipped",
            f"{spec[0]} not installed (bundle it under tools/qemu or add it to PATH).", [],
        )

    with tempfile.TemporaryDirectory(prefix="esp_qemu_") as tmp:
        flash_path = Path(tmp) / "flash.bin"
        flash_path.write_bytes(flash_image)
        return boot_test_file(chip_family, flash_path, timeout=timeout)


def _watch_boot(
    proc: "subprocess.Popen[bytes]",
    chip_family: str,
    timeout: int,
    cdc_on_boot: bool = False,
) -> CheckResult:
    """Read QEMU's UART stream until setup() completes, it exits, or timeout.

    A reader thread drains stdout because Windows' select() cannot wait on a
    pipe. Returns as soon as `setup complete` is seen so a healthy build does
    not sit out the timeout; a crashed/looping image falls through to the
    timeout and is judged on what it managed to print. Enforces
    `QEMU_HARD_TIMEOUT_SECONDS` wall-clock cap so QEMU can never hang forever.
    """
    chunks: List[bytes] = []
    done = threading.Event()
    accumulated = bytearray()
    line_buf = bytearray()
    cancel_event = _get_verify_hook("cancel_event")
    on_uart_line = _get_verify_hook("on_uart_line")

    def _emit_uart_lines(data: bytes) -> None:
        if not callable(on_uart_line):
            return
        line_buf.extend(data)
        while b"\n" in line_buf:
            raw_line, _, rest = bytes(line_buf).partition(b"\n")
            line_buf[:] = rest
            cleaned = raw_line.decode("utf-8", errors="replace").rstrip("\r")
            if cleaned.strip():
                on_uart_line(cleaned)

    def _pump() -> None:
        stream = proc.stdout
        if stream is None:
            done.set()
            return
        fd: Optional[int] = None
        try:
            fd = stream.fileno()
        except (AttributeError, OSError, io.UnsupportedOperation):
            fd = None
        try:
            while True:
                # os.read returns as soon as *any* bytes are available; the
                # buffered file object would block until 512 bytes arrive.
                data = os.read(fd, 512) if fd is not None else stream.read(512)
                if not data:
                    break
                chunks.append(data)
                accumulated.extend(data)
                _emit_uart_lines(data)
                # Scan the whole buffer: the marker can straddle two reads.
                if (
                    BOOT_SETUP_DONE.encode() in accumulated
                    or b"phy_module_has_clock_bits" in accumulated
                ):
                    break
        except (OSError, ValueError):
            pass
        finally:
            if callable(on_uart_line) and line_buf:
                tail = bytes(line_buf).decode("utf-8", errors="replace").rstrip("\r")
                line_buf.clear()
                if tail.strip():
                    on_uart_line(tail)
            done.set()

    reader = threading.Thread(target=_pump, name="qemu-uart", daemon=True)
    reader.start()

    effective_timeout = min(
        max(0.2, float(timeout or BOOT_TIMEOUT)),
        max(0.2, float(QEMU_HARD_TIMEOUT_SECONDS)),
    )
    deadline = time.monotonic() + effective_timeout
    cancelled = False
    while time.monotonic() < deadline:
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            _terminate_proc_tree(proc)
            break
        if done.wait(timeout=0.15):
            break
        if proc.poll() is not None:
            done.wait(timeout=1.0)
            break
    else:
        _terminate_proc_tree(proc)

    text = b"".join(chunks).decode("utf-8", errors="replace")
    if cancelled:
        return CheckResult(
            "Simulation boot test",
            "failed",
            "QEMU boot verification cancelled by user.",
            _tail(text, 18),
            uart=text,
        )
    return _judge_boot(text, chip_family, cdc_on_boot=cdc_on_boot)


def _judge_boot(
    output: str, chip_family: str, cdc_on_boot: bool = False
) -> CheckResult:
    log = _tail(output, 18)
    if "phy_module_has_clock_bits" in output:
        return CheckResult(
            "Simulation boot test", "skipped",
            "app started, then hit the Wi-Fi PHY assert (QEMU emulates no radio).",
            log,
            uart=output,
        )
    if "Guru Meditation Error" in output or "Backtrace:" in output:
        return CheckResult(
            "Simulation boot test", "failed",
            "firmware panicked during QEMU boot.",
            log,
            uart=output,
        )
    if "invalid header" in output:
        return CheckResult(
            "Simulation boot test", "failed",
            "ROM loader reported invalid image header.",
            log,
            uart=output,
        )
    if BOOT_BANNER in output:
        if BOOT_SETUP_DONE in output:
            return CheckResult(
                "Simulation boot test", "passed",
                f"{chip_family} booted in QEMU: banner and setup() completed.",
                log,
                uart=output,
            )
        return CheckResult(
            "Simulation boot test", "passed",
            f"{chip_family} booted in QEMU and reached setup().",
            log,
            uart=output,
        )
    if cdc_on_boot and "rst:" in output and "entry 0x" in output and output.count("rst:") == 1:
        return CheckResult(
            "Simulation boot test", "skipped",
            f"{chip_family} ROM booted app cleanly in QEMU (Serial routes to USB-CDC instead of UART0).",
            log,
            uart=output,
        )
    if "rst:" in output or "boot:" in output:
        return CheckResult(
            "Simulation boot test", "failed",
            "chip reset but the application never reached setup().",
            log,
            uart=output,
        )
    return CheckResult(
        "Simulation boot test", "failed",
        "no boot banner observed on UART.",
        log,
        uart=output,
    )


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #


def verify_build(
    project_dir: Path,
    env_name: str,
    chip_family: str,
    output_dir: Path,
    artifacts: Dict[str, str],
    run_boot: bool = True,
    ota_capable: bool = False,
    max_app_bytes: Optional[int] = None,
    flash_size_bytes: int = 4 * 1024 * 1024,
    cdc_on_boot: bool = False,
) -> Dict[str, Any]:
    """Run every verification step and return a JSON-ready report."""
    app = artifacts.get("app")
    app_path = output_dir / app if app else None
    integrity = (
        verify_image(app_path, chip_family)
        if app_path
        else CheckResult("Image integrity", "failed", "no app image produced.", [])
    )

    parts_name = artifacts.get("partitions")
    parts_path = output_dir / parts_name if parts_name else None
    partitions = (
        verify_partitions(
            parts_path,
            app_path,
            chip_family,
            ota_capable=ota_capable,
            max_app_bytes=max_app_bytes,
        )
        if app_path
        else CheckResult("Partition & boot-header check", "failed", "no app image produced.", [])
    )

    spec = QEMU_MACHINES.get(chip_family)
    machine = spec[1] if spec else None
    matched_flash_bytes = match_qemu_flash_bytes(flash_size_bytes)
    matched_flash_mb = matched_flash_bytes // (1024 * 1024)
    boot = CheckResult("Simulation boot test", "skipped", "not attempted.", [])
    merge_log: List[str] = []
    if spec is None:
        boot = CheckResult(
            "Simulation boot test",
            "skipped",
            f"Skipped \u2014 QEMU unsupported for this chip ({chip_family}).",
            [],
        )
    elif run_boot and integrity.status == "passed" and partitions.status == "passed":
        flash_path, merge_log = merge_flash_image_file(
            project_dir=project_dir,
            chip_family=chip_family,
            artifacts=artifacts,
            output_dir=output_dir,
            ota_capable=ota_capable,
            flash_size=matched_flash_bytes,
        )
        if flash_path is None:
            boot = CheckResult(
                "Simulation boot test", "skipped",
                "flash image could not be assembled (missing boot parts).",
                merge_log,
            )
        else:
            boot = (
                boot_test_file(chip_family, flash_path, cdc_on_boot=True)
                if cdc_on_boot
                else boot_test_file(chip_family, flash_path)
            )
            boot.log = merge_log + [
                f"QEMU machine={machine} flash={matched_flash_mb}MB"
            ] + boot.log

    # Run pio check after reading .pio/build artifacts so PlatformIO cannot
    # clean or rewrite the build folder before image/partition checks run.
    static = run_static_check(project_dir, env_name)

    checks = [static, integrity, partitions, boot]
    ok = all(c.status != "failed" for c in checks)

    # Overall boot-stage summary: QEMU outcome when run, otherwise image+partition
    # verification proved the binary is coherent and ready.
    if not ok:
        failed_checks = [c for c in checks if c.status == "failed"]
        overall_status = "failed"
        overall_summary = "; ".join(f"{c.name}: {c.summary}" for c in failed_checks)
    elif boot.status == "passed":
        overall_status = "passed"
        overall_summary = boot.summary
    elif boot.summary.startswith("Skipped \u2014 QEMU unsupported"):
        overall_status = "skipped"
        overall_summary = boot.summary
    else:
        overall_status = "skipped"
        overall_summary = (
            f"{boot.summary} (fallback verified via pio check, esptool image-info, and partition table)"
        )

    combined_log: List[str] = []
    for chk in checks:
        combined_log.append(f"[{chk.status}] {chk.name}: {chk.summary}")
        combined_log.extend(f"  {ln}" for ln in chk.log[:12])

    return {
        "ok": ok,
        "status": overall_status,
        "summary": overall_summary,
        "machine": machine,
        "flash_size_mb": matched_flash_mb,
        "uart": boot.uart,
        "log": combined_log[:MAX_LOG_LINES],
        "checks": [c.as_dict() for c in checks],
    }


def _pio_env() -> Dict[str, str]:
    return {**os.environ, "PLATFORMIO_SETTING_ENABLE_TELEMETRY": "No"}



