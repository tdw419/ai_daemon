"""
Notifier -- send daemon updates to WhatsApp via the Hermes bridge.

Uses the WhatsApp bridge REST API (localhost:3000) to push messages.
Falls back gracefully if the bridge is down.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen
from urllib.error import URLError

from .shared import DaemonLogger


# ── Config ────────────────────────────────────────────────────────────

BRIDGE_URL = os.getenv("WHATSAPP_BRIDGE_URL", "http://localhost:3000")
HOME_CHANNEL = os.getenv("WHATSAPP_HOME_CHANNEL", "")

# Also try reading from hermes config
def _load_home_channel() -> str:
    """Read WhatsApp home channel from hermes config."""
    if HOME_CHANNEL:
        return HOME_CHANNEL
    try:
        config_path = Path.home() / ".hermes" / "config.yaml"
        if config_path.exists():
            import re
            text = config_path.read_text()
            m = re.search(r"WHATSAPP_HOME_CHANNEL:\s*(\S+)", text)
            if m:
                return m.group(1)
    except Exception:
        pass
    # Fallback: try .env
    try:
        env_path = Path.home() / ".hermes" / ".env"
        if env_path.exists():
            for line in env_path.read_text().splitlines():
                if line.startswith("WHATSAPP_HOME_CHANNEL="):
                    return line.split("=", 1)[1].strip()
    except Exception:
        pass
    return ""


# ── Rate limiting ─────────────────────────────────────────────────────

_MIN_INTERVAL: dict[str, float] = {
    "cycle": 300.0,       # 5 min between routine cycle updates
    "success": 0.0,       # always send
    "failure": 0.0,       # always send
    "crash": 0.0,         # always send
    "needs_human": 0.0,   # always send
    "milestone": 0.0,     # always send
    "startup": 0.0,       # always send
    "shutdown": 0.0,      # always send
}

_last_sent: dict[str, float] = {}


def _should_send(event_type: str) -> bool:
    """Rate limit: skip if same event type sent recently."""
    min_interval = _MIN_INTERVAL.get(event_type, 60.0)
    now = time.time()
    last = _last_sent.get(event_type, 0)
    if now - last < min_interval:
        return False
    _last_sent[event_type] = now
    return True


# ── Core send ─────────────────────────────────────────────────────────

def _send_whatsapp(chat_id: str, message: str) -> bool:
    """Send a message via the WhatsApp bridge. Returns True on success."""
    try:
        payload = json.dumps({"chatId": chat_id, "message": message}).encode()
        req = Request(
            f"{BRIDGE_URL}/send",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=10) as resp:
            if resp.status == 200:
                data = json.loads(resp.read())
                return data.get("success", False)
        return False
    except (URLError, OSError, json.JSONDecodeError):
        return False


def _bridge_health() -> bool:
    """Check if the bridge is alive."""
    try:
        req = Request(f"{BRIDGE_URL}/health", method="GET")
        with urlopen(req, timeout=5) as resp:
            return resp.status == 200
    except (URLError, OSError):
        return False


# ── Public API ────────────────────────────────────────────────────────

class Notifier:
    """Send daemon updates to WhatsApp."""

    def __init__(self, logger: DaemonLogger, enabled: bool = True) -> None:
        self.logger = logger
        self.enabled = enabled
        self._chat_id = _load_home_channel()
        self._bridge_ok: bool | None = None

        if self.enabled and not self._chat_id:
            self.logger.log("NOTIFIER: no WhatsApp home channel found, disabling")
            self.enabled = False

        if self.enabled:
            self._bridge_ok = _bridge_health()
            status = "bridge OK" if self._bridge_ok else "bridge DOWN (will retry)"
            self.logger.log(f"NOTIFIER: WhatsApp enabled (chat={self._chat_id[:20]}..., {status})")

    def _send(self, message: str, event_type: str = "cycle") -> bool:
        """Send with rate limiting and fallback."""
        if not self.enabled:
            return False

        if not _should_send(event_type):
            return False

        # Re-check bridge if it was down
        if not self._bridge_ok:
            self._bridge_ok = _bridge_health()
            if not self._bridge_ok:
                return False

        ok = _send_whatsapp(self._chat_id, message)
        if not ok:
            self._bridge_ok = False
        return ok

    def notify_startup(self, pid: int, brain_model: str) -> None:
        self._send(
            f"🤖 *Daemon started*\n"
            f"PID: {pid}\n"
            f"Brain: {brain_model or 'default'}",
            event_type="startup",
        )

    def notify_shutdown(self, cycles: int, successes: int, uptime_h: float) -> None:
        self._send(
            f"🤖 *Daemon stopped*\n"
            f"Cycles: {cycles} | Successes: {successes}\n"
            f"Uptime: {uptime_h:.1f}h",
            event_type="shutdown",
        )

    def notify_success(self, project: str, task: str, summary: str, cycle: int) -> None:
        # Truncate summary
        short = summary[:120] + ("..." if len(summary) > 120 else "")
        self._send(
            f"🤖 *Task done* #{cycle}\n"
            f"📦 {project}\n"
            f"✅ {task}\n"
            f"_{short}_",
            event_type="success",
        )

    def notify_failure(self, project: str, task: str, summary: str, attempt: int, max_attempts: int) -> None:
        short = summary[:120] + ("..." if len(summary) > 120 else "")
        self._send(
            f"🤖 *Task failed*\n"
            f"📦 {project}\n"
            f"❌ {task}\n"
            f"Attempt {attempt}/{max_attempts}\n"
            f"_{short}_",
            event_type="failure",
        )

    def notify_crash(self, crash_num: int, error: str) -> None:
        short = error[:150] + ("..." if len(error) > 150 else "")
        self._send(
            f"🤖 *Daemon crash* #{crash_num}\n"
            f"💥 {short}",
            event_type="crash",
        )

    def notify_needs_human(self, project: str, reason: str) -> None:
        short = reason[:200] + ("..." if len(reason) > 200 else "")
        self._send(
            f"🤖 *Needs human*\n"
            f"📦 {project}\n"
            f"⏸️ {short}",
            event_type="needs_human",
        )

    def notify_milestone(self, project: str, milestone: str) -> None:
        self._send(
            f"🤖 *Milestone*\n"
            f"📦 {project}\n"
            f"🏆 {milestone}",
            event_type="milestone",
        )

    def notify_project_complete(self, project: str, total_tasks: int) -> None:
        self._send(
            f"🤖 *Project complete*\n"
            f"📦 {project}\n"
            f"🏁 {total_tasks} tasks done",
            event_type="milestone",
        )

    def notify_planning(self, project: str, num_tasks: int) -> None:
        self._send(
            f"🤖 *Planned*\n"
            f"📦 {project}\n"
            f"📋 {num_tasks} tasks generated",
            event_type="cycle",
        )
