"""Automated WSL-based Android builds for Windows hosts.

Buildozer/python-for-android cannot run natively on Windows. This module
drives the whole toolchain through WSL: it installs WSL when missing,
provisions the Buildozer environment once inside the default distro, runs
``buildozer android <action>``, and reports progress/cancellation back to
the caller.
"""
from __future__ import annotations

import codecs
import json
import os
import re
import shlex
import subprocess
import threading
import time

WSL_EXE = "wsl.exe"

# System packages required by Buildozer (mirrors the manual setup docs).
WSL_APT_PACKAGES = [
    "build-essential", "git", "zip", "unzip", "openjdk-17-jdk",
    "autoconf", "libtool", "pkg-config", "zlib1g-dev",
    "libncurses5-dev", "libncursesw5-dev", "cmake",
    "libffi-dev", "libssl-dev", "python3-pip", "python3-venv",
]

WSL_VENV_DIR = "$HOME/.buildozer_venv"

# Separate venv for desktop (PyInstaller) builds inside WSL.
WSL_DESKTOP_VENV_DIR = "$HOME/.axispy_desktop_venv"
WSL_DESKTOP_READY_MARKER = "$HOME/.axispy_desktop_ready"
WSL_DESKTOP_PIP_PACKAGES = [
    "pyinstaller", "pyinstaller-hooks-contrib", "pygame-ce",
    "moderngl", "glcontext", "numpy", "pygltflib", "pillow",
]

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class WslNotAvailableError(RuntimeError):
    """WSL is not installed and could not be installed/located."""


class WslRebootRequiredError(RuntimeError):
    """WSL was installed but Windows must be restarted before it works."""


class WslCancelled(Exception):
    """The user cancelled the export while a WSL command was running."""


def windows_path_to_wsl(path: str) -> str:
    """Convert a Windows path like ``D:\\foo\\bar`` to ``/mnt/d/foo/bar``."""
    normalized = os.path.abspath(os.path.normpath(path))
    match = re.match(r"^([A-Za-z]):[\\/](.*)$", normalized)
    if not match:
        raise ValueError(f"Cannot map path to a WSL drive: {path}")
    rest = match.group(2).replace("\\", "/")
    return f"/mnt/{match.group(1).lower()}/{rest}"


# Distro names that are WSL infrastructure, not real Linux environments.
_WSL_UTILITY_DISTRO_PREFIXES = ("docker-",)


def _decode_wsl_output(data: bytes) -> str:
    """Decode WSL output: ``wsl -l`` emits UTF-16, in-distro commands emit UTF-8."""
    if not data:
        return ""
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    # UTF-16LE text is full of NUL bytes; UTF-8/ASCII essentially never is.
    if b"\x00" in data[:512]:
        return data.decode("utf-16-le", errors="replace")
    return data.decode("utf-8", errors="replace")


def _read_config_distro(project_path: str) -> str:
    config_path = os.path.join(project_path, "project.config")
    if not os.path.exists(config_path):
        return ""
    try:
        with open(config_path, "r", encoding="utf-8") as file:
            data = json.load(file)
        android_cfg = data.get("android", {})
        if isinstance(android_cfg, dict):
            return str(android_cfg.get("wsl_distro", "")).strip()
    except Exception:
        pass
    return ""


