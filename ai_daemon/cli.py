"""
AI Daemon CLI -- control the always-running builder.

Commands:
    ai_daemon start [--fg]       Start the daemon (with watchdog supervisor)
    ai_daemon stop               Stop daemon + watchdog
    ai_daemon restart            Restart the daemon
    ai_daemon status             Show current status
    ai_daemon pause              Pause (finish current task, then idle)
    ai_daemon resume             Resume from pause
    ai_daemon log [N]            Show last N log lines
    ai_daemon inbox              Show inbox status
    ai_daemon add-project NAME   Add project to inbox
    ai_daemon monitor            Start watchdog monitor (legacy standalone)
    ai_daemon install            Install systemd user service
    ai_daemon uninstall          Remove systemd user service
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from .shared import (
    DATA_DIR, HEARTBEAT_FILE, STATUS_FILE, LOG_FILE,
    INBOX_DIR, PAUSE_FILE,
    DaemonLogger,
    is_running, read_pid,
    do_pause, do_resume,
)
from .watchdog import (
    Watchdog, WATCHDOG_PID_FILE,
    is_watchdog_running, read_watchdog_pid,
)

# v2 imports (lazy -- only used when --v2 flag is passed)
# from .db import db

# ── systemd paths ─────────────────────────────────────────────────────

SYSTEMD_DIR = Path.home() / ".config" / "systemd" / "user"
SERVICE_NAME = "ai_daemon.service"
SERVICE_FILE = SYSTEMD_DIR / SERVICE_NAME


def _make_service_unit() -> str:
    """Generate systemd user service unit file content."""
    python = sys.executable
    workdir = Path.home() / "zion" / "projects" / "ai_daemon"
    return f"""[Unit]
Description=AI Daemon - Always-running autonomous builder
After=network-online.target
Wants=network-online.target

[Service]
Type=forking
ExecStart={python} -m ai_daemon start
ExecStop={python} -m ai_daemon stop
WorkingDirectory={workdir}
Restart=on-failure
RestartSec=30

# Watchdog handles daemon restarts; systemd just keeps watchdog alive
PIDFile={DATA_DIR}/watchdog.pid

# Environment
Environment=PATH={os.environ.get('PATH', '/usr/local/bin:/usr/bin:/bin')}
Environment=HOME={Path.home()}

