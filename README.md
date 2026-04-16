# AI Daemon

An always-running autonomous coding agent. It picks up projects, figures out what needs doing, writes the code, tests it, and either keeps the changes or reverts them. No human in the loop unless it gets stuck.

## What It Is

The daemon has two parts that work together every cycle:

**Brain** -- thinks. Uses recursive feedback loops (RFL) to analyze the project state, pick the next task, and generate a precise prompt for execution. Multi-iteration thinking: first pass reads the codebase, second pass verifies assumptions against real files, third pass produces the plan.

**Hands** -- acts. Takes the brain's prompt, runs it through hermes chat against the project codebase, runs tests before and after, and either keeps the changes (tests pass) or reverts them (tests fail). Every execution is git-snapshotted so nothing is lost.

The daemon loop runs continuously. Each cycle: pick a project, decide what to do, do it, record the outcome, repeat.

## The Lifecycle

Every project goes through five phases:

```
ONBOARD → PLAN → EXECUTE → REVIEW → HANDOFF
```

**ONBOARD** -- First time seeing a project. Reads the file tree, detects language and test framework, runs a bloat scan, writes `.ai_daemon/learnings.md` with architecture notes. Skips ahead if the project already has learnings or daemon memory.

**PLAN** -- Explores the possibility space (branching ideas via the `possibilities` library), then uses the brain's RFL daemon-plan template (3 iterations) to generate an ordered task list. Tasks get stored in the autodev registry.

**EXECUTE** -- The main loop. Each cycle: brain picks the most impactful pending task via daemon-decide RFL (2 iterations), generates an executor prompt, hands execute it, tests pass/fail, outcome recorded. Runs until tasks are done or something triggers a review.

**REVIEW** -- The daemon steps back and asks whether its approach is working. The reflector analyzes success rate, failure patterns, and trajectory. Can recommend: keep going, reorder tasks, decompose stuck tasks, re-plan from scratch, or ask for human help.

**HANDOFF** -- Project is done (or stuck). Marks complete in the registry, packages context for future work, notifies via WhatsApp, moves to the next project.

Phase transitions are automatic. The daemon checks conditions after each cycle: task count, progress percentage, consecutive failures, cycle count, and reflection output. See `ECOSYSTEM.md` for the full transition rules.

## How to Use It

### Start the daemon

```bash
ai_daemon start                              # background, default brain model
ai_daemon start --fg                         # foreground (see output)
ai_daemon start --brain-model "zai/glm-5.1"  # specific model
ai_daemon start --rfl-iterations 5           # deeper thinking per cycle
```

### Give it work

```bash
# Add a project from the CLI
ai_daemon inbox add-project my_project \
  --path ~/zion/projects/my_project \
  --language rust \
  --priority 3

# Or drop a JSON file into data/inbox/
cat > ~/zion/projects/ai_daemon/data/inbox/my_project.json << 'EOF'
{
  "type": "project",
  "name": "my_project",
  "path": "/home/jericho/zion/projects/my_project",
  "language": "rust",
  "priority": 3,
  "approve": true
}
EOF
```

New projects start in ONBOARD phase. If you've already written `.ai_daemon/learnings.md` in the project directory, the daemon skips onboarding and goes straight to PLAN.

### Monitor it

```bash
ai_daemon status          # uptime, cycles, success rate, current project/task
ai_daemon status --json   # machine-readable
ai_daemon log 50          # last 50 log lines
ai_daemon inbox           # show pending inbox items
```

The heartbeat file (`data/heartbeat.json`) updates every cycle with the current phase and state. The watchdog checks it every 30 seconds.

### Control it

```bash
ai_daemon pause           # stop after current task
ai_daemon resume          # unpause
ai_daemon stop            # graceful shutdown
ai_daemon restart         # stop + start
```

You can also drop a file named `pause` or `resume` into `data/inbox/`.

### Override phase

