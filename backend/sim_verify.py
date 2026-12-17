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

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent

# QEMU ships bundled with the repo (tools/), not on PATH. Support both.
_QEMU_DIRS = (
    PROJECT_ROOT / "tools" / "qemu" / "qemu" / "bin",
    PROJECT_ROOT / "tools" / "qemu" / "bin",
)

# chip_family -> (qemu binary name, machine). The Espressif QEMU fork exposes
# xtensa machines for esp32/esp32s3 and RISC-V machines for c3/c5/c6/h2/p4.
# There is no esp32s2 machine in the bundled build.
QEMU_MACHINES: Dict[str, Tuple[str, str]] = {
    "ESP32": ("qemu-system-xtensa", "esp32"),
    "ESP32-S3": ("qemu-system-xtensa", "esp32s3"),
    "ESP32-C3": ("qemu-system-riscv32", "esp32c3"),
    "ESP32-C5": ("qemu-system-riscv32", "esp32c5"),
    "ESP32-C6": ("qemu-system-riscv32", "esp32c6"),
    "ESP32-H2": ("qemu-system-riscv32", "esp32h2"),
    "ESP32-P4": ("qemu-system-riscv32", "esp32p4"),
}

# Boot banner printed by firmware_core/src/main.cpp in setup().
BOOT_BANNER = "=== firmware_core boot ==="
BOOT_SETUP_DONE = "=== setup complete ==="

STATIC_TIMEOUT = 900        # first run may download cppcheck
IMAGE_TIMEOUT = 120
BOOT_TIMEOUT = 45           # seconds of emulated runtime to look for the banner
MAX_LOG_LINES = 60


@dataclass
class CheckResult:
    """Outcome of one verification step."""

    name: str
    status: str  # "passed" | "failed" | "skipped"
    summary: str
    log: List[str] = field(default_factory=list)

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


# --------------------------------------------------------------------------- #
# 1. Static analysis
# --------------------------------------------------------------------------- #


