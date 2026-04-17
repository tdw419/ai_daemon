"""
Reflector -- periodic self-assessment for the daemon.

The daemon's metacognition. Every N cycles it pauses to ask:
  - Am I making real progress or just thrashing?
  - Is my approach to this project actually working?
  - What would I do differently if I started over?

This is different from stuck detection (which is reactive).
The reflector is PROACTIVE -- it runs even when things are going fine,
looking for strategic improvements.

Trigger: every 20 cycles, or when the brain would otherwise idle.
Output: stored in data/memory/reflections.md (human-readable).
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .shared import DaemonLogger, DATA_DIR

REFLECTIONS_FILE = DATA_DIR / "memory" / "reflections.md"
REFLECTIONS_JSON = DATA_DIR / "memory" / "reflections.json"

REFLECT_PROMPT = """You are the REFLECTION module of an autonomous AI builder daemon.
You are reviewing your own performance over the last {n_cycles} cycles on project "{project_name}".

## Recent Outcomes
{outcomes}

## Memory Context
{memory_context}

## Current Project State
{project_state}

## Your Task

Answer these questions honestly:

1. **Progress Assessment**: Am I making real forward progress, or am I thrashing? 
   Look at the pattern of successes/failures. Are tests improving? Are new features landing?

2. **Approach Quality**: Is my current approach (how I decompose tasks, what I prioritize) 
   actually effective for this project? Or am I stuck in a local optimum?

3. **Pattern Detection**: Do I see any patterns in my failures? Same error type? Same file? 
   Same kind of task failing repeatedly?