```bash
# Force a project to re-plan
cat > data/inbox/override.json << 'EOF'
{
  "type": "set_phase",
  "project": "geometry_os",
  "phase": "plan"
}
EOF
```

### Install as a service

```bash
ai_daemon install --enable --start   # systemd user service (survives reboots)
ai_daemon uninstall                  # remove service
systemctl --user status ai_daemon    # check systemd
```

## What Happens Each Cycle

1. **Check inbox** -- any new projects or commands dropped in?
2. **Pick project** -- `next_due()` from autodev registry (highest priority, has pending tasks)
3. **Phase dispatch** -- ONBOARD/PLAN/EXECUTE/REVIEW depending on project state
4. **If EXECUTE:**
   - Brain picks next task (RFL daemon-decide, 2 iterations)
   - Brain generates self-contained executor prompt
   - Hands: git snapshot → hermes chat → test before → test after → keep/revert
   - Record outcome to memory + autodev DB
5. **Post-cycle check** -- should the phase change? (progress, failures, cycle count)
6. **Sleep** -- 10s between cycles (60s when idle)

## Memory

The daemon remembers things across restarts. Three layers:

**Per-project history** (`data/memory/projects/<name>.json`) -- total cycles, successes, failures, consecutive failures, last N outcomes, strategies tried. The brain reads this at the start of every cycle so it doesn't repeat mistakes.

**Learnings** (`data/memory/learnings.md`) -- auto-generated human-readable notes. When a project fails 3+ times, the daemon classifies the error and writes advice. Compacts at 200 lines.

**Patterns** (`data/memory/patterns.json`) -- cross-project wisdom. Automatically detects error patterns:
- "cannot borrow" → "Split into helper functions"
- "mismatched types" → "Struct changed, update call sites"
- "test not found" → "Verify test names exist"

Each project also gets a `.ai_daemon/learnings.md` in its own directory -- human-visible, git-trackable, editable by you to correct the daemon.

## Stuck Detection

If the daemon keeps failing, it escalates:

| Level | Name | What happens |
|-------|------|-------------|
| 0 | Normal | EXECUTE runs as usual |
| 1 | Cautious | Brain context gets "prefer small tasks" hint |
| 2 | Decompose | Forces tiny tasks, runs exploration for recovery ideas |
| 3 | Ask Human | Auto-pauses, sends WhatsApp notification |

The escalation is based on consecutive failures. Level 3 triggers at 8+ cycles without progress.

## Self-Direction (Proactive Scanning)

When there's nothing in the backlog, the daemon doesn't just spin idle:

1. After 10 idle cycles: slows from 10s to 60s interval
2. After ~5 minutes: scans `~/zion/projects/` for git repos
3. Ranks by freshness, asks the brain to pick one
4. Brain suggests 3-5 concrete tasks
5. Auto-seeds as an inbox entry
6. Only scans once per 10 minutes (LLM budget protection)

Leave it running and it will find its own work.

## Resilience

Three layers keep it alive:

```
Watchdog (monitors heartbeat every 30s, restarts daemon on crash/hang)
  └── Systemd (keeps watchdog alive, RestartSec=30)
       └── Boot (systemd user service starts at login)
```

Recovery time: ~45 seconds from crash to running again. The watchdog detects zombies via `/proc/{pid}/stat` (kill succeeds but process is dead).

## Notifications

The daemon sends WhatsApp updates via the Hermes bridge REST API:

- **Startup/shutdown** -- always sent
- **Task success/failure** -- always sent
- **Planning complete** -- when tasks are generated
- **Phase transitions** -- when project enters a new phase
- **Stuck/needs human** -- critical, always sent immediately
- **Routine updates** -- rate-limited to 5 minutes

To disable: set `enabled=False` in the Notifier constructor in daemon.py.

## The Ecosystem

The daemon doesn't work alone. It's part of a system of tools in `~/zion/projects/`:

