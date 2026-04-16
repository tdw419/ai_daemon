# Recursive Feedback Loop — Conversation Export

Generated: 2026-04-16T10:51:40.318285

## USER (Iteration 0)

# Design: AI Daemon v2 -- Postgres-backed Phase Architecture

## Context

The AI daemon at ~/zion/projects/ai_daemon/ is an always-running autonomous coding agent with a two-phase "brain+hands" architecture. It currently uses file-based storage (YAML project registry, JSON memory files, file-based inbox) and is hitting the limits of this approach:

- daemon.py is 880 lines doing everything: lifecycle loop, stuck detection, proactive scanning, inbox processing, brain/hands coordination
- No phase dispatch -- ECOSYSTEM.md describes 5 phases (ONBOARD, PLAN, EXECUTE, REVIEW, HANDOFF) but the code has one monolithic cycle
- 7 of 12 ecosystem tools are "NOT YET" integrated because there's no clean integration points
- Scattered JSON/YAML files (~8 different files) acting as ad-hoc databases with no transactional consistency
- Task queue uses YAML with no concurrent access safety

We are rebuilding it with:
1. **Postgres** for all structured storage (projects, tasks, outcomes, memory, brain decisions)
2. **Phase dispatch** (phases.py) implementing the 5-phase lifecycle from ECOSYSTEM.md
3. **db.py** as the single module that owns all SQL -- no other module writes raw queries

## What to Design

### 1. The Phase Dispatch System (phases.py)

Read ECOSYSTEM.md in this project root for the full phase spec. Design phases.py that:
- Implements a Phase base class with `enter()`, `execute()`, `exit()` methods
- Each phase (OnboardPhase, PlanPhase, ExecutePhase, ReviewPhase, HandoffPhase) as a subclass
- Phase transitions driven by conditions, not sequence -- a project in EXECUTE can go back to PLAN if tasks are exhausted
- Phase state persisted in Postgres (projects.phase column)
- The daemon loop becomes: pick project → dispatch to current phase → phase decides transition → repeat

### 2. The DB Layer (db.py)

A schema draft exists at docs/SCHEMA_DRAFT.md. Review it against the actual daemon code and:
- Validate or improve the schema design
- Design the Python interface: what methods db.py exposes
- Handle connection lifecycle: single connection with reconnection for single-worker daemon
- Transaction strategy: how to handle brain cycles that take 10+ minutes
- Startup recovery: reset orphaned "in_progress" tasks back to "pending"

### 3. Module Reuse Map

Which existing modules need changes and what changes:

| Module | Lines | Verdict | Changes needed |
|--------|-------|---------|---------------|
| brain.py | 419 | Keep as-is | No storage dependencies |
| watchdog.py | 346 | Keep as-is | Process supervision only |
| shared.py | 114 | Keep as-is | Logger, paths |
| notifier.py | 227 | Keep as-is | WhatsApp bridge |
| context.py | 203 | Keep | Minor: read some context from DB |
| reflector.py | 322 | Modify | Store reflections in DB instead of files |
| explorer.py | 473 | Modify | Store exploration results in DB |
| memory.py | 574 | Rewrite | All storage moves to DB |
| daemon.py | 880 | Split | Thin orchestrator + phases.py |
| cli.py | 487 | Extend | Phase-aware commands |

## Key Source Files

Read these to understand the current architecture:

- ai_daemon/daemon.py (880 lines): the monolithic daemon loop -- THIS IS WHAT WE'RE REPLACING
- ai_daemon/memory.py (574 lines): file-based memory -- REWRITING to use Postgres
- ai_daemon/brain.py (419 lines): brain decision logic -- KEEPING
- ai_daemon/shared.py (114 lines): paths, logger, heartbeat -- KEEPING
- ai_daemon/context.py (203 lines): assembles project context -- KEEPING with minor changes
- ECOSYSTEM.md (629 lines): the full phase/tool integration spec
- README.md (300 lines): user-facing documentation
- docs/SCHEMA_DRAFT.md: draft Postgres schema

## Constraints

- Must work within existing two-phase brain+hands architecture
- db.py is the ONLY module that talks to Postgres
- Brain.py, watchdog.py, shared.py, notifier.py stay unchanged
- No circular imports (existing rule: shared <- brain/memory <- daemon)
- Must handle daemon crashes mid-cycle (transaction rollback, orphaned tasks)
- Single-worker for now but SKIP LOCKED queue for future multi-worker
- Keep file-based what should be files: learnings.md, heartbeat, logs, inbox
- Uses psycopg (v3, not psycopg2) for modern Python Postgres access
- Connection string via environment variable or cli flag

## Design Questions

1. How should phases.py handle the transition from current monolithic daemon.py? Can we do it incrementally or does it need to be a clean break?
2. What's the right transaction granularity? Per-cycle? Per-task? Per-brain-decision?
3. Should db.py use connection pooling or single connection for a single-worker daemon?
4. How does the phase dispatch interact with stuck detection? Should stuck escalation force a phase transition?
5. What's the migration path from existing YAML/JSON data to Postgres?
6. Should the daemon create tables on first run (auto-migrate) or require a separate setup step?

Deliver: Concrete architecture with class diagrams, method signatures for phases.py and db.py, and specific code changes needed per module.

---