4. **Strategy Recommendation**: Based on this analysis, should I:
   - Continue as-is (it's working)
   - Change task decomposition (smaller/different slices)
   - Change priority ordering
   - Ask for human guidance on a specific blocker
   - Switch to a different project temporarily

Output JSON:
```json
{{
  "progress": "forward|thrashing|stalled|regressing",
  "approach_quality": "effective|marginal|ineffective",
  "failure_pattern": "description of pattern or 'none detected'",
  "recommendation": "continue|adjust_decomposition|reorder_priorities|ask_human|switch_project",
  "recommendation_detail": "specific actionable suggestion",
  "confidence": 0.0-1.0,
  "should_pause": false,
  "reflections": "1-2 sentence honest self-assessment"
}}
```"""


@dataclass
class Reflection:
    """A single self-assessment."""
    ts: float
    project: str
    progress: str  # forward|thrashing|stalled|regressing
    approach_quality: str  # effective|marginal|ineffective
    failure_pattern: str
    recommendation: str
    recommendation_detail: str
    confidence: float
    should_pause: bool
    reflections: str
    cycle_number: int = 0

    def to_dict(self) -> dict:
        return {
            "ts": self.ts,
            "project": self.project,
            "progress": self.progress,
            "approach_quality": self.approach_quality,
            "failure_pattern": self.failure_pattern,
            "recommendation": self.recommendation,
            "recommendation_detail": self.recommendation_detail,
            "confidence": self.confidence,
            "should_pause": self.should_pause,
            "reflections": self.reflections,
            "cycle_number": self.cycle_number,
        }


class Reflector:
    """Periodic self-assessment engine.

    Usage:
        ref = Reflector(logger)
        ref.load()

        # Every N cycles
        if ref.should_reflect("my_project", cycle_number):
            result = ref.reflect("my_project", outcomes, memory_ctx, project_state)
            if result.should_pause:
                do_pause()
    """

    REFLECT_INTERVAL = 20  # reflect every 20 cycles per project

    def __init__(self, logger: DaemonLogger) -> None:
        self.logger = logger
        self.reflections: list[Reflection] = []
        self._last_reflection: dict[str, float] = {}  # project -> cycle_number

    def load(self) -> None:
        """Load reflections from DB if available, else from file."""
        self.reflections = []
        
        # Try DB first
        try:
            from .db import db
            rows = db.execute(
                "SELECT r.*, p.name as project_name FROM reflections r "
                "JOIN projects p ON p.id = r.project_id "
                "ORDER BY r.created_at DESC LIMIT 100",
                fetch=True
            ) or []
            for r in rows:
                # Handle created_at: psycopg2 returns datetime, not float
                ca = r.get("created_at")
                ts = time.time()
                if ca:
                    if isinstance(ca, float):
                        ts = ca
                    elif hasattr(ca, 'timestamp'):
                        ts = ca.timestamp()

                self.reflections.append(Reflection(
                    ts=ts,
                    project=r.get("project_name", ""),
                    progress=r.get("progress", ""),
                    approach_quality=r.get("approach_quality", ""),
                    failure_pattern=r.get("failure_pattern", ""),
                    recommendation=r.get("recommendation", ""),
                    recommendation_detail=r.get("detail", ""),
                    confidence=r.get("confidence", 0.5) or 0.5,
                    should_pause=r.get("should_pause", False),
                    reflections=r.get("reflections_text", ""),
                    cycle_number=r.get("cycle_number", 0),
                ))
            if rows:
                self.logger.log(f"REFLECTOR: loaded {len(rows)} reflections from DB")
                return
        except Exception:
            pass  # DB not available, try file

        # Fallback: load from file
        if not REFLECTIONS_JSON.exists():
            return
        try:
            data = json.loads(REFLECTIONS_JSON.read_text())
            for r in data:
                self.reflections.append(Reflection(
                    ts=r.get("ts", 0),
                    project=r.get("project", ""),
                    progress=r.get("progress", ""),
                    approach_quality=r.get("approach_quality", ""),
                    failure_pattern=r.get("failure_pattern", ""),
                    recommendation=r.get("recommendation", ""),
                    recommendation_detail=r.get("recommendation_detail", ""),
                    confidence=r.get("confidence", 0.5),
                    should_pause=r.get("should_pause", False),
                    reflections=r.get("reflections", ""),
                    cycle_number=r.get("cycle_number", 0),
                ))
            self.logger.log(f"REFLECTOR: loaded {len(self.reflections)} past reflections from file")
        except Exception as e:
            self.logger.log(f"REFLECTOR: failed to load: {e}")

    def save(self) -> None:
        """Save reflections to DB (primary) and file (backup)."""
        if not self.reflections:
            return

        latest = self.reflections[-1]

        # Primary: save to DB
        try:
            from .db import db
            project = db.get_project(latest.project)
            if project:
                db.execute(
                    "INSERT INTO reflections (project_id, progress, approach_quality, failure_pattern, "
                    "recommendation, should_pause, detail, confidence, reflections_text, cycle_number) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        project['id'],
                        latest.progress,
                        latest.approach_quality,
                        latest.failure_pattern,
                        latest.recommendation,
                        latest.should_pause,
                        latest.recommendation_detail,
                        latest.confidence,
                        latest.reflections,
                        latest.cycle_number,
                    ),
                )
        except Exception as e:
            self.logger.log(f"REFLECTOR: DB save failed: {e}")

        # Backup: save to file (for backwards compat and human readability)
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        (DATA_DIR / "memory").mkdir(parents=True, exist_ok=True)

        REFLECTIONS_JSON.write_text(json.dumps(
            [r.to_dict() for r in self.reflections[-50:]],
            indent=2, default=str,
        ))

        lines = ["# Daemon Self-Reflections\n"]
        for r in reversed(self.reflections[-20:]):
            ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(r.ts))
            lines.append(f"## {ts} -- {r.project} (cycle #{r.cycle_number})")
            lines.append(f"- Progress: **{r.progress}**")
            lines.append(f"- Approach: **{r.approach_quality}**")
            lines.append(f"- Failure pattern: {r.failure_pattern}")
            lines.append(f"- Recommendation: **{r.recommendation}** -- {r.recommendation_detail}")
            lines.append(f"- Confidence: {r.confidence:.0%}")
            if r.should_pause:
                lines.append(f"- **SHOULD PAUSE**")
            lines.append(f"- Self-assessment: {r.reflections}")
            lines.append("")

        REFLECTIONS_FILE.write_text("\n".join(lines))

    def should_reflect(self, project_name: str, cycle_number: int) -> bool:
        """Check if it's time for a reflection on this project."""
        last = self._last_reflection.get(project_name, 0)
        return cycle_number - last >= self.REFLECT_INTERVAL

    def reflect(
        self,
        project_name: str,
        outcomes: list[dict],
        memory_context: str,
        project_state: str,
        cycle_number: int = 0,
    ) -> Reflection | None:
        """Run a self-assessment.

        Args:
            project_name: which project to reflect on
            outcomes: list of recent outcome dicts from memory
            memory_context: brain context from memory system
            project_state: current project state summary
            cycle_number: current cycle number
        """
        self.logger.log(f"REFLECTOR: reflecting on {project_name} (cycle #{cycle_number})")

        # Format outcomes for the prompt
        outcomes_str = self._format_outcomes(outcomes[-20:])

        prompt = REFLECT_PROMPT.format(
            n_cycles=len(outcomes),
            project_name=project_name,
            outcomes=outcomes_str,
            memory_context=memory_context[:2000] or "(no memory context)",
            project_state=project_state[:2000] or "(no project state)",
        )

        # Use model_choice for reflection (fast tier -- it's just self-assessment)
        try:
            mc_path = str(Path.home() / "zion/projects/model_choice")
            if mc_path not in sys.path:
                sys.path.insert(0, mc_path)
            import model_choice
            response = model_choice.generate(
                prompt,
                template="cheap",
                temperature=0.7,
                max_tokens=2000,
            )
        except Exception as e:
            self.logger.log(f"REFLECTOR: model_choice error: {e}, trying hermes")
            try:
                result = subprocess.run(
                    ["hermes", "chat", "-q", prompt, "-Q", "-t", ""],
                    capture_output=True, text=True, timeout=120,
                )
                response = result.stdout.strip() if result.returncode == 0 else ""
            except (subprocess.TimeoutExpired, Exception) as e2:
                self.logger.log(f"REFLECTOR: hermes error: {e2}")
                return None

        if not response:
            self.logger.log("REFLECTOR: empty response")
            return None

        # Parse the response
        reflection = self._parse_reflection(response, project_name, cycle_number)
        if reflection:
            self.reflections.append(reflection)
            self._last_reflection[project_name] = cycle_number
            self.save()
            self.logger.log(
                f"REFLECTOR: progress={reflection.progress}, "
                f"recommendation={reflection.recommendation}, "
                f"should_pause={reflection.should_pause}"
            )

        return reflection

    def _format_outcomes(self, outcomes: list[dict]) -> str:
        if not outcomes:
            return "(no recent outcomes)"
        lines = []
        for o in outcomes[-15:]:
            ts = time.strftime("%H:%M", time.localtime(o.get("ts", 0)))
            status = "OK" if o.get("success") else "FAIL"
            task = o.get("task_title", "?")[:40]
            outcome = o.get("outcome", "")[:60]
            lines.append(f"  [{ts}] {status} '{task}' -- {outcome}")
        return "\n".join(lines)

    def _parse_reflection(self, response: str, project: str, cycle: int) -> Reflection | None:
        import re
        # Extract JSON
        m = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', response, re.DOTALL)
        if m:
            json_str = m.group(1).strip()
        else:
            # Try to find bare JSON
            start = response.find('{')
            end = response.rfind('}')
            if start == -1 or end == -1:
                return None
            json_str = response[start:end + 1]

        try:
            data = json.loads(json_str)
        except json.JSONDecodeError:
            self.logger.log(f"REFLECTOR: invalid JSON in response")
            return None

        return Reflection(
            ts=time.time(),
            project=project,
            progress=data.get("progress", "unknown"),
            approach_quality=data.get("approach_quality", "unknown"),
            failure_pattern=data.get("failure_pattern", ""),
            recommendation=data.get("recommendation", "continue"),
            recommendation_detail=data.get("recommendation_detail", ""),
            confidence=float(data.get("confidence", 0.5)),
            should_pause=bool(data.get("should_pause", False)),
            reflections=data.get("reflections", ""),
            cycle_number=cycle,
        )

    def latest_for(self, project_name: str) -> Reflection | None:
        """Get the latest reflection for a project."""
        for r in reversed(self.reflections):
            if r.project == project_name:
                return r
        return None

    def build_reflection_context(self, project_name: str) -> str:
        """Build context from latest reflection for the brain."""
        r = self.latest_for(project_name)
        if not r:
            return ""
        return (
            f"## Last Self-Reflection ({time.strftime('%Y-%m-%d %H:%M', time.localtime(r.ts))})\n"
            f"- Progress: {r.progress}\n"
            f"- Approach quality: {r.approach_quality}\n"
            f"- Failure pattern: {r.failure_pattern}\n"
            f"- Recommendation: {r.recommendation} -- {r.recommendation_detail}\n"
            f"- Self-assessment: {r.reflections}\n"
        )
