# AI Daemon -- AI Agent Guide

Zero-context reference for AI agents working with this project.
Every claim verified against source code as of commit 3778bc7.

## What This Is

An always-running autonomous coding daemon. It picks projects from a queue,
plans tasks with LLM-powered thinking, executes them via hermes subprocesses,
and self-improves through reflection and possibility exploration.

Two versions exist:
- **v1** (`daemon.py`, 880 lines): File-backed, monolithic, production-tested.
- **v2** (`daemon_v2.py`, 866 lines): Postgres-backed, phase dispatch, cleaner architecture. **Active development target.**

## Quick Reference

```bash
# Run tests (phases.py has 22 inline unit tests)
python3 -m ai_daemon.phases

# Start v2 daemon (requires Postgres)
python3 -m ai_daemon start --v2

# Start v1 daemon (file-backed, works without Postgres)
python3 -m ai_daemon start

# Stop daemon + watchdog
python3 -m ai_daemon stop

# Status check
python3 -m ai_daemon status

# Database migration (v2 only)
python3 -m ai_daemon migrate

# Phase inspection (v2 only)
python3 -m ai_daemon phase PROJECT_NAME
python3 -m ai_daemon phase PROJECT_NAME --set execute
```

## Architecture

### File Map (source files only)

```
ai_daemon/
  __init__.py           (6)    Package init, version 0.1.0
  __main__.py           (8)    Entry point: python -m ai_daemon
  cli.py              (543)    CLI: start/stop/status/pause/resume/log/inbox/migrate/phase
  daemon.py           (880)    v1 daemon: monolithic loop, file-backed
  daemon_v2.py        (866)    v2 daemon: phase dispatch, Postgres-backed
  db.py               (461)    Database layer: all SQL lives here, singleton `db`
  phases.py           (215)    Pure function phase transitions, 22 inline tests
  brain.py            (419)    LLM thinking: RFL templates or hermes fallback
  context.py          (206)    Assembles project state snapshots for brain
  explorer.py         (534)    Possibility tree integration (divergent exploration)
  reflector.py        (395)    Self-reflection after execution cycles
  memory.py           (567)    Project memory: patterns, stuck detection, learnings
  watchdog.py         (346)    Process supervisor: heartbeat monitoring, auto-restart
  notifier.py         (227)    WhatsApp notifications via Hermes bridge
  shared.py           (114)    Logger, paths, heartbeat, PID, pause flag
  migrate_v1_to_v2.py (188)    Migration: v1 files -> Postgres
docs/
  ARCHITECTURE.md     (313)    v2 design document
  SCHEMA_DRAFT.md     (487)    Postgres schema (8 tables, 3 SQL functions)
pyproject.toml         (21)    Package config, Python >=3.10, dep: pyyaml>=6.0
```

**Total: 5,896 LOC across 16 Python modules.**

### How v2 Works (the active system)

The daemon runs a continuous loop. Each cycle:

```
1. Pick project    -> db.next_project_with_work() returns project with pending tasks
2. Claim task      -> claim_next_task(project_id, worker_id) via SKIP LOCKED
3. Check phase     -> phases.next_phase() pure function decides ONBOARD/PLAN/EXECUTE/REVIEW/COMPLETE
4. Execute phase   -> dispatches to the matching method
5. Record outcome  -> db.record_outcome(), update task status, notify
6. Sleep 2s, repeat
```

### Phase System (phases.py)

Pure function, no side effects. 5 phases:

```
ONBOARD  ->  PLAN      when: learnings exist OR phase_cycles >= 2
PLAN     ->  EXECUTE   when: project has pending tasks
PLAN     ->  COMPLETE  when: phase_cycles >= 3 and no tasks
EXECUTE  ->  REVIEW    when: progress >= 80% OR consecutive_failures >= 3 OR phase_cycles >= 20
REVIEW   ->  EXECUTE   when: reflection says continue/adjust/reorder
REVIEW   ->  PLAN      when: reflection says replan
REVIEW   ->  COMPLETE  when: progress >= 95% AND consecutive_failures == 0
COMPLETE ->  COMPLETE  (terminal)
```

Safety valve: REVIEW with no clear recommendation for 5+ cycles defaults to EXECUTE.

### What Each Phase Does (daemon_v2.py)

**ONBOARD** (`onboard_project`, line 232):
- Detects language from file markers (Cargo.toml -> rust, pyproject.toml -> python, etc.)
- Detects test command per language
- Creates `.ai_daemon/learnings.md` if missing
- Updates project record with language/test_command

**PLAN** (`plan_project`, line 273):
- Diverge: runs possibility exploration via Explorer (if available)
- Converge: brain.plan_project() generates task list via RFL or hermes
- Inserts tasks into DB
- Notifies planning complete

**EXECUTE** (`execute_task`, line 356):
- Brain thinks: generates executor prompt from full project context
- Hands execute: runs `hermes chat -q PROMPT -Q -t ""` in project directory
- Runs tests if test_command configured
- Auto-commits on success, reverts on test failure (if clean git state)
- Records outcome, updates memory, notifies
- After success: maybe reflect (every 20 successes), maybe re-explore (every 10)

**REVIEW** (`review_project`, line 572):
- Runs Reflector to analyze outcomes and project state
- Stores reflection in DB with recommendation
- Feeds recommendation back to phase dispatch
- Can pause daemon and notify human if reflection says to

### The Brain (brain.py)

Two modes:
- **RFL mode**: Uses `recursive_feedback_loop` package (must be at `~/zion/projects/recursive_feedback_loop/`). Runs multi-iteration thinking with `daemon-decide` (2 iters) or `daemon-plan` (3 iters) templates.
- **Fallback mode**: Single `hermes chat` call or `model_choice.generate()`.

