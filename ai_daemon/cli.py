"""
AI Daemon CLI -- control the always-running builder.

Commands:
    ai_daemon start [--fg]       Start the daemon
    ai_daemon stop               Stop the daemon
    ai_daemon restart            Restart the daemon
    ai_daemon status             Show current status
    ai_daemon pause              Pause (finish current task, then idle)
    ai_daemon resume             Resume from pause
    ai_daemon log [N]            Show last N log lines
    ai_daemon inbox              Show inbox status
    ai_daemon add-project NAME   Add project to inbox
    ai_daemon monitor            Start watchdog monitor
"""

from __future__ import annotations

import argparse
import json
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
from .watchdog import Watchdog


def cmd_start(args: argparse.Namespace) -> int:
    """Start the daemon."""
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
    """Stop the daemon."""
    from .daemon import Daemon
    daemon = Daemon()
    daemon.stop()
    return 0


def cmd_restart(args: argparse.Namespace) -> int:
    """Restart the daemon."""
    from .daemon import Daemon
    daemon = Daemon()
    daemon.stop()
    time.sleep(2)
    wd = Watchdog()
    wd.start(cycle_delay=args.delay)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """Show daemon status."""
    pid = read_pid()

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
        print(json.dumps({"pid": pid, "heartbeat": hb, "status": st}, indent=2))
        return 0

    # ASCII status display
    running = is_running()
    status_str = "RUNNING" if running else "STOPPED"
    phase = hb.get("phase", "unknown")
    updated = hb.get("updated_at_iso", "?")

    print(f"  AI DAEMON STATUS")
    print(f"  {'=' * 40}")
    print(f"  State:    {status_str}")
    print(f"  PID:      {pid or 'none'}")
    print(f"  Phase:    {phase}")
    print(f"  Updated:  {updated}")

    if running and "updated_at" in hb:
        age = time.time() - hb["updated_at"]
        if age > 300 and phase != "paused":
            print(f"  WARNING:  heartbeat {age:.0f}s old (may be hung)")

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
    """Start watchdog monitor."""
    wd = Watchdog()
    wd.monitor()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ai_daemon",
        description="Always-running autonomous AI builder daemon",
    )
    sub = parser.add_subparsers(dest="command", help="Commands")

    # start
    p_start = sub.add_parser("start", help="Start the daemon")
    p_start.add_argument("--fg", action="store_true", help="Run in foreground")
    p_start.add_argument("--delay", type=float, default=10.0, help="Cycle delay (seconds)")
    p_start.add_argument("--crash-cooldown", type=float, default=60.0, help="Crash cooldown (seconds)")
    p_start.add_argument("--brain-model", type=str, default="", help="Model for brain (e.g. zai/glm-5.1)")
    p_start.add_argument("--brain-provider", type=str, default="", help="Provider for brain")
    p_start.add_argument("--rfl-iterations", type=int, default=3, help="RFL iterations for deep thinking")

    # stop
    sub.add_parser("stop", help="Stop the daemon")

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
    sub.add_parser("monitor", help="Start watchdog monitor")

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
    }

    handler = commands.get(args.command)
    if handler:
        return handler(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
