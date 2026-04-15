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


class Watchdog:
    """Supervises the daemon process.

    Two modes:
      1. Fork mode: watchdog forks, daemon runs in child process, watchdog monitors
      2. Exec mode: watchdog uses subprocess to start daemon, monitors via heartbeat
    """

    def __init__(self) -> None:
        self.logger = DaemonLogger(WATCHDOG_LOG)

    def start(self, foreground: bool = False, **daemon_kwargs: Any) -> None:
        """Start the daemon.

        If foreground=True, run in the current process (for debugging).
        Otherwise, fork to background.
        """
        if is_running():
            pid = read_pid()
            print(f"Daemon already running (PID {pid})")
            return

        if foreground:
            self._run_foreground(**daemon_kwargs)
        else:
            self._run_background(**daemon_kwargs)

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

    def _run_background(self, **kwargs: Any) -> None:
        """Start daemon as a background process via subprocess."""
        DATA_DIR.mkdir(parents=True, exist_ok=True)

        # Build command -- run daemon in foreground mode as subprocess
        cmd = [
            sys.executable, "-m", DAEMON_MODULE,
            "start", "--fg",
        ]

        # Pass kwargs as env vars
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

        # Launch
        log_fh = open(DATA_DIR / "stdout.log", "a")
        err_fh = open(DATA_DIR / "stderr.log", "a")

        proc = subprocess.Popen(
            cmd,
            stdout=log_fh,
            stderr=err_fh,
            env=env,
            start_new_session=True,  # detach from terminal
        )

        # Wait a moment and verify it started
        time.sleep(2)
        if proc.poll() is not None:
            print(f"Daemon failed to start (exit code {proc.returncode})")
            print(f"Check {DATA_DIR}/stderr.log for details")
            return

        print(f"AI Daemon started (PID {proc.pid})")
        print(f"  Logs: {DATA_DIR}/daemon.log")
        print(f"  Heartbeat: {HEARTBEAT_FILE}")
        print(f"  Status: ai_daemon status")

    def monitor(self) -> None:
        """Watchdog mode: monitor the daemon and restart if it dies.

        This runs in a loop, checking heartbeat freshness.
        If the daemon dies or hangs, restart it.
        """
        self.logger.log("WATCHDOG: starting monitor mode")

        # Write watchdog PID
        WATCHDOG_PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        WATCHDOG_PID_FILE.write_text(str(os.getpid()))

        try:
            while True:
                if not is_running():
                    self.logger.log("WATCHDOG: daemon not running -- restarting")
                    self._run_background()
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
                    self._run_background()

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