Decision output (JSON):
```json
{
  "action": "execute_task",
  "task_title": "...",
  "task_description": "...",
  "task_prompt": "FULL prompt for executor",
  "reasoning": "...",
  "confidence": 0.9,
  "model_suggestion": "",
  "skills": []
}
```

### Database (db.py)

Postgres via psycopg2. Singleton `db` object. Connection string from `DATABASE_URL` env var or defaults to `dbname=ai_daemon`.

**8 tables**: projects, tasks, outcomes, project_memory, brain_decisions, reflections, explorations, patterns, daemon_state.

**3 SQL functions**: `next_project_with_work()`, `claim_next_task()`, `record_outcome()`.

Key design: `claim_next_task()` uses `SELECT ... FOR UPDATE SKIP LOCKED` for concurrent-safe task claiming. Attempt count tracked in tasks table.

### Explorer (explorer.py)

Integrates `ai_possibilities` package for divergent exploration before convergent planning.
Three integration points:
1. Pre-planning: explore new project's option space
2. Stuck recovery: contrarian/wildcard ideas when stuck
3. Re-exploration: periodic trajectory check after milestones

Budget: 100 LLM calls/day. Cooldown: 1 hour per project.

### Reflector (reflector.py)

Self-reflection after execution cycles. Calls hermes with project state + outcome history,
parses structured reflection output. Reflection interval: every 20 cycles.
Stores reflections in DB with confidence score and recommendation.

### Watchdog (watchdog.py)

Separate lightweight process that:
1. Starts the daemon as a subprocess
2. Monitors heartbeat freshness (5 minute stale threshold)
3. Kills and restarts daemon if hung or crashed
4. Checks every 30 seconds

### Notifier (notifier.py)

WhatsApp notifications via REST bridge at `localhost:3000`. Rate-limited:
- Crashes, failures, milestones: always send
- Routine cycle updates: max every 5 minutes

### Context Assembly (context.py)

Builds project state snapshot for brain: file structure, git log, task status,
uncommitted changes, outcome history. Compacted to ~150 lines to fit in LLM context.

## Prerequisites

**Required:**
- Python >=3.10
- pyyaml (`pip install pyyaml`)

**For v2 (Postgres-backed):**
- PostgreSQL with `ai_daemon` database
- psycopg2 (`pip install psycopg2-binary`)
- Run `python3 -m ai_daemon migrate` to create tables

**For full functionality:**
- `hermes` CLI on PATH (LLM interaction + task execution)
- `model_choice` at `~/zion/projects/model_choice/` (model selection)
- `recursive_feedback_loop` at `~/zion/projects/recursive_feedback_loop/` (deep thinking)
- `ai_possibilities` at `~/zion/projects/ai_possibilities/` (divergent exploration)

## Key Paths

| Path | What |
|------|------|
| `~/zion/projects/ai_daemon/` | This project |
| `~/zion/projects/ai_daemon/data/` | Runtime data (logs, heartbeat, inbox) |
| `<project>/.ai_daemon/learnings.md` | Per-project learning notes |
| `data/heartbeat.json` | Daemon liveness signal (written every cycle) |
| `data/status.json` | Stats snapshot |
| `data/daemon.log` | Main log (5MB rotation) |
| `data/inbox/*.json` | New project drop files |

## Important Implementation Details

1. **Hermes calls MUST use `-Q -t ""` flags.** Without these, hermes tries interactive MCP tools and hangs. All 3 call sites in daemon_v2 use them.

2. **Task retry logic**: `claim_next_task()` auto-increments `attempt_count`. Tasks reset to `pending` on failure (up to MAX_ATTEMPTS=3). After exhaustion, marked `failed`.

3. **Success detection** (line 491): `result_text` must be non-empty, >20 chars, and NOT contain "Tests failed".

4. **Git auto-rollback**: If tests fail and git was clean before execution, does `git checkout -- .` + `git clean -fd`. Does NOT rollback if there were pre-existing uncommitted changes.

5. **Phase cycles are per-project**: Stored in `project_memory.phase_cycles`, reset to 0 on phase transition, incremented each cycle in the same phase.

6. **Reflection interval**: Uses `total_successes` (cumulative, never resets) not `_total_cycles` (in-memory, lost on restart). Reflects every 20 successes.

## How to Add a New Feature

### Adding a new phase
1. Add to `Phase` enum in `phases.py`
2. Add transition rules to `next_phase()` function
3. Add test cases in the inline test block
4. Add handler method in `daemon_v2.py` (follow existing pattern)
5. Add dispatch case in `run_cycle()` (line ~214)

### Adding a new CLI command
1. Add parser in `main()` function in `cli.py` (line ~447)
2. Add `cmd_<name>` handler function
3. Wire parser to handler

### Adding a new DB table
1. Add CREATE TABLE to `migrate()` in `db.py`
2. Add accessor methods following the existing pattern
3. Update `SCHEMA_DRAFT.md`

### Adding a new integration point
1. Import the package lazily (check availability at init)
2. Provide fallback path if package unavailable
3. Follow brain.py pattern: try RFL, fall back to hermes, fall back to skip

## Known Issues

1. **Postgres not yet installed.** v2 code is complete but needs Postgres setup + migration before first live run.

2. **daemon.py (v1) is 880 lines of monolithic code.** It works but is hard to extend. v2 replaces it.

3. **reflector.py** uses `sys` and `subprocess` imports that were missing before commit 3778bc7. If you see `ImportError` in reflector, check those imports exist.

4. **Explorer depends on `ai_possibilities`** being installed. If not available, exploration silently skips and daemon proceeds with brain-only planning.

5. **No concurrency.** Single daemon instance, single worker. The SKIP LOCKED queue is designed for future multi-worker but currently runs one task at a time.
