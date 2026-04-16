"""
Watchdog -- supervises the daemon process.

Runs as a separate lightweight process that:
  1. Starts the daemon
  2. Monitors it via heartbeat freshness
  3. Restarts it if it dies or hangs
  4. Manages the system service lifecycle

The watchdog itself is simple and unlikely to crash.
It does NOT import autodev -- only the daemon module.

Usage:
    ai_daemon start          # starts watchdog (which starts daemon)
    ai_daemon start --fg     # run daemon in foreground (no watchdog)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .shared import (
    DATA_DIR, PID_FILE, HEARTBEAT_FILE,
    DaemonLogger, is_running, read_pid, remove_pid,
)


# ── Constants ──────────────────────────────────────────────────────────

WATCHDOG_PID_FILE = DATA_DIR / "watchdog.pid"
WATCHDOG_LOG = DATA_DIR / "watchdog.log"
DAEMON_MODULE = "ai_daemon"

# If heartbeat is older than this, daemon is considered hung
HEARTBEAT_STALE_S = 300  # 5 minutes

# How often the watchdog checks on the daemon
CHECK_INTERVAL_S = 30


def is_watchdog_running() -> bool:
    """Check if watchdog process is alive."""
    pid = read_watchdog_pid()
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def read_watchdog_pid() -> int | None:
    try:
        return int(WATCHDOG_PID_FILE.read_text().strip())
    except (FileNotFoundError, ValueError):
        return None


class Watchdog:
    """Supervises the daemon process.

    Two modes:
      1. Foreground: daemon runs in current process (for debugging)
      2. Background: watchdog forks to background, starts daemon, monitors it
    """

    def __init__(self) -> None:
        self.logger = DaemonLogger(WATCHDOG_LOG)

    def start(self, foreground: bool = False, **daemon_kwargs: Any) -> None:
        """Start the daemon.

        If foreground=True, run in the current process (for debugging).
        Otherwise, fork a watchdog background process that starts and
        monitors the daemon.
        """
        if is_running():
            pid = read_pid()
            print(f"Daemon already running (PID {pid})")
            return

        if foreground:
            self._run_foreground(**daemon_kwargs)
        else:
            self._fork_watchdog(**daemon_kwargs)

    def _run_foreground(self, **kwargs: Any) -> None:
        """Run daemon in foreground -- blocks, logs to stdout."""
        from .daemon import Daemon
        daemon = Daemon(
            cycle_delay=kwargs.get("cycle_delay", 10.0),
            crash_cooldown=kwargs.get("crash_cooldown", 60.0),
            brain_model=kwargs.get("brain_model", ""),
            brain_provider=kwargs.get("brain_provider", ""),
            rfl_iterations=kwargs.get("rfl_iterations", 3),
        )
        try:
            daemon.run()
        except KeyboardInterrupt:
            print("\nShutting down...")
            daemon._running = False

    def _fork_watchdog(self, **kwargs: Any) -> None:
        """Fork a background watchdog process that starts and monitors the daemon.

        The watchdog process:
          1. Writes its PID
          2. Starts the daemon subprocess
          3. Enters monitor loop (checks heartbeat, restarts if needed)
        """
        DATA_DIR.mkdir(parents=True, exist_ok=True)

        if is_watchdog_running():
            wpid = read_watchdog_pid()
            print(f"Watchdog already running (PID {wpid})")
            return

        # Build the command to run watchdog+monitor in a single subprocess
        # We pass kwargs via env vars to the child process
        cmd = [
            sys.executable, "-m", DAEMON_MODULE,
            "_watchdog_bg",  # internal command
        ]

        env = os.environ.copy()
        env["AI_DAEMON_CYCLE_DELAY"] = str(kwargs.get("cycle_delay", 10.0))
        env["AI_DAEMON_CRASH_COOLDOWN"] = str(kwargs.get("crash_cooldown", 60.0))
        if kwargs.get("autodev_db_path"):
            env["AI_DAEMON_DB_PATH"] = kwargs["autodev_db_path"]
        if kwargs.get("autodev_registry_path"):
            env["AI_DAEMON_REGISTRY_PATH"] = kwargs["autodev_registry_path"]
        if kwargs.get("brain_model"):
            env["AI_DAEMON_BRAIN_MODEL"] = kwargs["brain_model"]
        if kwargs.get("brain_provider"):
            env["AI_DAEMON_BRAIN_PROVIDER"] = kwargs["brain_provider"]
        if kwargs.get("rfl_iterations"):
            env["AI_DAEMON_RFL_ITERATIONS"] = str(kwargs["rfl_iterations"])

        log_fh = open(DATA_DIR / "watchdog_stdout.log", "a")
        err_fh = open(DATA_DIR / "watchdog_stderr.log", "a")

        proc = subprocess.Popen(
            cmd,
            stdout=log_fh,
            stderr=err_fh,
            env=env,
            start_new_session=True,
        )

        time.sleep(1)
        if proc.poll() is not None:
            print(f"Watchdog failed to start (exit code {proc.returncode})")
            print(f"Check {DATA_DIR}/watchdog_stderr.log for details")
            return

        print(f"AI Daemon started (watchdog PID {proc.pid})")
        print(f"  Logs: {DATA_DIR}/daemon.log")
        print(f"  Watchdog log: {WATCHDOG_LOG}")
        print(f"  Heartbeat: {HEARTBEAT_FILE}")
        print(f"  Status: ai_daemon status")

    def run_background_supervisor(self) -> None:
        """Run as background watchdog: start daemon, then monitor it.

        This is called by the internal _watchdog_bg command.
        It never returns (runs until killed).
        """
        self.logger.log("WATCHDOG: background supervisor starting")

        # Write watchdog PID
        WATCHDOG_PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        WATCHDOG_PID_FILE.write_text(str(os.getpid()))

        # Read kwargs from env
        kwargs = self._kwargs_from_env()

        try:
            # Start the daemon
            self._start_daemon_subprocess(**kwargs)
            self.logger.log("WATCHDOG: daemon started, entering monitor loop")

            # Monitor loop
            while True:
                # Reap any zombie children from previous starts
                self._reap_children()

                if not is_running():
                    self.logger.log("WATCHDOG: daemon not running -- restarting")
                    self._start_daemon_subprocess(**kwargs)
                    time.sleep(10)
                    continue

                # Check heartbeat freshness
                if self._is_heartbeat_stale():
                    self.logger.log("WATCHDOG: heartbeat stale -- killing and restarting")
                    pid = read_pid()
                    if pid:
                        try:
                            os.kill(pid, 9)  # SIGKILL
                        except ProcessLookupError:
                            pass
                    remove_pid()
                    time.sleep(5)
                    self._start_daemon_subprocess(**kwargs)

                time.sleep(CHECK_INTERVAL_S)
        except KeyboardInterrupt:
            self.logger.log("WATCHDOG: stopped (keyboard)")
        except Exception as e:
            self.logger.log(f"WATCHDOG: fatal error: {e}")
        finally:
            try:
                WATCHDOG_PID_FILE.unlink()
            except FileNotFoundError:
                pass

    def _start_daemon_subprocess(self, **kwargs: Any) -> None:
        """Start daemon as a background subprocess."""
        # Reap any previous zombie child
        self._reap_children()

        cmd = [
            sys.executable, "-m", DAEMON_MODULE,
            "start", "--fg",
        ]

        env = os.environ.copy()
        env["AI_DAEMON_CYCLE_DELAY"] = str(kwargs.get("cycle_delay", 10.0))
        env["AI_DAEMON_CRASH_COOLDOWN"] = str(kwargs.get("crash_cooldown", 60.0))
        if kwargs.get("autodev_db_path"):
            env["AI_DAEMON_DB_PATH"] = kwargs["autodev_db_path"]
        if kwargs.get("autodev_registry_path"):
            env["AI_DAEMON_REGISTRY_PATH"] = kwargs["autodev_registry_path"]
        if kwargs.get("brain_model"):
            env["AI_DAEMON_BRAIN_MODEL"] = kwargs["brain_model"]
        if kwargs.get("brain_provider"):
            env["AI_DAEMON_BRAIN_PROVIDER"] = kwargs["brain_provider"]
        if kwargs.get("rfl_iterations"):
            env["AI_DAEMON_RFL_ITERATIONS"] = str(kwargs["rfl_iterations"])

        log_fh = open(DATA_DIR / "stdout.log", "a")
        err_fh = open(DATA_DIR / "stderr.log", "a")

        proc = subprocess.Popen(
            cmd,
            stdout=log_fh,
            stderr=err_fh,
            env=env,
            start_new_session=True,
        )

        self.logger.log(f"WATCHDOG: launched daemon PID {proc.pid}")
        time.sleep(2)

        if proc.poll() is not None:
            self.logger.log(f"WATCHDOG: daemon exited immediately (code {proc.returncode})")

    def _reap_children(self) -> None:
        """Reap any zombie child processes."""
        import errno
        try:
            while True:
                pid, status = os.waitpid(-1, os.WNOHANG)
                if pid == 0:
                    break
                self.logger.log(f"WATCHDOG: reaped child PID {pid} (status {status})")
        except ChildProcessError:
            pass

    def _kwargs_from_env(self) -> dict[str, Any]:
        """Read daemon kwargs from environment variables."""
        return {
            "cycle_delay": float(os.environ.get("AI_DAEMON_CYCLE_DELAY", "10.0")),
            "crash_cooldown": float(os.environ.get("AI_DAEMON_CRASH_COOLDOWN", "60.0")),
            "autodev_db_path": os.environ.get("AI_DAEMON_DB_PATH", ""),
            "autodev_registry_path": os.environ.get("AI_DAEMON_REGISTRY_PATH", ""),
            "brain_model": os.environ.get("AI_DAEMON_BRAIN_MODEL", ""),
            "brain_provider": os.environ.get("AI_DAEMON_BRAIN_PROVIDER", ""),
            "rfl_iterations": int(os.environ.get("AI_DAEMON_RFL_ITERATIONS", "3")),
        }

    def monitor(self) -> None:
        """Legacy watchdog monitor mode: monitor the daemon and restart if it dies.

        Runs in a loop, checking heartbeat freshness.
        Kept for backward compatibility with `ai_daemon monitor`.
        """
        self.logger.log("WATCHDOG: starting monitor mode (legacy)")

        WATCHDOG_PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        WATCHDOG_PID_FILE.write_text(str(os.getpid()))

        kwargs = self._kwargs_from_env()

        try:
            while True:
                self._reap_children()
                if not is_running():
                    self.logger.log("WATCHDOG: daemon not running -- restarting")
                    self._start_daemon_subprocess(**kwargs)
                    time.sleep(10)
                    continue

                if self._is_heartbeat_stale():
                    self.logger.log("WATCHDOG: heartbeat stale -- killing and restarting")
                    pid = read_pid()
                    if pid:
                        try:
                            os.kill(pid, 9)
                        except ProcessLookupError:
                            pass
                    remove_pid()
                    time.sleep(5)
                    self._start_daemon_subprocess(**kwargs)

                time.sleep(CHECK_INTERVAL_S)
        except KeyboardInterrupt:
            self.logger.log("WATCHDOG: stopped")
        finally:
            try:
                WATCHDOG_PID_FILE.unlink()
            except FileNotFoundError:
                pass

    def _is_heartbeat_stale(self) -> bool:
        """Check if heartbeat file is stale."""
        try:
            data = json.loads(HEARTBEAT_FILE.read_text())
            updated_at = data.get("updated_at", 0)
            age = time.time() - updated_at

            # If daemon is paused, heartbeat doesn't update -- that's fine
            if data.get("phase") == "paused":
                return False

            return age > HEARTBEAT_STALE_S
        except (FileNotFoundError, json.JSONDecodeError):
            # No heartbeat yet -- might be starting up
            return False
