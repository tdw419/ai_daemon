"""
Brain -- RFL-powered thinking phase for the daemon.

Uses RFL templates (daemon-plan, daemon-decide) for structured thinking.
Falls back to raw hermes calls if RFL isn't available.

Two decision paths:
  - plan_project(): RFL daemon-plan template (3 iterations, deep analysis)
  - think(): RFL daemon-decide template (2 iterations, quick decision)
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .shared import DaemonLogger

RFL_PATH = Path.home() / "zion/projects/recursive_feedback_loop"


def _get_model_choice():
    """Lazily import model_choice."""
    mc_path = Path.home() / "zion/projects/model_choice"
    if str(mc_path) not in sys.path:
        sys.path.insert(0, str(mc_path))
    import model_choice
    return model_choice


@dataclass
class BrainDecision:
    """What the brain decided to do."""
    action: str  # "execute_task" | "generate_roadmap" | "skip" | "needs_human"
    task_title: str = ""
    task_description: str = ""
    task_prompt: str = ""  # the full prompt for hermes chat
    reasoning: str = ""
    confidence: float = 0.0
    model_suggestion: str = ""
    skills: list[str] = field(default_factory=list)

    @property
    def is_actionable(self) -> bool:
        return self.action == "execute_task" and bool(self.task_prompt)


class Brain:
    """The thinking half of the daemon.

    Uses RFL templates for structured multi-iteration thinking.
    Each call runs a short RFL loop that goes progressively deeper.
    """

    def __init__(
        self,
        logger: DaemonLogger,
        model: str = "",
        provider: str = "",
        rfl_iterations: int = 3,
        rfl_max_context_tokens: int = 8000,
    ) -> None:
        self.logger = logger
        self.model = model
        self.provider = provider
        self.rfl_iterations = rfl_iterations
        self.rfl_max_context_tokens = rfl_max_context_tokens
        self._rfl_available = self._check_rfl()

    def _check_rfl(self) -> bool:
        """Check if RFL is importable."""
        try:
            if str(RFL_PATH) not in sys.path:
                sys.path.insert(0, str(RFL_PATH))
            from recursive_feedback_loop.config import LoopConfig
            from recursive_feedback_loop.loop_runner import LoopRunner
            from recursive_feedback_loop.templates import load_template
            return True
        except ImportError:
            return False

    def think(
        self,
        project_context: str,
        outcome_history: str = "",
    ) -> BrainDecision:
        """Quick think: pick next task, generate executor prompt.

        Uses daemon-decide template (2 RFL iterations).
        """
        self.logger.log("BRAIN: thinking (daemon-decide template)")

        if self._rfl_available:
            return self._rfl_think(project_context, outcome_history)
        return self._fallback_think(project_context, outcome_history)

    def plan_project(
        self,
        project_context: str,
        outcome_history: str = "",
    ) -> list[dict]:
        """Deep think: generate a full task plan for a project.

        Uses daemon-plan template (3 RFL iterations).
        Returns list of {"title": ..., "description": ...}.
        """
        if self._rfl_available:
            self.logger.log("BRAIN: planning (daemon-plan template)")
            tasks = self._rfl_plan(project_context, outcome_history)
            if tasks:
                return tasks
            self.logger.log("BRAIN: RFL plan returned 0 tasks, trying fallback")

        return self._fallback_plan(project_context)

    # ── RFL-powered paths ─────────────────────────────────────────────

    def _rfl_think(self, project_context: str, outcome_history: str) -> BrainDecision:
        """Use RFL daemon-decide template for task-level decision."""
        try:
            from recursive_feedback_loop.config import LoopConfig
            from recursive_feedback_loop.loop_runner import LoopRunner
            from recursive_feedback_loop.templates import load_template, apply_template
        except ImportError:
            return self._fallback_think(project_context, outcome_history)

        tmpl = load_template("daemon-decide")
        if not tmpl:
            self.logger.log("BRAIN: daemon-decide template not found, using fallback")
            return self._fallback_think(project_context, outcome_history)

        result = apply_template(tmpl, {
            "project_name": "current project",
            "project_state": project_context[:6000],
            "outcome_history": outcome_history[:3000] or "(no previous outcomes)",
        })

        config = LoopConfig(
            seed_prompt=result["seed_prompt"],
            max_iterations=2,
            max_runtime_seconds=300,
            iteration_timeout=300,
            mode="oneshot",
            compaction_strategy="hierarchical",
            max_context_tokens=self.rfl_max_context_tokens,
            hermes_model=self.model or None,
            hermes_provider=self.provider or None,
            save_snapshots=False,
            export_format="jsonl",
        )

        runner = LoopRunner(config)
        state = runner.run()

        # Extract the last assistant response
        response = self._last_assistant_response(state)
        if not response:
            self.logger.log("BRAIN: RFL produced no output")
            return BrainDecision(action="skip", reasoning="RFL produced no output")

        decision = self._parse_decision(response)
        self.logger.log(f"BRAIN: {decision.action} -- {decision.task_title[:60]}")
        return decision

    def _rfl_plan(self, project_context: str, outcome_history: str) -> list[dict]:
        """Use RFL daemon-plan template for project planning."""
        try:
            from recursive_feedback_loop.config import LoopConfig
            from recursive_feedback_loop.loop_runner import LoopRunner
            from recursive_feedback_loop.templates import load_template, apply_template
        except ImportError:
            return self._fallback_plan(project_context)

        tmpl = load_template("daemon-plan")
        if not tmpl:
            self.logger.log("BRAIN: daemon-plan template not found, using fallback")
            return self._fallback_plan(project_context)

        result = apply_template(tmpl, {
            "project_name": "current project",
            "project_state": project_context[:8000],
            "outcome_history": outcome_history[:3000] or "(no previous outcomes)",
        })

        config = LoopConfig(
            seed_prompt=result["seed_prompt"],
            max_iterations=self.rfl_iterations,
            max_runtime_seconds=600,
            iteration_timeout=300,
            mode="oneshot",
            compaction_strategy="hierarchical",
            max_context_tokens=10000,
            hermes_model=self.model or None,
            hermes_provider=self.provider or None,
            save_snapshots=False,
            export_format="jsonl",
        )

        runner = LoopRunner(config)
        state = runner.run()

        response = self._last_assistant_response(state)
        if not response:
            self.logger.log("BRAIN: RFL plan produced no output")
            return []

        # Debug: log what we got
        self.logger.log(f"BRAIN: RFL raw response ({len(response)} chars): {response[:500]}")
        if len(response) > 500:
            self.logger.log(f"BRAIN: RFL response tail: ...{response[-500:]}")

        tasks = self._parse_task_list(response)
        self.logger.log(f"BRAIN: RFL plan produced {len(tasks)} tasks")
        return tasks

    # ── Fallback paths (no RFL) ───────────────────────────────────────

    def _fallback_think(self, project_context: str, outcome_history: str) -> BrainDecision:
        """Single hermes call fallback."""
        prompt = self._build_think_prompt(project_context, outcome_history)
        self.logger.log(f"BRAIN: fallback think ({len(prompt)} chars)")
        response = self._hermes_call(prompt, timeout=120)
        if not response:
            return BrainDecision(action="skip", reasoning="No response from model")
        return self._parse_decision(response)

    def _fallback_plan(self, project_context: str) -> list[dict]:
        """Single hermes call fallback for planning."""
        prompt = (
            f"Analyze this project and create an implementation plan.\n\n"
            f"{project_context}\n\n"
            f"Output a JSON array of tasks: [{{\"title\": \"...\", \"description\": \"...\"}}]\n"
            f"Tasks should be ordered by dependency. Each completable in one session.\n"
            f"Output ONLY the JSON array."
        )
        response = self._hermes_call(prompt, timeout=300)
        if not response:
            return []
        return self._parse_task_list(response)

    # ── Prompt building ────────────────────────────────────────────────

    def _build_think_prompt(self, project_context: str, outcome_history: str) -> str:
        parts = [
            "You are the BRAIN of an autonomous AI builder daemon.",
            "Analyze the project state and decide what to do next.",
            "",
            "## Project State",
            project_context,
        ]
        if outcome_history:
            parts.extend(["", "## Recent Outcomes", outcome_history])
        parts.extend([
            "",
            "## Your Decision (JSON only)",
            "```json",
            '{ "action": "execute_task", "task_title": "...", "task_description": "...", '
            '"task_prompt": "FULL prompt for executor (self-contained, specific files, specific changes, test command)", '
            '"reasoning": "...", "confidence": 0.9, "model_suggestion": "", "skills": [] }',
            "```",
        ])
        return "\n".join(parts)

    # ── Parsing ────────────────────────────────────────────────────────

    @staticmethod
    def _last_assistant_response(state: Any) -> str | None:
        """Extract last assistant response from RFL loop state."""
        if not state or not state.conversation or not state.conversation.turns:
            return None
        for turn in reversed(state.conversation.turns):
            if turn.role == "assistant":
                return turn.content
        return None

    def _parse_decision(self, response: str) -> BrainDecision:
        json_str = self._extract_json(response)
        if not json_str:
            return BrainDecision(action="skip", reasoning=f"Could not parse: {response[:200]}")
        try:
            data = json.loads(json_str)
        except json.JSONDecodeError:
            return BrainDecision(action="skip", reasoning=f"Invalid JSON: {json_str[:200]}")

        # Handle case where model returns a list instead of a single object
        if isinstance(data, list):
            if len(data) == 0:
                return BrainDecision(action="skip", reasoning="Empty list returned")
            data = data[0]  # take the first item

        if not isinstance(data, dict):
            return BrainDecision(action="skip", reasoning=f"Unexpected type: {type(data).__name__}, expected dict. Content: {str(data)[:200]}")

        return BrainDecision(
            action=data.get("action", "skip"),
            task_title=data.get("task_title", ""),
            task_description=data.get("task_description", ""),
            task_prompt=data.get("task_prompt", ""),
            reasoning=data.get("reasoning", ""),
            confidence=float(data.get("confidence", 0.5)),
            model_suggestion=data.get("model_suggestion", ""),
            skills=data.get("skills", []),
        )

    def _parse_task_list(self, response: str) -> list[dict]:
        json_str = self._extract_json(response)
        if not json_str:
            return []
        try:
            data = json.loads(json_str)
        except json.JSONDecodeError:
            return []
        if isinstance(data, list):
            return [
                {"title": t.get("title", "Untitled"), "description": t.get("description", "")}
                for t in data if isinstance(t, dict)
            ]
        return []

    @staticmethod
    def _extract_json(text: str) -> str | None:
        """Extract JSON from text that may have markdown fences or noise."""
        import re

        # Strip common hermes warning lines
        lines = text.split("\n")
        cleaned_lines = []
        for line in lines:
            if line.strip().startswith("⚠️"):
                continue
            if "Normalized model" in line:
                continue
            cleaned_lines.append(line)
        text = "\n".join(cleaned_lines)

        # Fenced code block
        m = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', text, re.DOTALL)
        if m:
            candidate = m.group(1).strip()
            # Verify it's valid JSON and is a dict or list (not a bare string/number)
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, (dict, list)):
                    return candidate
            except json.JSONDecodeError:
                pass

        # Bare { ... } or [ ... ] -- find the largest valid JSON
        for start_char, end_char in [('[', ']'), ('{', '}')]:
            start = 0
            while True:
                start = text.find(start_char, start)
                if start == -1:
                    break
                depth = 0
                for i in range(start, len(text)):
                    if text[i] == start_char: depth += 1
                    elif text[i] == end_char:
                        depth -= 1
                        if depth == 0:
                            candidate = text[start:i + 1]
                            try:
                                json.loads(candidate)
                                return candidate
                            except json.JSONDecodeError:
                                pass
                            break
                start += 1
        return None

    # ── Hermes interface ───────────────────────────────────────────────

    def _hermes_call(self, prompt: str, timeout: int = 120) -> str | None:
        """Call an LLM via model_choice with hermes fallback."""
        # Try model_choice first
        try:
            mc = _get_model_choice()
            result = mc.generate(
                prompt,
                complexity="balanced",
                template="cheap",
                model=self.model or None,
                temperature=0.7,
                max_tokens=4000,
            )
            if result and result.strip():
                return self._clean_output(result.strip())
        except Exception as e:
            self.logger.log(f"BRAIN: model_choice error: {e}")

        # Fallback to hermes chat
        cmd = ["hermes", "chat", "-q", prompt, "-Q", "-t", ""]
        if self.model: cmd.extend(["-m", self.model])
        if self.provider: cmd.extend(["--provider", self.provider])
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            if result.returncode == 0 and result.stdout.strip():
                return self._clean_output(result.stdout.strip())
        except subprocess.TimeoutExpired:
            self.logger.log(f"BRAIN: hermes timeout ({timeout}s)")
        except Exception as e:
            self.logger.log(f"BRAIN: hermes error: {e}")
        return None

    @staticmethod
    def _clean_output(raw: str) -> str:
        lines = raw.split("\n")
        cleaned = []
        for line in lines:
            s = line.strip()
            if any(p in s for p in ["preparing", "┊"]): continue
            if s.startswith("╭─") or s.startswith("╰─"): continue
            if s and all(c in "╭╮╰╯│─┃┆┊║═" for c in s): continue
            cleaned.append(line)
        return "\n".join(cleaned).strip()