```
Tool                  Role                            Phase Used
──────────────────────────────────────────────────────────────────
RFL                   Deep multi-iteration thinking   PLAN, EXECUTE
possibilities         Branching idea exploration       PLAN
autodev               Git snapshot + test gate         EXECUTE
model_choice          Cheapest sufficient LLM          ALL
ctrm_evaluator        Confidence quality gate          EXECUTE
ctrm truth_manager    Structured knowledge store       ALL
ctrm loop_breaker     Anti-repetition per task         EXECUTE
roadmap_builder       Dependency-ordered planning      PLAN
overengineered        Bloat detection                  ONBOARD, REVIEW
prompt_compiler       Structured brain prompts         ALL
carry_forward         Session continuity               HANDOFF
session_relay         Multi-session chains             HANDOFF
```

Not all tools are wired up yet. Current integration status:

| Tool | Integrated? |
|------|------------|
| RFL | YES |
| possibilities | YES |
| autodev | YES |
| model_choice | YES |
| ctrm (evaluator, truth_manager, loop_breaker) | NO |
| roadmap_builder | NO |
| overengineered | NO |
| prompt_compiler | NO |
| carry_forward | NO |
| session_relay | NO |

Full details on each integration point, data models, and implementation plans are in `ECOSYSTEM.md`.

## Files

```
ai_daemon/
  ai_daemon/
    daemon.py        Main loop, phase dispatch, inbox, proactive scan (~880 lines)
    brain.py         RFL-powered thinking, BrainDecision dataclass (~420 lines)
    memory.py        Persistent learnings, stuck detection, patterns (~575 lines)
    explorer.py      Possibility tree integration (~475 lines)
    reflector.py     Periodic metacognition (~320 lines)
    context.py       Assembles project state for brain (~200 lines)
    notifier.py      WhatsApp notifications (~230 lines)
    shared.py        Logger, paths, heartbeat, PID, pause utilities
    cli.py           CLI entry point
    __main__.py      python -m ai_daemon entry
  data/
    ai_daemon.pid         PID of running daemon
    heartbeat.json        Current phase + state (updated every cycle)
    status.json           Stats: uptime, cycles, success rate
    daemon.log            Rotating log (5MB max)
    pause                 Touch to pause, remove to resume
    inbox/                Drop JSON files to inject projects
    inbox/processed/      Archived after processing
    memory/
      projects/<name>.json  Per-project history
      learnings.md          Auto-generated notes
      patterns.json         Cross-project error patterns
      stuck_state.json      Escalation level
      reflections.md        Self-assessments
```

## Brain Decision Format

The brain outputs JSON that the daemon parses:

```json
{
  "action": "execute_task",
  "analysis": "Found that the parser module has no error handling for empty input",
  "approach": "Add validation to parse() that returns early on empty string, then tests",
  "task_title": "Add empty input handling to parser",
  "task_description": "The parse() function crashes on empty strings...",
  "task_prompt": "FULL self-contained prompt for the executor with exact file paths and test commands",
  "reasoning": "This is the most impactful task because it blocks all downstream processing",
  "confidence": 0.9,
  "model_suggestion": "",
  "skills": []
}
```

Actions: `execute_task` | `generate_roadmap` | `skip` | `needs_human`

The `analysis` and `approach` fields capture the brain's thinking before it generates the executor prompt. These get recorded to memory for future cycles.

## Dependencies

```
autodev               ~/zion/projects/autodev              executor, registry, quality gate
recursive_feedback_loop  ~/zion/projects/recursive_feedback_loop  RFL deep thinking
ai_possibilities      ~/zion/projects/ai_possibilities     divergent exploration (optional)
model_choice          ~/zion/projects/model_choice          tiered LLM selection
pyyaml
```

## Restart After Code Changes

```bash
ai_daemon stop
cd ~/zion/projects/ai_daemon && pip install -e . --break-system-packages
ai_daemon start
```