class WslAndroidEnvironment:
    """Detects, provisions, and drives Buildozer inside WSL."""

    def __init__(self, logger=None, progress_cb=None, activity_cb=None):
        self.logger = logger
        self.progress_cb = progress_cb    # callable(str) for milestone UI updates
        self.activity_cb = activity_cb    # callable(str) for live build output tail

    # ── internals ────────────────────────────────────────────────────

    def _log(self, message: str):
        if self.logger:
            try:
                self.logger.info(message)
            except Exception:
                pass

    def _progress(self, message: str):
        self._log(message)
        if self.progress_cb:
            try:
                self.progress_cb(message)
            except Exception:
                pass

    def _check_cancelled(self, cancelled):
        if cancelled is not None and cancelled.is_set():
            raise WslCancelled("Export cancelled by user")

    def _default_user_shell(self, distro: str) -> tuple[str, str]:
        """Return ``(username, home)`` of the WSL distro's default user.

        Builds and venvs run unprivileged as this user so artifacts under
        ``/mnt/<drive>`` aren't root-owned. Cached per distro.
        """
        cache = getattr(self, "_default_user_cache", None)
        if cache is None:
            cache = self._default_user_cache = {}
        if distro in cache:
            return cache[distro]
        user, home = "root", "/root"
        rc, out = self._run_simple(
            self._wsl_argv(
                distro, "--", "bash", "-lc",
                'echo "$(id -un)"; echo "$HOME"',
            ),
            timeout=30,
        )
        if rc == 0:
            lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
            if len(lines) >= 2:
                user, home = lines[0], lines[1]
        cache[distro] = (user, home)
        return user, home

    @staticmethod
    def _wsl_argv(distro: str | None, *args: str) -> list[str]:
        """Build a wsl.exe argv; callers include ``--`` before the command."""
        argv = [WSL_EXE]
        if distro:
            argv += ["-d", distro]
        argv += list(args)
        return argv

    def _run_simple(self, argv: list[str], timeout: int = 30):
        """Short non-interactive command; returns (returncode, text)."""
        try:
            result = subprocess.run(
                argv, check=False, capture_output=True, timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired):
            return -1, ""
        text = _decode_wsl_output(result.stdout or b"")
        err = _decode_wsl_output(result.stderr or b"")
        return result.returncode, (text + "\n" + err).strip()

    def _handle_output_line(self, raw_line: str, log_file):
        """Log one output line and forward it as live activity to the UI."""
        text = _ANSI_RE.sub("", raw_line).strip()
        if not text:
            return
        if log_file:
            try:
                log_file.write(text + "\n")
            except Exception:
                pass
        self._log(text)
        if self.activity_cb:
            try:
                self.activity_cb(text[:140])
            except Exception:
                pass

    def _run_streaming(self, argv: list[str], cancelled, log_path: str,
                       feed_license_yes: bool = False) -> tuple[int, str]:
        """Run a long command, stream output lines to log/UI, honor cancel."""
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE if feed_license_yes else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if feed_license_yes and proc.stdin is not None:
            try:
                proc.stdin.write(("y\n" * 50).encode())
                proc.stdin.flush()
                proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass

        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []

        log_file = None
        if log_path:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
                log_file = open(log_path, "w", encoding="utf-8", errors="replace")
            except OSError:
                log_file = None

        def _drain(stream, bucket: list[bytes]):
            """Read chunks, emit complete lines (\\n or \\r separated) live."""
            if stream is None:
                return
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            pending = ""
            try:
                read = getattr(stream, "read1", None) or stream.read
                while True:
                    chunk = read(4096)
                    if not chunk:
                        break
                    bucket.append(chunk)
                    pending += decoder.decode(chunk)
                    parts = re.split(r"[\r\n]", pending)
                    pending = parts.pop()
                    for segment in parts:
                        self._handle_output_line(segment, log_file)
                pending += decoder.decode(b"", final=True)
                if pending.strip():
                    self._handle_output_line(pending, log_file)
            except Exception:
                pass
            finally:
                try:
                    stream.close()
                except Exception:
                    pass

        t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
        t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
        t_out.start()
        t_err.start()

        while proc.poll() is None:
            self._check_cancelled(cancelled)
            time.sleep(0.1)

        t_out.join(timeout=5)
        t_err.join(timeout=5)
        if log_file:
            try:
                log_file.flush()
                log_file.close()
            except Exception:
                pass

        stdout_text = _decode_wsl_output(b"".join(stdout_chunks))
        stderr_text = _decode_wsl_output(b"".join(stderr_chunks))
        combined = stdout_text
        if stderr_text:
            combined = (combined + "\n" + stderr_text) if combined else stderr_text

        self._check_cancelled(cancelled)
        return proc.returncode, combined

    # ── public API ───────────────────────────────────────────────────

    def detect(self) -> tuple[bool, list[str]]:
        """Return (wsl_installed, [distro names])."""
        rc, _ = self._run_simple([WSL_EXE, "--status"], timeout=15)
        if rc != 0:
            rc, _ = self._run_simple([WSL_EXE, "-l", "-q"], timeout=15)
            if rc != 0:
                return False, []
        rc, text = self._run_simple([WSL_EXE, "-l", "-q"], timeout=15)
        if rc != 0:
            return True, []
        distros = []
        for line in text.splitlines():
            name = line.strip().strip("\x00").strip()
            # -q output is UTF-16; names may carry a BOM or trailing spaces
            name = name.lstrip("﻿").strip()
            if name and not name.lower().startswith(_WSL_UTILITY_DISTRO_PREFIXES):
                distros.append(name)
        return True, distros

    def install(self, cancelled, output_dir: str):
        """Run ``wsl --install``; raise WslRebootRequiredError if a restart is needed."""
        self._progress("Installing Windows Subsystem for Linux...")
        log_path = os.path.join(output_dir, "wsl_install.log")
        argv = [WSL_EXE, "--install", "--no-launch"]
        try:
            rc, output = self._run_streaming(argv, cancelled, log_path)
        except WslCancelled:
            raise
        except Exception as exc:
            raise WslNotAvailableError(
                f"Could not install WSL automatically: {exc}\n"
                "Install it manually with 'wsl --install' in an elevated terminal, "
                "restart Windows, then run the export again."
            ) from exc

        installed, distros = self.detect()
        lowered = (output or "").lower()
        needs_reboot = (
            not installed
            or not distros
            or "restart" in lowered
            or "reboot" in lowered
        )
        if needs_reboot:
            raise WslRebootRequiredError(
                "Windows Subsystem for Linux was installed, but a restart is required "
                "before it can be used.\n\n"
                "Please restart Windows, then run the Mobile export again — "
                "the build environment will be provisioned automatically.\n\n"
                f"Install log: {log_path}"
            )
        self._progress("WSL installed successfully.")
        return distros

    def resolve_distro(self, project_path: str, cancelled=None) -> str:
        """Pick the WSL distro: project config override, else WSL default."""
        configured = _read_config_distro(project_path)
        if configured:
            return configured
        installed, distros = self.detect()
        if not installed:
            raise WslNotAvailableError(
                "Windows Subsystem for Linux (WSL) is not installed.\n"
                "Run the Mobile export again — AxisPy will offer to install it "
                "automatically, or install it manually with 'wsl --install'."
            )
        if not distros:
            raise WslNotAvailableError(
                "WSL is installed but has no distributions.\n"
                "Install one with 'wsl --install' or 'wsl --install -d Ubuntu', "
                "then run the export again."
            )
        self._check_cancelled(cancelled)
        return distros[0]

    def ensure_ready(self, cancelled, distro: str, output_dir: str):
        """Idempotent one-time provisioning of build tools inside WSL."""
        user, home = self._default_user_shell(distro)
        is_root_user = user == "root"
        # Expand $HOME literally: the provisioning script runs under
        # ``runuser -u <user>``, which inherits root's environment, so $HOME
        # would wrongly resolve to /root for non-root users.
        venv_dir = f"{home}/.buildozer_venv"
        ready_marker = f"{home}/.axispy_wsl_ready"
        # Probe as the default (unprivileged) user so the venv/marker
        # location matches the one used by builds.
        probe = self._wsl_argv(
            distro, "--", "bash", "-lc",
            f'test -x "{venv_dir}/bin/buildozer" && test -f "{ready_marker}"',
        )
        rc, _ = self._run_simple(probe, timeout=30)
        if rc == 0:
            self._progress("WSL Android build environment is ready.")
            return

        self._progress("Provisioning WSL Android build environment (one-time setup)...")
        packages = " ".join(WSL_APT_PACKAGES)
        # apt requires root, but the venv must be created by the default user
        # so build artifacts aren't root-owned. When the default user *is*
        # root we keep the previous all-root flow.
        user_setup = (
            "set -e\n"
            f"if [ ! -x \"{venv_dir}/bin/python\" ]; then python3 -m venv {venv_dir}; fi\n"
            f"\"{venv_dir}/bin/pip\" install --upgrade pip buildozer cython\n"
            f"touch {ready_marker}\n"
        )
        if is_root_user:
            setup_script = (
                "set -e\n"
                "export DEBIAN_FRONTEND=noninteractive\n"
                "apt-get update\n"
                f"apt-get install -y {packages}\n"
                + user_setup
            )
            argv = self._wsl_argv(distro, "-u", "root", "--", "bash", "-lc", setup_script)
        else:
            setup_script = (
                "set -e\n"
                "export DEBIAN_FRONTEND=noninteractive\n"
                "apt-get update\n"
                f"apt-get install -y {packages}\n"
                f"runuser -u {user} -- bash -lc {shlex.quote(user_setup)}\n"
            )
            argv = self._wsl_argv(distro, "-u", "root", "--", "bash", "-lc", setup_script)
        log_path = os.path.join(output_dir, "wsl_provision.log")
        rc, _ = self._run_streaming(argv, cancelled, log_path)
        if rc != 0:
            raise RuntimeError(
                f"WSL build environment provisioning failed (exit code {rc}).\n"
                f"Log: {log_path}"
            )
        self._progress("WSL Android build environment provisioned.")

    def build(self, cancelled, windows_output_dir: str, action: str,
              distro: str, log_path: str) -> dict:
        """Run ``buildozer android <action>`` inside WSL."""
        wsl_dir = windows_path_to_wsl(windows_output_dir)
        # The build dir lives on /mnt/<drive> (DrvFs) — git may refuse with
        # "dubious ownership" depending on which user owns the files.
        # Idempotent and cheap.
        script = (
            "git config --global --add safe.directory '*' 2>/dev/null; "
            f"cd '{wsl_dir}' && "
            f"source \"{WSL_VENV_DIR}/bin/activate\" && "
            f"buildozer android {action}"
        )
        # Run as the default (unprivileged) user so build artifacts under
        # /mnt/<drive> stay user-owned and match the provisioning $HOME.
        argv = self._wsl_argv(distro, "--", "bash", "-lc", script)
        self._progress(f"Buildozer android {action} running inside WSL...")
        try:
            rc, _ = self._run_streaming(argv, cancelled, log_path, feed_license_yes=True)
        except WslCancelled:
            self._kill_in_distro(distro, "buildozer")
            raise
        return {"returncode": rc, "log_path": log_path, "distro": distro}

    def run(self, cancelled, distro: str, bash_script: str, log_path: str,
            kill_match: str = "") -> dict:
        """Run an arbitrary bash script as the default WSL user."""
        argv = self._wsl_argv(distro, "--", "bash", "-lc", bash_script)
        self._progress("Running build inside WSL...")
        try:
            rc, _ = self._run_streaming(argv, cancelled, log_path)
        except WslCancelled:
            if kill_match:
                self._kill_in_distro(distro, kill_match)
            raise
        return {"returncode": rc, "log_path": log_path, "distro": distro}

    def _kill_in_distro(self, distro: str, pattern: str):
        """Best-effort kill of a process inside the distro so it doesn't orphan."""
        try:
            subprocess.run(
                self._wsl_argv(distro, "-u", "root", "--", "pkill", "-f", pattern),
                check=False, capture_output=True, timeout=15,
            )
        except Exception:
            pass

    def ensure_desktop_ready(self, cancelled, distro: str, output_dir: str):
        """Idempotent provisioning of a PyInstaller-capable venv inside WSL."""
        # No apt packages needed — run entirely as the default user so the
        # venv and marker live in that user's $HOME.
        probe = self._wsl_argv(
            distro, "--", "bash", "-lc",
            f'test -x "{WSL_DESKTOP_VENV_DIR}/bin/pyinstaller" && test -f "{WSL_DESKTOP_READY_MARKER}"',
        )
        rc, _ = self._run_simple(probe, timeout=30)
        if rc == 0:
            self._progress("WSL desktop build environment is ready.")
            return

        self._progress("Provisioning WSL desktop build environment (one-time setup)...")
        packages = " ".join(WSL_DESKTOP_PIP_PACKAGES)
        setup_script = (
            "set -e\n"
            "export DEBIAN_FRONTEND=noninteractive\n"
            f"if [ ! -x \"{WSL_DESKTOP_VENV_DIR}/bin/python\" ]; then python3 -m venv {WSL_DESKTOP_VENV_DIR}; fi\n"
            f"\"{WSL_DESKTOP_VENV_DIR}/bin/pip\" install --upgrade pip {packages}\n"
            f"touch {WSL_DESKTOP_READY_MARKER}\n"
        )
        log_path = os.path.join(output_dir, "wsl_desktop_provision.log")
        argv = self._wsl_argv(distro, "--", "bash", "-lc", setup_script)
        rc, _ = self._run_streaming(argv, cancelled, log_path)
        if rc != 0:
            raise RuntimeError(
                f"WSL desktop build environment provisioning failed (exit code {rc}).\n"
                f"Log: {log_path}"
            )
        self._progress("WSL desktop build environment provisioned.")


def ensure_distro(env: "WslAndroidEnvironment", project_path: str,
                  cancelled, output_dir: str) -> str:
    """Ensure WSL exists and return the distro to build in.

    Auto-installs WSL when missing (may require a Windows restart), then
    resolves the configured/default distro. Shared by the Android and
    Linux-desktop WSL build paths.
    """
    installed, distros = env.detect()
    if not installed or not distros:
        distros = env.install(cancelled, output_dir) or distros
    distro = env.resolve_distro(project_path, cancelled)
    if not distro and distros:
        distro = distros[0]
    if not distro:
        raise WslNotAvailableError(
            "WSL is installed but no usable distribution was found.\n"
            "Install one with 'wsl --install -d Ubuntu', then run the export again."
        )
    return distro
