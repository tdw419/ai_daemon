"""
Shared utilities for the daemon -- logger, paths, heartbeat, PID, pause.
"""

from __future__ import annotations

import json
import os
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ── Paths ──────────────────────────────────────────────────────────────

DAEMON_DIR = Path.home() / "zion/projects/ai_daemon"
DATA_DIR = DAEMON_DIR / "data"
PID_FILE = DATA_DIR / "ai_daemon.pid"
HEARTBEAT_FILE = DATA_DIR / "heartbeat.json"
STATUS_FILE = DATA_DIR / "status.json"
INBOX_DIR = DATA_DIR / "inbox"
LOG_FILE = DATA_DIR / "daemon.log"
PAUSE_FILE = DATA_DIR / "pause"
STATS_FILE = DATA_DIR / "stats.json"

# ── Heartbeat ──────────────────────────────────────────────────────────

def write_heartbeat(phase: str, **extra: Any) -> None:
    data = {
        "status": "running",
        "phase": phase,
        "pid": os.getpid(),
        "updated_at": time.time(),
        "updated_at_iso": datetime.now(timezone.utc).isoformat(),
        **extra,
    }
    HEARTBEAT_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = HEARTBEAT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(HEARTBEAT_FILE)

def write_status(stats: dict[str, Any]) -> None:
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATUS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(stats, indent=2, default=str) + "\n")
    tmp.replace(STATUS_FILE)

# ── PID ────────────────────────────────────────────────────────────────

def write_pid() -> None:
    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()))

def remove_pid() -> None:
    try: PID_FILE.unlink()
    except FileNotFoundError: pass

def read_pid() -> int | None:
    try: return int(PID_FILE.read_text().strip())
    except (FileNotFoundError, ValueError): return None

def is_running() -> bool:
    pid = read_pid()
    if pid is None: return False
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        remove_pid()
        return False
    # kill(pid, 0) succeeds for zombies too -- check /proc
    try:
        state = Path(f"/proc/{pid}/stat").read_text().split()[2]
        if state in ("Z",):
            return False
    except (FileNotFoundError, IndexError):
        pass
    return True

# ── Pause ──────────────────────────────────────────────────────────────

def is_paused() -> bool: return PAUSE_FILE.exists()
def do_pause() -> None: PAUSE_FILE.parent.mkdir(parents=True, exist_ok=True); PAUSE_FILE.touch()
def do_resume() -> None:
    try: PAUSE_FILE.unlink()
    except FileNotFoundError: pass

# ── Logger ─────────────────────────────────────────────────────────────

class DaemonLogger:
    def __init__(self, path: Path = LOG_FILE, max_bytes: int = 5_000_000) -> None:
        self.path = path
        self.max_bytes = max_bytes

    def log(self, msg: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{ts}] {msg}\n"
        try:
            if self.path.exists() and self.path.stat().st_size > self.max_bytes:
                backup = self.path.with_suffix(".log.1")
                if backup.exists(): backup.unlink()
                self.path.rename(backup)
        except Exception: pass
        try:
            with open(self.path, "a") as f: f.write(line)
        except Exception: pass

    @property
    def recent(self, n: int = 50) -> list[str]:
        try:
            lines = self.path.read_text().strip().split("\n")
            return lines[-n:]
        except Exception: return []