[Install]
WantedBy=default.target
"""


def cmd_start(args: argparse.Namespace) -> int:
    """Start the daemon (with watchdog supervisor)."""
    # v2 mode: use DaemonV2 directly
    if getattr(args, 'v2', False):
        from .daemon_v2 import DaemonV2
        daemon = DaemonV2()
        daemon.start()
        return 0

    wd = Watchdog()
    wd.start(
        foreground=args.fg,
        cycle_delay=args.delay,
        crash_cooldown=args.crash_cooldown,
        brain_model=getattr(args, 'brain_model', ''),
        brain_provider=getattr(args, 'brain_provider', ''),
        rfl_iterations=getattr(args, 'rfl_iterations', 3),
    )
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    """Stop daemon + watchdog. Kill watchdog first to prevent restart."""
    stopped_something = False

    # Stop the watchdog FIRST so it doesn't restart the daemon
    if is_watchdog_running():
        wpid = read_watchdog_pid()
        if wpid:
            try:
                os.kill(wpid, signal.SIGTERM)
                print(f"Sent SIGTERM to watchdog (PID {wpid})")
                for _ in range(10):
                    time.sleep(0.3)
                    if not is_watchdog_running():
                        break
                else:
                    try:
                        os.kill(wpid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                print("Watchdog stopped")
                stopped_something = True
            except ProcessLookupError:
                print("Watchdog already stopped")
        # Clean up watchdog PID file
        try:
            WATCHDOG_PID_FILE.unlink()
        except FileNotFoundError:
            pass
    else:
        print("Watchdog not running")

    # Now stop the daemon
    if is_running():
        pid = read_pid()
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)
                print(f"Sent SIGTERM to daemon (PID {pid})")
                for _ in range(30):
                    time.sleep(0.5)
                    if not is_running():
                        break
                else:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                print("Daemon stopped")
                stopped_something = True
            except ProcessLookupError:
                print("Daemon already stopped")
    else:
        print("Daemon not running")

    # Clean up stale PID files
    from .shared import remove_pid
    if not is_running():
        remove_pid()
    try:
        WATCHDOG_PID_FILE.unlink()
    except FileNotFoundError:
        pass

    return 0 if stopped_something else 1


def cmd_restart(args: argparse.Namespace) -> int:
    """Restart the daemon."""
    # Use stop (kills watchdog first, then daemon)
    class FakeArgs:
        pass
    cmd_stop(FakeArgs())
    time.sleep(2)
    # Start fresh
    wd = Watchdog()
    wd.start(cycle_delay=args.delay)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """Show daemon status."""
    pid = read_pid()
    wpid = read_watchdog_pid()

    # Read heartbeat
    hb = {}
    try:
        hb = json.loads(HEARTBEAT_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    # Read status
    st = {}
    try:
        st = json.loads(STATUS_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    if args.json:
        print(json.dumps({
            "pid": pid, "watchdog_pid": wpid,
            "heartbeat": hb, "status": st,
        }, indent=2))
        return 0

    # ASCII status display
    running = is_running()
    watchdog_ok = is_watchdog_running()
    status_str = "RUNNING" if running else "STOPPED"
    wd_str = "RUNNING" if watchdog_ok else "STOPPED"
    phase = hb.get("phase", "unknown")
    updated = hb.get("updated_at_iso", "?")

    print(f"  AI DAEMON STATUS")
    print(f"  {'=' * 40}")
    print(f"  Daemon:    {status_str}")
    print(f"  Watchdog:  {wd_str}")
    print(f"  PID:       {pid or 'none'}")
    print(f"  WD PID:    {wpid or 'none'}")
    print(f"  Phase:     {phase}")
    print(f"  Updated:   {updated}")

    if running and "updated_at" in hb:
        age = time.time() - hb["updated_at"]
        if age > 300 and phase != "paused":
            print(f"  WARNING:   heartbeat {age:.0f}s old (may be hung)")

    stats = st.get("stats", st)
    if stats:
        print()
        print(f"  Uptime:       {stats.get('uptime_h', '?')}h")
        print(f"  Cycles:       {stats.get('total_cycles', 0)}")
        print(f"  Successes:    {stats.get('total_successes', 0)}")
        print(f"  Failures:     {stats.get('total_failures', 0)}")
        print(f"  Crashes:      {stats.get('total_crashes', 0)}")
        print(f"  Brain calls:  {stats.get('total_brain_calls', 0)}")
        print(f"  Success rate: {stats.get('success_rate', '?')}")
        if stats.get("last_project"):
            print(f"  Last project: {stats['last_project']}")
        if stats.get("last_task"):
            print(f"  Last task:    {stats['last_task']}")

    # Autodev state
    autodev = st.get("autodev", {})
    if autodev:
        print()
        active = autodev.get("active_project")
        if active:
            print(f"  Active:       {active.get('name')} ({active.get('progress_pct', 0)}%)")
        print(f"  Backlog:      {autodev.get('backlog_count', 0)} projects")
        print(f"  Completed:    {autodev.get('completed_count', 0)}")

    return 0


def cmd_pause(args: argparse.Namespace) -> int:
    """Pause the daemon."""
    if not is_running():
        print("Daemon is not running")
        return 1
    do_pause()
    print("Daemon will pause after current task")
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    """Resume the daemon."""
    do_resume()
    print("Daemon resumed")
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    """Show recent log lines."""
    n = args.lines or 50
    try:
        lines = LOG_FILE.read_text().strip().split("\n")
        for line in lines[-n:]:
            print(line)
    except FileNotFoundError:
        print("(no log file yet)")
    return 0


def cmd_inbox(args: argparse.Namespace) -> int:
    """Show inbox status or add a project."""
    if hasattr(args, 'inbox_command') and args.inbox_command == 'add-project':
        return _add_project_to_inbox(args)
    return _show_inbox()


def _show_inbox() -> int:
    inbox = INBOX_DIR
    inbox.mkdir(parents=True, exist_ok=True)
    files = [f.name for f in inbox.iterdir() if f.name != "processed" and not f.is_dir()]
    processed = inbox / "processed"
    proc_count = len(list(processed.iterdir())) if processed.exists() else 0

    print(f"  INBOX: {inbox}")
    print(f"  Pending:   {len(files)}")
    print(f"  Processed: {proc_count}")
    if files:
        print()
        for f in files:
            print(f"    {f}")
    return 0


def _add_project_to_inbox(args: argparse.Namespace) -> int:
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    data = {
        "type": "project",
        "name": args.name,
        "description": getattr(args, 'description', '') or '',
        "path": getattr(args, 'path', '') or f"~/zion/projects/{args.name}",
        "language": getattr(args, 'language', '') or '',
        "priority": getattr(args, 'priority', 5),
        "approve": True,
    }
    fname = f"project_{args.name}_{int(time.time())}.json"
    (INBOX_DIR / fname).write_text(json.dumps(data, indent=2))
    print(f"Added project '{args.name}' to inbox ({fname})")
    return 0


def cmd_monitor(args: argparse.Namespace) -> int:
    """Start watchdog monitor (legacy standalone)."""
    wd = Watchdog()
    wd.monitor()
    return 0


def cmd__watchdog_bg(args: argparse.Namespace) -> int:
    """Internal: run as background watchdog supervisor."""
    wd = Watchdog()
    wd.run_background_supervisor()
    return 0


def cmd_install(args: argparse.Namespace) -> int:
    """Install systemd user service."""
    SYSTEMD_DIR.mkdir(parents=True, exist_ok=True)

    unit_content = _make_service_unit()
    SERVICE_FILE.write_text(unit_content)
    print(f"Written {SERVICE_FILE}")

    # Reload systemd
    result = subprocess.run(
        ["systemctl", "--user", "daemon-reload"],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        print(f"daemon-reload failed: {result.stderr}")
        return 1

    if args.enable:
        result = subprocess.run(
            ["systemctl", "--user", "enable", SERVICE_NAME],
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            print(f"enable failed: {result.stderr}")
            return 1
        print("Service enabled (will start on boot)")

    if args.start:
        result = subprocess.run(
            ["systemctl", "--user", "start", SERVICE_NAME],
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            print(f"start failed: {result.stderr}")
            return 1
        print("Service started")
    else:
        print(f"To start now:  systemctl --user start {SERVICE_NAME}")
    print(f"To enable boot: systemctl --user enable {SERVICE_NAME}")
    print(f"To check:       systemctl --user status {SERVICE_NAME}")
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    """Remove systemd user service."""
    # Stop if running
    subprocess.run(
        ["systemctl", "--user", "stop", SERVICE_NAME],
        capture_output=True, text=True,
    )
    subprocess.run(
        ["systemctl", "--user", "disable", SERVICE_NAME],
        capture_output=True, text=True,
    )

    try:
        SERVICE_FILE.unlink()
        print(f"Removed {SERVICE_FILE}")
    except FileNotFoundError:
        print("Service file not found (already removed)")

    subprocess.run(
        ["systemctl", "--user", "daemon-reload"],
        capture_output=True, text=True,
    )
    print("Service uninstalled")
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    """Run database migrations for v2."""
    from .db import db
    db.migrate()
    print("Database migration complete.")
    return 0


def cmd_phase(args: argparse.Namespace) -> int:
    """Show or set project phase (v2)."""
    from .db import db
    project = db.get_project(args.name)
    if not project:
        print(f"Project '{args.name}' not found.")
        return 1

    if args.set:
        valid = {"onboard", "plan", "execute", "review", "complete"}
        if args.set not in valid:
            print(f"Invalid phase '{args.set}'. Valid: {', '.join(sorted(valid))}")
            return 1
        db.upsert_project(args.name, project['path'], phase=args.set)
        print(f"Phase for '{args.name}' set to: {args.set}")
    else:
        memory = db.get_project_memory(project['id'])
        total = project.get('total_tasks', 0) or 0
        done = project.get('done_tasks', 0) or 0
        consec = memory.get('consecutive_failures', 0) if memory else 0
        print(f"  Project:  {args.name}")
        print(f"  Phase:    {project.get('phase', 'unknown')}")
        print(f"  Status:   {project.get('status', 'unknown')}")
        print(f"  Progress: {done}/{total} tasks")
        print(f"  Failures: {consec} consecutive")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ai_daemon",
        description="Always-running autonomous AI builder daemon",
    )
    sub = parser.add_subparsers(dest="command", help="Commands")

    # start
    p_start = sub.add_parser("start", help="Start the daemon (with watchdog)")
    p_start.add_argument("--fg", action="store_true", help="Run in foreground (no watchdog)")
    p_start.add_argument("--delay", type=float, default=10.0, help="Cycle delay (seconds)")
    p_start.add_argument("--crash-cooldown", type=float, default=60.0, help="Crash cooldown (seconds)")
    p_start.add_argument("--brain-model", type=str, default="", help="Model for brain (e.g. zai/glm-5.1)")
    p_start.add_argument("--brain-provider", type=str, default="", help="Provider for brain")
    p_start.add_argument("--rfl-iterations", type=int, default=3, help="RFL iterations for deep thinking")
    p_start.add_argument("--v2", action="store_true", help="Use DaemonV2 (Postgres-backed)")

    # stop
    sub.add_parser("stop", help="Stop daemon + watchdog")

    # restart
    p_restart = sub.add_parser("restart", help="Restart the daemon")
    p_restart.add_argument("--delay", type=float, default=10.0)

    # status
    p_status = sub.add_parser("status", help="Show daemon status")
    p_status.add_argument("--json", action="store_true")

    # pause / resume
    sub.add_parser("pause", help="Pause the daemon")
    sub.add_parser("resume", help="Resume the daemon")

    # log
    p_log = sub.add_parser("log", help="Show recent log lines")
    p_log.add_argument("lines", type=int, nargs="?", default=50)

    # inbox
    p_inbox = sub.add_parser("inbox", help="Show inbox or add project")
    p_inbox_sub = p_inbox.add_subparsers(dest="inbox_command")
    p_add = p_inbox_sub.add_parser("add-project", help="Add a project to the inbox")
    p_add.add_argument("name", type=str)
    p_add.add_argument("--description", "-d", type=str, default="")
    p_add.add_argument("--path", "-p", type=str, default="")
    p_add.add_argument("--language", "-l", type=str, default="")
    p_add.add_argument("--priority", type=int, default=5)

    # monitor
    sub.add_parser("monitor", help="Start watchdog monitor (legacy standalone)")

    # install / uninstall
    p_install = sub.add_parser("install", help="Install systemd user service")
    p_install.add_argument("--enable", action="store_true", help="Enable (start on boot)")
    p_install.add_argument("--start", action="store_true", help="Start service now")

    sub.add_parser("uninstall", help="Remove systemd user service")

    # v2 commands
    sub.add_parser("migrate", help="Run database migrations (v2)")

    p_phase = sub.add_parser("phase", help="Show or set project phase (v2)")
    p_phase.add_argument("name", type=str, help="Project name")
    p_phase.add_argument("--set", type=str, default="", help="Set phase to this value")

    # Internal commands (not shown in help)
    p_wd = sub.add_parser("_watchdog_bg", help=argparse.SUPPRESS)

    args = parser.parse_args(argv)

    if not args.command:
        parser.print_help()
        return 0

    commands = {
        "start": cmd_start,
        "stop": cmd_stop,
        "restart": cmd_restart,
        "status": cmd_status,
        "pause": cmd_pause,
        "resume": cmd_resume,
        "log": cmd_log,
        "inbox": cmd_inbox,
        "monitor": cmd_monitor,
        "install": cmd_install,
        "uninstall": cmd_uninstall,
        "_watchdog_bg": cmd__watchdog_bg,
        "migrate": cmd_migrate,
        "phase": cmd_phase,
    }

    handler = commands.get(args.command)
    if handler:
        return handler(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
