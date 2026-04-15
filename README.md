# AI Daemon

Always-running autonomous AI builder. Two-phase architecture: **brain** thinks, **hands** execute.

```
+-------------------+
|  BRAIN (RFL)      |  Analyze state, decide what's next, generate prompts
+-------------------+
         |
+-------------------+
|  HANDS (autodev)  |  Execute via hermes chat, check tests, keep/revert
+-------------------+
         |
+-------------------+
|  DAEMON           |  Immortal loop, crash recovery, inbox, heartbeat
+-------------------+
```

## Quick Start

```bash
cd ~/zion/projects/ai_daemon
pip install -e .

# Start (uses zai/glm-5.1 for brain by default)
ai_daemon start

# Start with specific brain model
ai_daemon start --brain-model "ollama/qwen3.5-27b" --rfl-iterations 5

# Foreground mode (debugging)
ai_daemon start --fg

# Check status
ai_daemon status

# Add a project
ai_daemon inbox add-project geometry_os --path ~/zion/projects/geometry_os/geometry_os --language rust

# Pause/resume/stop
ai_daemon pause
ai_daemon resume
ai_daemon stop
```

## How It Works

Each cycle:

1. **Pick project** -- next due from autodev registry
2. **BRAIN phase** -- RFL thinks about what to do
   - If no tasks: **daemon-plan** template (3 RFL iterations of progressive deepening)
   - If tasks exist: **daemon-decide** template (2 RFL iterations, picks next task + generates precise executor prompt)
   - If stuck: brain recovery via daemon-decide
3. **HANDS phase** -- autodev's executor runs the task
   - `hermes chat` with the brain's exact prompt
   - Run tests before and after
   - If tests pass: keep changes
   - If tests fail: revert, mark as failure, retry next cycle
4. **Repeat** -- cycle delay, then go again

## Brain vs Hands

| | Brain | Hands |
|---|---|---|
| **What** | Decides what to do | Does the work |
| **Model** | Configurable (default: same as hermes) | Routed by autodev (ollama→zai→gemini→claude) |
| **Output** | JSON decision with task prompt | Code changes, test results |
| **Failure** | Skip cycle, try again | Revert, retry with escalation |
| **RFL** | Used for deep planning | Not used |

## CLI

```
ai_daemon start [--fg] [--brain-model MODEL] [--rfl-iterations N]
ai_daemon stop
ai_daemon restart
ai_daemon status [--json]
ai_daemon pause / resume
ai_daemon log [N]
ai_daemon inbox [add-project NAME ...]
ai_daemon monitor
```

## Files

```
data/
  ai_daemon.pid        -- PID of running daemon
  heartbeat.json       -- current phase (updated every cycle)
  status.json          -- stats + brain calls
  daemon.log           -- rotating log (5MB)
  pause                -- touch to pause, remove to resume
  inbox/               -- drop JSON files to inject projects
  inbox/processed/     -- archived after processing
```

## Dependencies

- `autodev` (~/zion/projects/autodev) -- executor, router, quality gate
- `recursive_feedback_loop` (~/zion/projects/recursive_feedback_loop) -- deep thinking
- `pyyaml`
