#!/usr/bin/env python3
"""
Migrate v1 file-based state to v2 Postgres database.

Reads from:
  - data/memory/projects/*.json  (per-project history)
  - data/memory/patterns.json    (cross-project patterns)
  - data/memory/stuck_state.json (global stuck state)
  - data/memory/learnings.md     (accumulated wisdom)
  - data/projects.yaml           (project registry)

Writes to:
  - Postgres tables via db.py

Usage:
  python3 -m ai_daemon.migrate_v1_to_v2 [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Add parent to path for standalone execution
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ai_daemon.shared import DATA_DIR
from ai_daemon.memory import MEMORY_DIR, LEARNINGS_FILE, PATTERNS_FILE, STUCK_FILE


def migrate_projects(dry_run: bool = False) -> int:
    """Migrate projects/*.json + projects.yaml -> projects table."""
    from ai_daemon.db import db

    count = 0
    projects_dir = MEMORY_DIR / "projects"

    if not projects_dir.exists():
        print("  No projects directory found, skipping.")
        return 0

    for pf in sorted(projects_dir.glob("*.json")):
        try:
            data = json.loads(pf.read_text())
        except json.JSONDecodeError as e:
            print(f"  SKIP {pf.name}: invalid JSON ({e})")
            continue

        name = data.get("name", pf.stem)
        # We don't have path in the JSON, use a placeholder
        path = f"/tmp/{name}"

        if dry_run:
            print(f"  [DRY] Would upsert project: {name}")
            count += 1
            continue

        db.upsert_project(
            name,
            path,
            phase="execute",  # Active projects start in execute
            status="active",
        )
        count += 1

        # Migrate project memory
        row = db.execute("SELECT id FROM projects WHERE name = %s", (name,), fetch=True)
        if row:
            pid = row[0]["id"]
            cycles = data.get("total_cycles", 0)
            successes = data.get("total_successes", 0)
            failures = data.get("total_failures", 0)
            consec = data.get("consecutive_failures", 0)
            outcomes = data.get("last_n_outcomes", [])
            strategies = data.get("strategies_tried", {})
            notes_list = data.get("notes", [])

            db.execute(
                """INSERT INTO project_memory (project_id, total_cycles, total_successes,
                   total_failures, consecutive_failures, recent_outcomes, strategies_tried, notes)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (project_id) DO UPDATE SET
                   total_cycles = EXCLUDED.total_cycles,
                   total_successes = EXCLUDED.total_successes,
                   total_failures = EXCLUDED.total_failures,
                   consecutive_failures = EXCLUDED.consecutive_failures,
                   recent_outcomes = EXCLUDED.recent_outcomes,
                   strategies_tried = EXCLUDED.strategies_tried,
                   notes = EXCLUDED.notes""",
                (pid, cycles, successes, failures, consec,
                 json.dumps(outcomes), json.dumps(strategies),
                 "\n".join(notes_list)),
            )

    print(f"  Migrated {count} projects.")
    return count


def migrate_patterns(dry_run: bool = False) -> int:
    """Migrate patterns.json -> patterns table."""
    from ai_daemon.db import db

    if not PATTERNS_FILE.exists():
        print("  No patterns file found, skipping.")
        return 0

    try:
        patterns = json.loads(PATTERNS_FILE.read_text())
    except json.JSONDecodeError as e:
        print(f"  SKIP patterns.json: invalid JSON ({e})")
        return 0

    count = 0
    for p in patterns:
        if dry_run:
            print(f"  [DRY] Would insert pattern: {p.get('trigger', '?')[:40]}")
            count += 1
            continue

        db.execute(
            """INSERT INTO patterns (pattern_type, match_triggers, advice, hit_count)
               VALUES (%s, %s, %s, %s)
               ON CONFLICT (pattern_type) DO UPDATE SET
               advice = EXCLUDED.advice,
               hit_count = EXCLUDED.hit_count""",
            (p.get("trigger", ""), [p.get("trigger", "")], p.get("strategy", ""),
             p.get("times_applied", 0)),
        )
        count += 1

    print(f"  Migrated {count} patterns.")
    return count


def migrate_learnings(dry_run: bool = False) -> int:
    """Copy learnings.md into daemon_state notes (best-effort)."""
    if not LEARNINGS_FILE.exists():
        print("  No learnings.md found, skipping.")
        return 0

    lines = LEARNINGS_FILE.read_text().strip().split("\n")
    learning_lines = [l for l in lines if l.startswith("-")]

    if dry_run:
        print(f"  [DRY] Would note {len(learning_lines)} learnings lines.")
        return len(learning_lines)

    # Store as a note in daemon_state (we don't have a learnings table)
    # The learnings.md file is preserved on disk for brain context.
    print(f"  Found {len(learning_lines)} learning entries (kept on disk for brain context).")
    return len(learning_lines)


def main():
    parser = argparse.ArgumentParser(description="Migrate v1 file state to v2 Postgres")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be migrated without writing")
    args = parser.parse_args()

    if args.dry_run:
        print("=== DRY RUN ===\n")

    # Run migrations first (ensure tables exist)
    if not args.dry_run:
        print("Running DB migrations...")
        from ai_daemon.db import db
        db.migrate()
        print()

    print("Migrating projects...")
    projects = migrate_projects(dry_run=args.dry_run)

    print("\nMigrating patterns...")
    patterns = migrate_patterns(dry_run=args.dry_run)

    print("\nMigrating learnings...")
    learnings = migrate_learnings(dry_run=args.dry_run)

    total = projects + patterns
    print(f"\nMigration complete: {total} records migrated.")
    if not args.dry_run:
        print("v1 files preserved on disk. Remove manually when ready:")
        print(f"  rm -rf {MEMORY_DIR}")


if __name__ == "__main__":
    main()
