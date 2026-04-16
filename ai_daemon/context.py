"""
Context -- assembles project state for the brain to think about.

Gathers: project structure, recent git history, task list status,
outcome history, test results, and current file changes.
Formats it into a compact but informative snapshot.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any


def assemble_project_context(
    project_path: Path,
    project_name: str,
    tasks: list[dict] | None = None,
    progress_pct: float = 0.0,
    language: str = "",
    phase: str = "",
    max_lines: int = 150,
) -> str:
    """Build a project state summary for the brain.

    Keeps it compact -- the brain doesn't need the full codebase,
    just enough to make good decisions.
    """
    parts: list[str] = []

    parts.append(f"Project: {project_name}")
    parts.append(f"Path: {project_path}")
    parts.append(f"Language: {language or 'unknown'}")
    parts.append(f"Progress: {progress_pct:.0f}%")
    if phase:
        parts.append(f"Phase: {phase}")
    parts.append("")

    # Task status
    if tasks:
        done = sum(1 for t in tasks if t.get("status") == "done")
        pending = sum(1 for t in tasks if t.get("status") == "pending")
        failed = sum(1 for t in tasks if t.get("status") == "failed")
        parts.append(f"Tasks: {done} done, {pending} pending, {failed} failed ({len(tasks)} total)")

        # Show pending tasks
        pending_tasks = [t for t in tasks if t.get("status") == "pending"]
        if pending_tasks:
            parts.append("")
            parts.append("Pending tasks:")
            for t in pending_tasks[:10]:
                title = t.get("title", "?")
                desc = t.get("description", "")
                line = f"  - {title}"
                if desc:
                    line += f": {desc[:80]}"
                parts.append(line)

        # Show recently failed tasks
        failed_tasks = [t for t in tasks if t.get("status") == "failed"]
        if failed_tasks:
            parts.append("")
            parts.append("Failed tasks:")
            for t in failed_tasks[:5]:
                title = t.get("title", "?")
                outcome = t.get("outcome", "")
                line = f"  - {title}"
                if outcome:
                    line += f": {outcome[:80]}"
                parts.append(line)
        parts.append("")

    # Project structure
    if project_path.exists():
        structure = _get_structure(project_path, max_lines=40)
        if structure:
            parts.append("Structure:")
            parts.append(structure)
            parts.append("")

        # Recent git log
        git_log = _get_git_log(project_path, n=10)
        if git_log:
            parts.append("Recent commits:")
            parts.append(git_log)
            parts.append("")

        # Uncommitted changes
        changes = _get_uncommitted(project_path)
        if changes:
            parts.append("Uncommitted changes:")
            parts.append(changes)
            parts.append("")

    return "\n".join(parts)


def assemble_outcome_history(
    outcomes: list[dict],
    max_outcomes: int = 10,
) -> str:
    """Format recent outcomes for the brain."""
    if not outcomes:
        return "(no previous outcomes)"

    parts: list[str] = []
    for o in outcomes[-max_outcomes:]:
        status = o.get("status", "?")
        task_id = o.get("task_id", "?")
        duration = o.get("duration_s", 0)
        errors = o.get("errors", "[]")

        line = f"- [{status.upper()}] task={task_id} duration={duration:.0f}s"

        # Parse tests
        before = o.get("tests_before", "[0,0]")
        after = o.get("tests_after", "[0,0]")
        try:
            if isinstance(before, str):
                before = json.loads(before)
            if isinstance(after, str):
                after = json.loads(after)
            line += f" tests={before[0]}/{before[1]}->{after[0]}/{after[1]}"
        except (json.JSONDecodeError, TypeError, IndexError):
            pass

        parts.append(line)

        # Show errors
        try:
            if isinstance(errors, str):
                errors = json.loads(errors)
            if errors:
                for e in errors[:3]:
                    parts.append(f"  Error: {str(e)[:120]}")
        except (json.JSONDecodeError, TypeError):
            pass

    return "\n".join(parts)


# ── Helpers ────────────────────────────────────────────────────────────

def _get_structure(path: Path, max_lines: int = 40) -> str:
    """Get a compact tree view."""
    try:
        result = subprocess.run(
            ["find", str(path), "-maxdepth", "3",
             "-not", "-path", "*/node_modules/*",
             "-not", "-path", "*/.git/*",
             "-not", "-path", "*/__pycache__/*",
             "-not", "-path", "*/target/*",
             "-not", "-path", "*/.venv/*",
             "-not", "-path", "*/data/*",
             "-type", "f"],
            capture_output=True, text=True, timeout=10,
        )
        files = result.stdout.strip().split("\n")
        lines = []
        for f in files[:max_lines]:
            try:
                rel = Path(f).relative_to(path)
                lines.append(f"  {rel}")
            except ValueError:
                pass
        if len(files) > max_lines:
            lines.append(f"  ... and {len(files) - max_lines} more files")
        return "\n".join(lines)
    except Exception:
        return "  (could not read structure)"


def _get_git_log(path: Path, n: int = 10) -> str:
    """Recent git commits."""
    try:
        result = subprocess.run(
            ["git", "log", f"-{n}", "--oneline", "--no-decorate"],
            cwd=str(path),
            capture_output=True, text=True, timeout=10,
        )
        output = result.stdout.strip()
        if output:
            lines = output.split("\n")
            return "\n".join(f"  {l}" for l in lines)
        return ""
    except Exception:
        return ""


def _get_uncommitted(path: Path) -> str:
    """Show uncommitted changes."""
    try:
        result = subprocess.run(
            ["git", "status", "--short"],
            cwd=str(path),
            capture_output=True, text=True, timeout=10,
        )
        output = result.stdout.strip()
        if output:
            lines = output.split("\n")[:20]
            return "\n".join(f"  {l}" for l in lines)
        return ""
    except Exception:
        return ""