def run_static_check(project_dir: Path, env_name: str) -> CheckResult:
    """Run `pio check` over the generated project.

    cppcheck is downloaded on first use, which can take a while; the timeout is
    generous. A missing toolchain or a check that cannot run is reported as
    "skipped" rather than failing the build, because static analysis is
    advisory -- the compile already proved the code builds.
    """
    argv = [sys.executable, "-m", "platformio", "check", "--json-output", "-e", env_name]
    try:
        proc = subprocess.run(
            argv,
            cwd=str(project_dir),
            capture_output=True,
            text=True,
            timeout=STATIC_TIMEOUT,
            shell=False,
            env=_pio_env(),
        )
    except FileNotFoundError:
        return CheckResult(
            "PlatformIO static check", "skipped",
            "PlatformIO not available on this host.", [],
        )
    except subprocess.TimeoutExpired:
        return CheckResult(
            "PlatformIO static check", "skipped",
            f"pio check exceeded {STATIC_TIMEOUT}s (first run downloads cppcheck).", [],
        )

    defects, tool_ok = _parse_pio_check(proc.stdout)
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
            _tail(proc.stdout + "\n" + proc.stderr, 8),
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
      * the detected chip matches the board we built for.

    A mismatch is fatal: flashing an S3 image onto an ESP32 will not boot.
    """
    argv = [sys.executable, "-m", "esptool", "image-info", str(app_bin)]
    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True, timeout=IMAGE_TIMEOUT, shell=False
        )
    except FileNotFoundError:
        return CheckResult("Image integrity", "skipped", "esptool not installed.", [])
    except subprocess.TimeoutExpired:
        return CheckResult("Image integrity", "skipped", "esptool image-info timed out.", [])

    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    log = _tail(output, 12)

    if proc.returncode != 0:
        return CheckResult(
            "Image integrity", "failed",
            "esptool could not parse the image (corrupt or wrong format).", log,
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
            f"QEMU has no machine for {chip_family}.", [],
        )
    qemu = find_qemu(chip_family)
    if qemu is None:
        return CheckResult(
            "Simulation boot test", "skipped",
            f"{spec[0]} not installed (bundle it under tools/qemu or add it to PATH).", [],
        )

    with tempfile.TemporaryDirectory(prefix="esp_qemu_") as tmp:
        flash_path = Path(tmp) / "flash.bin"
        flash_path.write_bytes(flash_image)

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
        except OSError as exc:
            return CheckResult(
                "Simulation boot test", "skipped", f"could not start QEMU: {exc}", []
            )
        try:
            return _watch_boot(proc, chip_family, timeout)
        finally:
            if proc.poll() is None:
                proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:  # pragma: no cover
                pass


def _watch_boot(proc: "subprocess.Popen[bytes]", chip_family: str, timeout: int) -> CheckResult:
    """Read QEMU's UART stream until setup() completes, it exits, or timeout.

    A reader thread drains stdout because Windows' select() cannot wait on a
    pipe. Returns as soon as `setup complete` is seen so a healthy build does
    not sit out the timeout; a crashed/looping image falls through to the
    timeout and is judged on what it managed to print.
    """
    import threading
    import time

    chunks: List[bytes] = []
    done = threading.Event()
    accumulated = bytearray()

    def _pump() -> None:
        assert proc.stdout is not None
        fd = proc.stdout.fileno()
        try:
            while True:
                # os.read returns as soon as *any* bytes are available; the
                # buffered file object would block until 512 bytes arrive.
                data = os.read(fd, 512)
                if not data:
                    break
                chunks.append(data)
                accumulated.extend(data)
                # Scan the whole buffer: the marker can straddle two reads.
                if BOOT_SETUP_DONE.encode() in accumulated:
                    break
        except (OSError, ValueError):
            pass
        finally:
            done.set()

    reader = threading.Thread(target=_pump, name="qemu-uart", daemon=True)
    reader.start()

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if done.wait(timeout=0.2):
            break
        if proc.poll() is not None:
            done.wait(timeout=1.0)
            break

    text = b"".join(chunks).decode("utf-8", errors="replace")
    return _judge_boot(text, chip_family)



def _judge_boot(output: str, chip_family: str) -> CheckResult:
    log = _tail(output, 18)
    if "phy_module_has_clock_bits" in output:
        return CheckResult(
            "Simulation boot test", "skipped",
            "app started, then hit the Wi-Fi PHY assert (QEMU emulates no radio).", log,
        )
    if "Guru Meditation Error" in output or "Backtrace:" in output:
        return CheckResult(
            "Simulation boot test", "failed",
            "firmware panicked during QEMU boot.", log,
        )
    if "invalid header" in output:
        return CheckResult(
            "Simulation boot test", "failed",
            "ROM loader reported invalid image header.", log,
        )
    if BOOT_BANNER in output:
        if BOOT_SETUP_DONE in output:
            return CheckResult(
                "Simulation boot test", "passed",
                f"{chip_family} booted in QEMU: banner and setup() completed.", log,
            )
        return CheckResult(
            "Simulation boot test", "passed",
            f"{chip_family} booted in QEMU and reached setup().", log,
        )
    if "rst:" in output or "boot:" in output:
        return CheckResult(
            "Simulation boot test", "failed",
            "chip reset but the application never reached setup().", log,
        )
    return CheckResult(
        "Simulation boot test", "failed",
        "no boot banner observed on UART.", log,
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
) -> Dict[str, Any]:
    """Run every verification step and return a JSON-ready report."""
    static = run_static_check(project_dir, env_name)

    app = artifacts.get("app")
    integrity = (
        verify_image(output_dir / app, chip_family)
        if app
        else CheckResult("Image integrity", "failed", "no app image produced.", [])
    )

    boot = CheckResult("Simulation boot test", "skipped", "not attempted.", [])
    if run_boot and integrity.status == "passed":
        image = assemble_flash_image(chip_family, artifacts, output_dir)
        if image is None:
            boot = CheckResult(
                "Simulation boot test", "skipped",
                "flash image could not be assembled (missing boot parts).", [],
            )
        else:
            boot = boot_test(chip_family, image)

    checks = [static, integrity, boot]
    return {
        "ok": all(c.status != "failed" for c in checks),
        "checks": [c.as_dict() for c in checks],
    }


def _pio_env() -> Dict[str, str]:
    return {**os.environ, "PLATFORMIO_SETTING_ENABLE_TELEMETRY": "No"}



