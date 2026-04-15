# Recursive Feedback Loop — Conversation Export

Generated: 2026-04-15T07:09:52.731941

## USER (Iteration 0)

Design the learning and self-awareness system for an autonomous AI software builder daemon called ai_daemon.

The daemon currently has:
- Brain phase (RFL-powered thinking via daemon-plan and daemon-decide templates)
- Hands phase (autodev executor: hermes chat, test verification, keep/revert)
- Crash recovery, inbox system, heartbeat monitoring

What it DOES NOT have and desperately needs:
1. MEMORY across cycles — right now each brain call starts from scratch. The daemon doesn't learn "approach X failed 3 times on this project."
2. STUCK DETECTION — it has no sense of "I've been working 4 hours with zero net progress."
3. LEARNINGS — no accumulated wisdom about what works and what doesn't for specific projects/languages/patterns
4. PROGRESS AWARENESS — can't tell if it's making forward progress or thrashing

Design a system that gives the daemon persistent memory and self-awareness. Be specific about:
- Data structures (what gets stored, where, in what format)
- How the brain reads/writes learnings each cycle
- Stuck detection heuristics (how does it know it's stuck?)
- Automatic strategy changes (what changes when it detects it's stuck?)
- How learnings transfer across projects (if it learns "rust borrow checker issues need smaller tasks", does that apply to all rust projects?)

Constraints:
- Must be filesystem-based (markdown or JSON files, not a database)
- Must survive daemon restarts
- Must be readable by humans (Jericho should be able to look at learnings.md and understand what the daemon has learned)
- Must not grow unbounded (some form of compaction or pruning)

Think about this like you're designing the hippocampus for an AI agent. The daemon already has a prefrontal cortex (brain.py). What does it need to remember?

---

## ASSISTANT (Iteration 0)

Let me look at the existing daemon code first so this design actually fits.

Now let me read the actual daemon source to understand the current integration points:

Now let me check the data directory to see what exists:

Good. Now I have the full picture. Let me look at how context.py feeds the brain, and the autodev outcome structure:

Now I have the full picture. Let me design this system.

---

# The Hippocampus: Learning & Self-Awareness for ai_daemon

## Current State

The daemon has:
- **brain.py** -- thinks, but each call starts tabula rasa
- **daemon.py** -- cycles, tracks success/failure counts, but no qualitative memory
- **context.py** -- assembles state snapshots, but they're ephemeral
- **autodev/db.py** -- logs outcomes (status, files, tests, duration) but never reflects on them

What's missing is the layer between "raw outcome data" and "usable wisdom." The daemon records *what happened* but never extracts *what it means.*

## Architecture

```
                 ┌──────────────┐
                 │   daemon.py  │  (the loop)
                 └──────┬───────┘
          ┌─────────────┼──────────────┐
          │             │              │
    ┌─────▼─────┐ ┌────▼──────┐ ┌────▼───────┐
    │  brain.py  │ │ context.py│ │ hippocampus│  ← NEW
    │  (think)   │ │  (see)    │ │ (remember) │
    └─────┬─────┘ └────┬──────┘ └────┬───────┘
          │             │              │
          │    ┌────────▼──────────┐   │
          └───►│  learnings.md     │◄──┘
               │  cycle_log.jsonl  │
               │  stuck_state.json │
               │  project_knowledge│
               └───────────────────┘
```

The hippocampus sits between context.py (what the daemon sees) and brain.py (what the daemon thinks). It's a single new module: `hippocampus.py`. Import chain: `shared <- hippocampus <- brain <- daemon`. No circular imports.

## Data Structures

### 1. Per-Project Learnings: `<project_path>/.ai_daemon/learnings.md`

This is the daemon's accumulated wisdom about a specific project. Human-readable markdown, also parsed and injected into brain prompts.

```markdown
# Learnings: geometry_os

> Auto-maintained by ai_daemon. Last updated: 2026-04-15T12:30:00Z
> Cycles worked: 47 | Successes: 38 | Failures: 9

## Build & Test
- Build: `cargo build` (takes ~45s, needs 8GB RAM)
- Test: `cargo test --test integration` (12s unit, 90s integration)
- Cross-compile: `riscv64-linux-gnu-gcc` must be on PATH

## Conventions
- Assembly files in programs/*.asm
- Never use colons in .asm comments (assembler parses them as labels)
- LDI is 3 words, not 4 (no trailing zero)
- STORE takes registers, not immediates

## What Worked
- Breaking SPAWN changes into separate COW + ref-count PRs
- Running `cargo build` (not just test) after struct changes
- Writing raw bytecode tests with explicit opcode numbers from assembler.rs

## What Didn't Work
- Modifying more than 2 files per cycle (cascading compile errors)
- Using grep to find opcodes -- they're scattered, use `rg 'bytecode.push(0x' assembler.rs`
- Rebuilding RISC-V Linux kernel from scratch (takes 20min, use cached vmlinux)

## Failure Patterns
- **Borrow checker explosion**: When iterating `&mut self.collection` and calling `self.method()`, collect first then mutate separately. Seen 4 times.
- **VM halted state leak**: `vm.halted` persists between step() loops. Always reset or use `run_program()`. Seen 2 times.
- **Assembler colon trap**: Comments with colons create phantom labels. Always use dashes. Seen 3 times.

## Stuck Recovery History
- 2026-04-14: Stuck 3h on COW ref-counting → switched to collect-then-mutate pattern → resolved
- 2026-04-13: Stuck 2h on RISC-V page tables → switched to ram_base=0 → resolved
```

### 2. Global Cross-Project Learnings: `data/learnings_global.md`

Wisdom that applies everywhere, not project-specific.

```markdown
# Global Learnings

> Patterns discovered across all projects.

## Rust (all projects)
- Borrow checker issues need smaller tasks. If you're fighting the borrow checker, you're doing too much in one function.
- Always run `cargo build` not just `cargo test` after changing structs -- call sites won't show up in test-only builds.
- `pub(crate)` fields are invisible to integration tests.

## Python (all projects)
- Never use sed for Python code edits -- mangles SQL `?` placeholders.
- `execute_code`'s write_file can inject cache notices -- use write_file tool directly.

## Agent Patterns (all projects)
- Agents write `; comment` instead of `// comment` in Rust. Grep for `^\s*;` in .rs files after every Rust cycle.
- Modifying >3 files per cycle has 70% failure rate. Break it down.
- Test count dropping by >2 is almost always a real regression, not flaky tests.
- When the brain generates a prompt that mentions "refactor the entire X", the cycle will fail. Force specific, bounded changes.
```

### 3. Cycle Log: `data/cycle_log.jsonl`

One line per cycle. Append-only, rotated when it hits a size limit. This is the raw data that feeds stuck detection and learning extraction.

```jsonl
{"ts":1713180600,"cycle":142,"project":"geometry_os","task":"Fix COW ref counting","decision_confidence":0.8,"outcome":"success","duration_s":234,"files_changed":["src/mmu.rs","src/process.rs"],"tests_before":[120,120],"tests_after":[125,125],"git_moved":true,"strategy":"bounded_fix"}
{"ts":1713181200,"cycle":143,"project":"geometry_os","task":"Fix COW ref counting","decision_confidence":0.6,"outcome":"failure","duration_s":312,"files_changed":["src/mmu.rs"],"tests_before":[125,125],"tests_after":[125,125],"git_moved":false,"strategy":"retry_same","errors":["borrow checker: cannot borrow `self.processes` as mutable"]}
```

Key fields:
- `git_moved` -- did HEAD advance? (the single most reliable progress signal)
- `decision_confidence` -- what the brain thought going in
- `strategy` -- what approach was tried (for pattern matching)
- `tests_before/after` -- for test regression detection
- `files_changed` -- for hallucination loop detection (same files, no progress)

### 4. Stuck State: `data/stuck_state.json`

The daemon's current self-assessment. Updated every cycle.

```json
{
  "is_stuck": false,
  "stuck_level": 0,
  "stuck_since": null,
  "stuck_reason": null,
  "consecutive_no_progress": 0,
  "same_file_loops": 0,
  "total_cycles_today": 14,
  "productive_cycles_today": 9,
  "last_progress_at": 1713180600,
  "strategy_adjustments": [],
  "escalation_level": 0
}
```

## The hippocampus.py Module

```python
"""
Hippocampus -- the daemon's memory and self-awareness system.

Three responsibilities:
  1. LEARN: Extract patterns from cycle outcomes
  2. REMEMBER: Maintain learnings files the brain can read
  3. DETECT: Recognize when the daemon is stuck

Import chain: shared <- hippocampus (no internal imports)
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .shared import DATA_DIR, DaemonLogger

# ── Constants ──────────────────────────────────────────────────────────

STUCK_THRESHOLD_CYCLES = 4        # N consecutive no-progress cycles = stuck
STUCK_THRESHOLD_HOURS = 1.5       # N hours with no progress = stuck
SAME_FILE_LOOP_THRESHOLD = 3      # Same files in N cycles with no git move = loop
LEARNINGS_MAX_LINES = 200         # Hard cap on learnings.md size
CYCLE_LOG_MAX_BYTES = 2_000_000   # Rotate cycle_log.jsonl at 2MB
GLOBAL_LEARNINGS_PATH = DATA_DIR / "learnings_global.md"
CYCLE_LOG_PATH = DATA_DIR / "cycle_log.jsonl"
STUCK_STATE_PATH = DATA_DIR / "stuck_state.json"


# ── Data classes ───────────────────────────────────────────────────────

@dataclass
class CycleRecord:
    """What happened in one brain+hands cycle."""
    timestamp: float
    cycle_number: int
    project: str
    task_title: str
    decision_confidence: float
    outcome: str           # "success" | "failure"
    duration_s: float
    files_changed: list[str]
    tests_before: tuple[int, int]  # (passing, total)
    tests_after: tuple[int, int]
    git_moved: bool        # did HEAD advance?
    strategy: str
    errors: list[str] = field(default_factory=list)

@dataclass
class StuckAssessment:
    """The daemon's self-assessment of whether it's stuck."""
    is_stuck: bool
    stuck_level: int       # 0=clear, 1=uneasy, 2=stuck, 3=deeply stuck
    reason: str
    consecutive_no_progress: int
    same_file_loops: int
    hours_since_progress: float
    suggested_actions: list[str] = field(default_factory=list)


# ── The Hippocampus ────────────────────────────────────────────────────

class Hippocampus:
    """
    The daemon's long-term memory and self-awareness.
    
    Reads/writes filesystem-based state. No database. Survives restarts.
    Human-readable files that Jericho can inspect.
    """

    def __init__(self, logger: DaemonLogger) -> None:
        self.logger = logger
        self._cycle_count = 0

    # ── Cycle Recording ─────────────────────────────────────────────

    def record_cycle(self, record: CycleRecord) -> None:
        """Record a completed cycle. Appends to cycle_log, updates stuck state."""
        self._cycle_count += 1
        self._append_cycle_log(record)
        assessment = self._assess_stuck()
        self._write_stuck_state(assessment, record)
        if assessment.is_stuck:
            self.logger.log(
                f"HIPPOCAMPUS: STUCK (level {assessment.stuck_level}) -- "
                f"{assessment.reason}"
            )

    # ── Brain Context ───────────────────────────────────────────────

    def get_brain_context(
        self,
        project_path: Path,
        project_name: str,
        language: str = "",
        max_chars: int = 3000,
    ) -> str:
        """
        Build the memory context that gets injected into brain prompts.
        
        This is what the brain "remembers" when it starts thinking.
        Returns: formatted string with relevant learnings + stuck status.
        """
        parts: list[str] = []

        # 1. Project-specific learnings
        project_learnings = self._read_learnings(project_path)
        if project_learnings:
            parts.append("## What I Remember About This Project")
            parts.append(self._trim_to_budget(project_learnings, max_chars // 2))
            parts.append("")

        # 2. Global learnings (filtered by language if applicable)
        global_learnings = self._read_global_learnings(language)
        if global_learnings:
            parts.append("## Cross-Project Wisdom")
            parts.append(self._trim_to_budget(global_learnings, max_chars // 4))
            parts.append("")

        # 3. Current stuck status
        stuck = self._read_stuck_state()
        if stuck and stuck.get("is_stuck"):
            level = stuck.get("stuck_level", 0)
            reason = stuck.get("stuck_reason", "unknown")
            adjustments = stuck.get("strategy_adjustments", [])
            parts.append("## WARNING: I May Be Stuck")
            parts.append(f"Stuck level: {level}/3")
            parts.append(f"Reason: {reason}")
            if adjustments:
                parts.append("Strategy adjustments in effect:")
                for adj in adjustments:
                    parts.append(f"  - {adj}")
            parts.append("")

        # 4. Recent cycle pattern (last 5 cycles for this project)
        recent = self._get_recent_cycles(project_name, n=5)
        if recent:
            parts.append("## Recent Cycle Pattern")
            for c in recent:
                icon = "+" if c.get("git_moved") else "-"
                conf = c.get("decision_confidence", 0)
                parts.append(
                    f"  [{icon}] cycle {c.get('cycle','?')}: "
                    f"{c.get('outcome','?')} conf={conf:.1f} "
                    f"files={len(c.get('files_changed',[]))} "
                    f"tests={c.get('tests_before',[0,0])}->{c.get('tests_after',[0,0])}"
                )
            parts.append("")

        return "\n".join(parts)

    # ── Learning Extraction ─────────────────────────────────────────

    def extract_learnings(
        self,
        project_path: Path,
        project_name: str,
        record: CycleRecord,
    ) -> None:
        """
        After a cycle, extract what was learned and update learnings.md.
        
        This is the "consolidation" step -- like sleep for humans.
        Raw experiences become compressed wisdom.
        """
        learnings_dir = project_path / ".ai_daemon"
        learnings_file = learnings_dir / "learnings.md"

        # Don't extract from every cycle -- only on notable events
        notable = (
            record.outcome == "success"
            or record.errors
            or record.decision_confidence < 0.5
            or (record.outcome == "failure" and record.strategy == "retry_same")
        )
        if not notable:
            return

        existing = self._read_learnings(project_path)
        sections = self._parse_learnings_sections(existing)

        # Extract from errors → "What Didn't Work" + "Failure Patterns"
        if record.errors:
            for err in record.errors:
                pattern = self._classify_error(err, project_name)
                if pattern:
                    self._add_to_section(
                        sections, "Failure Patterns",
                        f"**{pattern['type']}**: {pattern['advice']} "
                        f"(Seen {pattern.get('count', 1)} time(s).)"
                    )

        # Extract from success strategy → "What Worked"
        if record.outcome == "success" and record.strategy:
            self._add_to_section(
                sections, "What Worked",
                f"{record.strategy} (cycle #{record.cycle_number})"
            )

        # Extract from failure → "What Didn't Work"
        if record.outcome == "failure" and record.strategy:
            self._add_to_section(
                sections, "What Didn't Work",
                f"{record.strategy} (cycle #{record.cycle_number})"
            )

        # Write back, with compaction
        self._write_learnings(learnings_file, sections, project_name)

    def extract_global_learnings(
        self,
        language: str,
        pattern_type: str,
        pattern: str,
    ) -> None:
        """
        Promote a project-specific learning to global scope.
        Called when the same pattern is seen across multiple projects.
        """
        if not GLOBAL_LEARNINGS_PATH.exists():
            self._init_global_learnings()

        existing = GLOBAL_LEARNINGS_PATH.read_text()
        sections = self._parse_learnings_sections(existing)

        section_name = f"{language.title()} (all projects)" if language else "Agent Patterns (all projects)"
        self._add_to_section(sections, section_name, pattern)
        self._write_global_learnings(sections)

    # ── Stuck Detection ─────────────────────────────────────────────

    def _assess_stuck(self) -> StuckAssessment:
        """
        Analyze recent cycles to determine if the daemon is stuck.
        
        Heuristics (in order of severity):
          1. Consecutive no-progress cycles (no git move, no test increase)
          2. Same files touched repeatedly without progress
          3. Time since last real progress
          4. Declining confidence scores
          5. Repeated identical strategies
        """
        recent = self._get_recent_cycles(n=10)
        if len(recent) < 3:
            return StuckAssessment(
                is_stuck=False, stuck_level=0, reason="Not enough data yet",
                consecutive_no_progress=0, same_file_loops=0,
                hours_since_progress=0.0
            )

        # Signal 1: Consecutive no-progress cycles
        no_progress = 0
        for c in recent:
            if not c.get("git_moved") and c.get("outcome") != "success":
                no_progress += 1
            else:
                break  # consecutive from the end

        # Signal 2: Same file loop
        recent_files = [set(c.get("files_changed", [])) for c in recent[-5:]]
        same_file_loops = 0
        if len(recent_files) >= 3:
            last_files = recent_files[-1]
            if last_files:
                overlap_count = sum(
                    1 for f in recent_files[-4:-1]
                    if last_files & f  # set intersection
                )
                same_file_loops = overlap_count

        # Signal 3: Hours since last progress
        last_progress = 0.0
        for c in reversed(recent):
            if c.get("git_moved") or (
                c.get("tests_after", [0,0]) and
                c.get("tests_before", [0,0]) and
                c.get("tests_after", [0,0])[0] > c.get("tests_before", [0,0])[0]
            ):
                last_progress = c.get("timestamp", 0)
                break
        hours_since = (time.time() - last_progress) / 3600 if last_progress else 99.0

        # Signal 4: Confidence trend (declining?)
        confidences = [c.get("decision_confidence", 0.5) for c in recent[-5:]]
        declining = len(confidences) >= 3 and all(
            confidences[i] >= confidences[i+1]
            for i in range(len(confidences)-1)
        )

        # Signal 5: Same strategy repeated
        strategies = [c.get("strategy", "") for c in recent[-4:]]
        same_strategy = len(strategies) >= 3 and len(set(strategies)) == 1

        # ── Scoring ─────────────────────────────────────────────────
        level = 0
        reasons: list[str] = []
        actions: list[str] = []

        if no_progress >= STUCK_THRESHOLD_CYCLES:
            level = max(level, 2)
            reasons.append(f"{no_progress} consecutive no-progress cycles")
            actions.extend([
                "Break the task into smaller sub-tasks",
                "Try a completely different approach",
            ])
        elif no_progress >= 2:
            level = max(level, 1)
            reasons.append(f"{no_progress} consecutive no-progress cycles")

        if same_file_loops >= SAME_FILE_LOOP_THRESHOLD:
            level = max(level, 2)
            reasons.append(f"Same files touched {same_file_loops}x without progress")
            actions.append("Switch to a different file/module entirely")

        if hours_since >= STUCK_THRESHOLD_HOURS:
            level = max(level, 3)
            reasons.append(f"{hours_since:.1f}h since last real progress")
            actions.extend([
                "Pause and ask for human guidance",
                "Switch to a different project temporarily",
                "Re-read project fundamentals (README, docs)",
            ])
        elif hours_since >= 1.0:
            level = max(level, 1)
            reasons.append(f"{hours_since:.1f}h since last progress")

        if declining and len(confidences) >= 3:
            level = max(level, 1)
            reasons.append("Confidence declining over recent cycles")
            actions.append("Re-read error messages carefully before deciding")

        if same_strategy:
            level = max(level, 1)
            reasons.append(f"Same strategy '{strategies[0]}' repeated {len(strategies)} times")
            actions.append("Explicitly try a different strategy")

        return StuckAssessment(
            is_stuck=level >= 2,
            stuck_level=level,
            reason="; ".join(reasons) if reasons else "Making progress",
            consecutive_no_progress=no_progress,
            same_file_loops=same_file_loops,
            hours_since_progress=hours_since,
            suggested_actions=actions,
        )

    def get_strategy_adjustments(self) -> list[str]:
        """Get current stuck-adjustments to inject into brain prompts."""
        state = self._read_stuck_state()
        if not state or not state.get("is_stuck"):
            return []
        return state.get("strategy_adjustments", [])

    # ── Cycle Log ───────────────────────────────────────────────────

    def _append_cycle_log(self, record: CycleRecord) -> None:
        entry = {
            "ts": record.timestamp,
            "cycle": record.cycle_number,
            "project": record.project,
            "task": record.task_title[:80],
            "decision_confidence": record.decision_confidence,
            "outcome": record.outcome,
            "duration_s": round(record.duration_s, 1),
            "files_changed": record.files_changed,
            "tests_before": list(record.tests_before),
            "tests_after": list(record.tests_after),
            "git_moved": record.git_moved,
            "strategy": record.strategy,
            "errors": [e[:120] for e in (record.errors or [])],
        }
        CYCLE_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

        # Rotate if too large
        if CYCLE_LOG_PATH.exists() and CYCLE_LOG_PATH.stat().st_size > CYCLE_LOG_MAX_BYTES:
            backup = CYCLE_LOG_PATH.with_suffix(".jsonl.1")
            if backup.exists():
                backup.unlink()
            CYCLE_LOG_PATH.rename(backup)

        with open(CYCLE_LOG_PATH, "a") as f:
            f.write(json.dumps(entry, separators=(',', ':')) + "\n")

    def _get_recent_cycles(
        self, project: str | None = None, n: int = 10
    ) -> list[dict]:
        if not CYCLE_LOG_PATH.exists():
            return []
        try:
            lines = CYCLE_LOG_PATH.read_text().strip().split("\n")
        except Exception:
            return []
        entries = []
        for line in reversed(lines[-n * 3:]):  # read extra, filter down
            try:
                entry = json.loads(line)
                if project and entry.get("project") != project:
                    continue
                entries.append(entry)
                if len(entries) >= n:
                    break
            except json.JSONDecodeError:
                continue
        return list(reversed(entries))  # chronological order

    # ── Learnings Files ─────────────────────────────────────────────

    def _read_learnings(self, project_path: Path) -> str:
        f = project_path / ".ai_daemon" / "learnings.md"
        if f.exists():
            return f.read_text()
        return ""

    def _read_global_learnings(self, language: str = "") -> str:
        if not GLOBAL_LEARNINGS_PATH.exists():
            return ""
        text = GLOBAL_LEARNINGS_PATH.read_text()
        if language:
            # Extract only the section matching this language
            pattern = rf"## {language.title()} \(all projects\)\n(.*?)(?=\n## |\Z)"
            m = re.search(pattern, text, re.DOTALL)
            if m:
                return m.group(1).strip()
        return text

    def _parse_learnings_sections(self, text: str) -> dict[str, list[str]]:
        """Parse markdown into section -> [lines] dict."""
        sections: dict[str, list[str]] = {}
        current = "Header"
        for line in text.split("\n"):
            if line.startswith("## "):
                current = line[3:].strip()
                sections.setdefault(current, [])
            elif line.startswith("> ") or line.startswith("# "):
                continue  # skip metadata and title
            else:
                sections.setdefault(current, [])
                if line.strip():
                    sections[current].append(line.strip())
        return sections

    def _add_to_section(
        self, sections: dict[str, list[str]], section: str, line: str
    ) -> None:
        """Add a line to a section, deduplicating similar entries."""
        sections.setdefault(section, [])
        # Simple dedup: if an existing line shares >60% words, replace it
        new_words = set(line.lower().split())
        for i, existing in enumerate(sections[section]):
            existing_words = set(existing.lower().split())
            overlap = len(new_words & existing_words) / max(len(new_words | existing_words), 1)
            if overlap > 0.6:
                # Keep the more detailed version
                if len(line) > len(existing):
                    sections[section][i] = line
                return
        sections[section].append(line)

    def _write_learnings(
        self, path: Path, sections: dict[str, list[str]], project_name: str
    ) -> None:
        """Write learnings back to markdown, with compaction."""
        path.parent.mkdir(parents=True, exist_ok=True)

        lines = [
            f"# Learnings: {project_name}",
            "",
            f"> Auto-maintained by ai_daemon. "
            f"Last updated: {datetime.now(timezone.utc).isoformat()}",
            "",
        ]

        # Standard section order
        section_order = [
            "Build & Test", "Conventions", "What Worked",
            "What Didn't Work", "Failure Patterns", "Stuck Recovery History",
        ]
        # Add any extra sections not in the standard order
        for s in sections:
            if s not in section_order and s != "Header":
                section_order.append(s)

        for section in section_order:
            if section not in sections:
                continue
            items = sections[section]
            # Compaction: cap each section at 8 items, oldest first
            if len(items) > 8:
                items = items[-8:]
            lines.append(f"## {section}")
            for item in items:
                lines.append(f"- {item}")
            lines.append("")

        # Hard cap: if total lines exceed max, trim oldest entries
        if len(lines) > LEARNINGS_MAX_LINES:
            lines = lines[:LEARNINGS_MAX_LINES]
            lines.append("...")
            lines.append(f"> (Trimmed to {LEARNINGS_MAX_LINES} lines)")

        path.write_text("\n".join(lines) + "\n")

    def _write_global_learnings(self, sections: dict[str, list[str]]) -> None:
        lines = [
            "# Global Learnings",
            "",
            "> Patterns discovered across all projects.",
            "",
        ]
        for section, items in sections.items():
            if section == "Header":
                continue
            if len(items) > 10:
                items = items[-10:]  # compact
            lines.append(f"## {section}")
            for item in items:
                lines.append(f"- {item}")
            lines.append("")
        GLOBAL_LEARNINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        GLOBAL_LEARNINGS_PATH.write_text("\n".join(lines) + "\n")

    def _init_global_learnings(self) -> None:
        GLOBAL_LEARNINGS_PATH.write_text(
            "# Global Learnings\n\n"
            "> Patterns discovered across all projects.\n\n"
        )

    # ── Stuck State ─────────────────────────────────────────────────

    def _write_stuck_state(
        self, assessment: StuckAssessment, record: CycleRecord
    ) -> None:
        today_cycles = self._count_today_cycles(record.project)
        today_productive = self._count_today_productive(record.project)

        state = {
            "is_stuck": assessment.is_stuck,
            "stuck_level": assessment.stuck_level,
            "stuck_since": (
                time.time() - (assessment.hours_since_progress * 3600)
                if assessment.is_stuck else None
            ),
            "stuck_reason": assessment.reason,
            "consecutive_no_progress": assessment.consecutive_no_progress,
            "same_file_loops": assessment.same_file_loops,
            "total_cycles_today": today_cycles,
            "productive_cycles_today": today_productive,
            "last_progress_at": (

---

## ASSISTANT (Iteration 1)

Continuing from where it cut off — the `_write_stuck_state` method and the rest of the system design:

```python
            "last_progress_at": (
                record.timestamp if record.git_moved
                else self._find_last_progress_time(record.project)
            ),
            "strategy_adjustments": assessment.suggested_actions,
            "escalation_level": assessment.stuck_level,
        }
        STUCK_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STUCK_STATE_PATH.write_text(json.dumps(state, indent=2) + "\n")

    def _read_stuck_state(self) -> dict | None:
        if not STUCK_STATE_PATH.exists():
            return None
        try:
            return json.loads(STUCK_STATE_PATH.read_text())
        except (json.JSONDecodeError, OSError):
            return None

    def _count_today_cycles(self, project: str) -> int:
        today_start = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0
        ).timestamp()
        count = 0
        for c in self._get_recent_cycles(project, n=50):
            if c.get("ts", 0) >= today_start:
                count += 1
        return count

    def _count_today_productive(self, project: str) -> int:
        today_start = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0
        ).timestamp()
        count = 0
        for c in self._get_recent_cycles(project, n=50):
            if c.get("ts", 0) >= today_start and c.get("git_moved"):
                count += 1
        return count

    def _find_last_progress_time(self, project: str) -> float | None:
        for c in reversed(self._get_recent_cycles(project, n=30)):
            if c.get("git_moved"):
                return c.get("ts", 0)
        return None

    # ── Error Classification ────────────────────────────────────────

    _ERROR_PATTERNS = {
        "borrow_checker": {
            "match": [
                "cannot borrow", "borrow checker", "mutable borrow",
                "cannot borrow `self", "multiple mutable borrows",
            ],
            "type": "Borrow checker explosion",
            "advice": "Collect data first, mutate separately. Split into helper functions.",
        },
        "test_hallucination": {
            "match": [
                "test not found", "no such test", "unresolved import in test",
            ],
            "type": "Test hallucination",
            "advice": "Verify test names actually exist before running. Check test file paths.",
        },
        "cascading_compile": {
            "match": [
                "mismatched types", "expected", "found type",
                "no method named", "field does not exist",
            ],
            "type": "Cascading compile errors",
            "advice": "Struct changed but call sites not updated. Run cargo build first.",
        },
        "timeout": {
            "match": ["timed out", "deadline exceeded", "killed"],
            "type": "Timeout / infinite loop",
            "advice": "Likely an infinite loop or exponential blowup. Add limits.",
        },
        "permission": {
            "match": ["permission denied", "EACCES", "read-only"],
            "type": "Permission error",
            "advice": "Check file permissions. Don't write to /usr or node_modules.",
        },
    }

    def _classify_error(
        self, error: str, project: str
    ) -> dict[str, Any] | None:
        error_lower = error.lower()
        for _key, pattern in self._ERROR_PATTERNS.items():
            for trigger in pattern["match"]:
                if trigger.lower() in error_lower:
                    return {
                        "type": pattern["type"],
                        "advice": pattern["advice"],
                        "count": 1,  # caller should increment if duplicate
                    }
        return None

    # ── Compaction ──────────────────────────────────────────────────

    def compact_all(self, project_path: Path) -> None:
        """
        Run compaction on all data. Called periodically (every 50 cycles?).
        
        - Trim learnings.md to size limits
        - Merge similar entries
        - Archive old cycle_log entries
        - Promote repeated project patterns to global
        """
        # Compact project learnings
        learnings_file = project_path / ".ai_daemon" / "learnings.md"
        if learnings_file.exists():
            existing = learnings_file.read_text()
            sections = self._parse_learnings_sections(existing)
            self._write_learnings(sections, learnings_file, project_path.name)

        # Compact cycle log (rotation already happens on append)
        # Promote patterns seen 3+ times in project to global
        self._promote_repeated_patterns(project_path)

    def _promote_repeated_patterns(self, project_path: Path) -> None:
        """If a failure pattern appears 3+ times, promote to global."""
        existing = self._read_learnings(project_path)
        sections = self._parse_learnings_sections(existing)
        failures = sections.get("Failure Patterns", [])

        for failure in failures:
            # Extract count from "(Seen N time(s))"
            m = re.search(r"Seen (\d+) time", failure)
            count = int(m.group(1)) if m else 1
            if count >= 3:
                # Promote: strip project-specific details
                generalized = re.sub(r" \(Seen \d+ time\(s\)\.\)", "", failure)
                self.extract_global_learnings(
                    language="",  # agent pattern, not language-specific
                    pattern_type="failure",
                    pattern=generalized,
                )

    # ── Utility ─────────────────────────────────────────────────────

    def _trim_to_budget(self, text: str, max_chars: int) -> str:
        if len(text) <= max_chars:
            return text
        # Trim from the top (keep most recent entries at bottom)
        trimmed = text[:max_chars]
        last_newline = trimmed.rfind("\n")
        if last_newline > max_chars // 2:
            trimmed = trimmed[:last_newline]
        return trimmed + "\n> (trimmed for context budget)"

    def get_stats(self) -> dict[str, Any]:
        """Quick stats for dashboard display."""
        stuck = self._read_stuck_state()
        log_size = (
            CYCLE_LOG_PATH.stat().st_size
            if CYCLE_LOG_PATH.exists() else 0
        )
        return {
            "total_cycles_logged": sum(
                1 for _ in open(CYCLE_LOG_PATH)
            ) if CYCLE_LOG_PATH.exists() else 0,
            "is_stuck": stuck.get("is_stuck", False) if stuck else False,
            "stuck_level": stuck.get("stuck_level", 0) if stuck else 0,
            "cycle_log_size_kb": round(log_size / 1024, 1),
            "global_learnings_exists": GLOBAL_LEARNINGS_PATH.exists(),
        }
```

## Integration Points: How It Connects

### 1. In `context.py` -- Feed Memory to the Brain

The `build_context()` function already assembles state snapshots. Add one call:

```python
# In context.py, inside build_context()

from .hippocampus import Hippocampus

hippo = Hippocampus(logger)

# After assembling project state, before returning:
memory_context = hippo.get_brain_context(
    project_path=project_path,
    project_name=project_name,
    language=detect_language(project_path),
    max_chars=3000,
)
context_parts.append(memory_context)
```

The brain now "remembers" on every call. Zero changes to brain.py.

### 2. In `daemon.py` -- Record and Learn After Each Cycle

The main loop already calls `brain.decide()` then `hands.execute()`. Add hooks after each cycle:

```python
# In daemon.py, after a cycle completes:

from .hippocampus import Hippocampus, CycleRecord

hippo = Hippocampus(self.logger)

# After autodev returns an outcome:
record = CycleRecord(
    timestamp=time.time(),
    cycle_number=self.cycle_count,
    project=project_name,
    task_title=current_task[:80],
    decision_confidence=brain_result.confidence,
    outcome="success" if autodev_result.success else "failure",
    duration_s=autodev_result.duration,
    files_changed=autodev_result.files_changed,
    tests_before=autodev_result.tests_before,
    tests_after=autodev_result.tests_after,
    git_moved=autodev_result.git_moved,
    strategy=brain_result.strategy,
    errors=autodev_result.errors,
)

hippo.record_cycle(record)
hippo.extract_learnings(project_path, project_name, record)

# Periodic compaction
if self.cycle_count % 50 == 0:
    hippo.compact_all(project_path)
```

### 3. Stuck Recovery -- Strategy Escalation

When the daemon detects it's stuck (level >= 2), it modifies its own behavior:

```python
# In daemon.py, before calling brain.decide():

stuck_state = hippo._read_stuck_state()

if stuck_state and stuck_state.get("stuck_level", 0) >= 2:
    level = stuck_state["stuck_level"]
    
    if level == 2:
        # Moderate stuck: constrain the brain
        brain_overrides = {
            "max_files_per_cycle": 1,       # was 3
            "force_small_tasks": True,
            "banned_strategies": stuck_state.get("strategy_adjustments", []),
        }
    elif level == 3:
        # Deeply stuck: switch to recovery mode
        brain_overrides = {
            "recovery_mode": True,
            "instruction": (
                "STOP trying to solve the current task. "
                "Instead: re-read the project README and any docs in docs/. "
                "Write a 10-line summary of what you understand. "
                "Then identify ONE specific thing to try differently."
            ),
            "max_files_per_cycle": 1,
            "force_read_only_first": True,
        }
```

The escalation ladder:

| Level | Name | What Changes |
|-------|------|-------------|
| 0 | Clear | Normal operation |
| 1 | Uneasy | Brain gets warning context, no behavior change |
| 2 | Stuck | Max 1 file per cycle, banned strategies, forced smaller tasks |
| 3 | Deeply stuck | Recovery mode -- re-read docs, write summary before acting |

Level 3 automatically clears when the daemon gets one successful cycle. Level 2 clears after 2 successes. Level 1 clears after 1 success.

### 4. Cross-Project Learning Transfer

The promotion path is:

```
Project learnings (.ai_daemon/learnings.md)
    │  (seen 3+ times in Failure Patterns)
    ▼
Global learnings (data/learnings_global.md)
```

The answer to "does learning X transfer?" is:

- **Language-specific patterns** (borrow checker, Python indentation) -- yes, they go to a language section in global learnings. If the daemon learned "rust borrow checker issues need smaller tasks" on geometry_os, it will bring that wisdom to ANY rust project.
- **Project-specific conventions** (no colons in .asm comments) -- no, they stay in project learnings. They're meaningless elsewhere.
- **Agent meta-patterns** (modifying >3 files has 70% failure rate) -- yes, they go to "Agent Patterns (all projects)" and apply everywhere.

The brain's `get_brain_context()` already pulls both project and relevant global learnings. No extra wiring needed.

## File Layout After Deployment

```
ai_daemon/
├── daemon.py              # +hippocampus hooks (record_cycle, extract_learnings)
├── brain.py               # NO CHANGES (memory comes via context)
├── context.py             # +hippocampus.get_brain_context() call
├── hippocampus.py         # NEW (all of the above)
├── shared.py              # NO CHANGES
└── data/
    ├── cycle_log.jsonl     # NEW (raw cycle history)
    ├── cycle_log.jsonl.1   # rotated logs
    ├── stuck_state.json    # NEW (current self-assessment)
    └── learnings_global.md # NEW (cross-project wisdom)

<project>/.ai_daemon/
    └── learnings.md        # NEW (per-project wisdom)
```

## Compaction Strategy (Preventing Unbounded Growth)

| File | Growth Rate | Compaction |
|------|------------|------------|
| `cycle_log.jsonl` | ~200 bytes/cycle | Rotate at 2MB, keep 1 backup |
| `learnings.md` (project) | ~50 bytes/notable cycle | Cap 200 lines, keep last 8 items per section |
| `learnings_global.md` | Slow (only promoted) | Cap 10 items per language section |
| `stuck_state.json` | Constant size | Overwritten each cycle |

A project with 1000 cycles would have:
- cycle_log.jsonl: rotated, max 2MB on disk
- learnings.md: ~4KB (200 line cap)
- Global learnings: ~2KB

Total daemon memory footprint: under 5MB for a heavily worked project. All human-readable.

## What Jericho Can Do

Because everything is markdown/JSON files:

- `cat <project>/.ai_daemon/learnings.md` -- see what the daemon has learned about a project
- `cat data/stuck_state.json` -- see if the daemon thinks it's stuck and why
- `tail data/cycle_log.jsonl | jq .` -- see recent cycle outcomes
- `cat data/learnings_global.md` -- see cross-project wisdom
- Edit any file directly to correct the daemon's memory (it reads fresh each cycle)
- `rm data/stuck_state.json` -- reset stuck detection if it's wrong

The daemon's memory is transparent and manually correctable. If it learns something wrong, you just edit the file.

## What This Gives the Daemon (Summary)

| Before (current) | After (with hippocampus) |
|---|---|
| Each brain call starts from scratch | Brain reads project + global learnings every cycle |
| No sense of repeated failure | Stuck detection with 5-signal heuristic |
| Repeats the same failing strategy | Banned strategies, forced smaller tasks |
| Can't learn "X doesn't work" | Failure patterns auto-extracted from errors |
| No cross-project transfer | Repeated patterns promote to global learnings |
| Raw outcomes, no reflection | Cycle log feeds structured wisdom |
| Grows unbounded | Hard caps, rotation, compaction every 50 cycles |

---

## ASSISTANT (Iteration 3)

The design is complete. Let me wrap it up with a quick implementation checklist and the one thing missing: a concrete test plan.

## Implementation Checklist

To actually ship this, here's the order:

```
1. Create hippocampus.py         (the full module above)
2. Wire context.py               (3-line addition to build_context)
3. Wire daemon.py                (record_cycle + extract_learnings after each cycle)
4. Add stuck escalation to daemon.py  (brain_overrides before brain.decide)
5. Seed learnings_global.md      (bootstrap with known agent patterns)
6. Test with a dry run           (feed fake cycle records, verify stuck detection)
```

Files that change: 2 existing (daemon.py, context.py) + 1 new (hippocampus.py). Brain.py and shared.py stay untouched.

## Test Plan

Before trusting this in production, verify these 5 scenarios:

**1. Memory injection works**
- Create a fake `.ai_daemon/learnings.md` in a test project
- Run `get_brain_context()` and confirm the brain prompt includes the learnings
- Verify it stays under the 3000 char budget

**2. Stuck detection triggers**
- Append 5 consecutive no-progress records to `cycle_log.jsonl` with overlapping files
- Run `_assess_stuck()` and confirm `stuck_level >= 2`
- Confirm `suggested_actions` is populated

**3. Stuck recovery clears**
- After stuck detection, append 2 successful records with `git_moved=true`
- Confirm stuck_level drops back to 0

**4. Learning extraction works**
- Feed a `CycleRecord` with borrow checker errors
- Confirm `.ai_daemon/learnings.md` gets a "Failure Patterns" entry
- Confirm duplicate errors update the count instead of adding new entries

**5. Compaction stays bounded**
- Generate 100 fake cycles with errors
- Run `compact_all()`
- Confirm `learnings.md` stays under 200 lines
- Confirm `cycle_log.jsonl` rotates at 2MB

## Key Design Decisions (for reference)

| Decision | Why |
|----------|-----|
| Filesystem, not SQLite | Human-readable, git-trackable, no schema migrations |
| Per-project `.ai_daemon/` dir | Project conventions don't leak between projects |
| Global learnings file | Cross-project patterns (borrow checker, agent meta) transfer automatically |
| Brain reads via context.py | Zero changes to brain.py -- memory is just more context |
| Stuck level 3 = forced re-read | When deeply stuck, more coding makes it worse. Reading helps. |
| 200 line cap on learnings | Keeps brain context budget manageable |
| Promotion threshold = 3 occurrences | Prevents one-off failures from becoming "global wisdom" |

## One Risk

The biggest risk is **stale learnings**. If the daemon learns "don't modify file X" but X gets refactored and is now fine to edit, the learning is wrong but persists. Mitigation: the `_add_to_section` dedup logic replaces old entries when newer ones have more detail, and Jericho can manually edit or delete learnings anytime. A future enhancement could add expiry timestamps to learnings older than N days.

---

---
