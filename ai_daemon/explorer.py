"""
Explorer -- possibility tree integration for the daemon.

Uses the "possibilities" tool to do divergent exploration before
convergent planning. Three integration points:

1. Pre-planning: explore a new project's option space before daemon-plan
2. Stuck recovery: contrarian/wildcard ideas when the daemon is stuck
3. Re-exploration: periodic check if current trajectory is optimal

The key insight: daemon-plan is convergent (picks ONE path).
Possibilities is divergent (explores MANY paths).
You need both. Diverge first, then converge.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

from .shared import DaemonLogger, DATA_DIR

MEMORY_DIR = DATA_DIR / "memory"

EXPLORATIONS_DIR = DATA_DIR / "explorations"


class ExplorationResult:
    """Result of a possibilities exploration run."""

    def __init__(self, tree_path: Path, seed_question: str) -> None:
        self.tree_path = tree_path
        self.seed_question = seed_question
        self.top_paths: list[dict] = []
        self.top_ideas: list[dict] = []
        self.contrarian_ideas: list[dict] = []
        self.wildcard_ideas: list[dict] = []
        self.fertility_scores: dict[str, float] = {}
        self.total_nodes: int = 0
        self.created_at: float = time.time()
        self.model_used: str = ""

    @property
    def summary(self) -> str:
        if not self.top_paths:
            return "(no paths found)"
        top = self.top_paths[0]
        titles = " -> ".join(n["title"] for n in top["nodes"])
        return f"Top path (fertility={top['score']:.1f}): {titles}"

    def to_dict(self) -> dict:
        return {
            "tree_path": str(self.tree_path),
            "seed_question": self.seed_question,
            "top_paths": self.top_paths,
            "top_ideas": self.top_ideas,
            "contrarian_ideas": self.contrarian_ideas,
            "wildcard_ideas": self.wildcard_ideas,
            "fertility_scores": self.fertility_scores,
            "total_nodes": self.total_nodes,
            "created_at": self.created_at,
            "model_used": self.model_used,
        }


class Explorer:
    """Integrates possibility exploration into the daemon cycle.

    Usage:
        explorer = Explorer(logger)
        result = explorer.explore_project(project_path, project_name)
        # result.top_paths -> ranked exploration paths
        # result.contrarian_ideas -> wild ideas the daemon wouldn't think of
    """

    # Budget: max LLM calls per day for exploration
    DEFAULT_DAILY_BUDGET = 100
    # Cooldown: don't re-explore the same project within this many seconds
    COOLDOWN_S = 3600  # 1 hour

    def __init__(
        self,
        logger: DaemonLogger,
        model: str = "ollama/qwen2.5-coder:14b",
        explore_model: str = "",  # separate model for exploration, defaults to model
        daily_budget: int = 0,  # 0 = use DEFAULT_DAILY_BUDGET
    ) -> None:
        self.logger = logger
        self.model = explore_model or model
        self.daily_budget = daily_budget or self.DEFAULT_DAILY_BUDGET
        self._calls_today = 0
        self._today_date = time.strftime("%Y-%m-%d")
        self._cooldown_file = MEMORY_DIR / "exploration_cooldowns.json"
        self._last_exploration: dict[str, float] = self._load_cooldowns()
        self._possibilities_available = self._check_possibilities_available()

    def _load_cooldowns(self) -> dict[str, float]:
        """Load exploration cooldowns from disk."""
        try:
            if self._cooldown_file.exists():
                data = json.loads(self._cooldown_file.read_text())
                return {k: float(v) for k, v in data.items()}
        except (json.JSONDecodeError, ValueError):
            pass
        return {}

    def _save_cooldowns(self) -> None:
        """Persist exploration cooldowns to disk."""
        MEMORY_DIR.mkdir(parents=True, exist_ok=True)
        self._cooldown_file.write_text(json.dumps(self._last_exploration))

    def _check_possibilities_available(self) -> bool:
        try:
            poss_path = Path.home() / "zion/projects/ai_possibilities/ai_possibilities"
            if str(poss_path) not in sys.path:
                sys.path.insert(0, str(poss_path))
            from possibilities.explorer import PossibilityExplorer
            from possibilities.models import ExplorationConfig
            return True
        except ImportError:
            return False

    def _pick_explore_model(self) -> str:
        """Use model_choice to pick the best available fast model."""
        try:
            mc_path = Path.home() / "zion/projects/model_choice"
            if str(mc_path) not in sys.path:
                sys.path.insert(0, str(mc_path))
            import model_choice
            provider = model_choice.pick(template="cheap")
            if provider:
                return provider.model
        except Exception:
            pass
        return self.model

    def _check_budget(self) -> bool:
        """Check if we have budget remaining for today."""
        today = time.strftime("%Y-%m-%d")
        if today != self._today_date:
            self._today_date = today
            self._calls_today = 0
        return self._calls_today < self.daily_budget

    def _check_cooldown(self, project_name: str) -> bool:
        """Check if cooldown has passed since last exploration of this project."""
        last = self._last_exploration.get(project_name, 0)
        if time.time() - last < self.COOLDOWN_S:
            remaining = int(self.COOLDOWN_S - (time.time() - last))
            self.logger.log(
                f"EXPLORER: cooldown for {project_name} ({remaining}s remaining)"
            )
            return False
        return True

    def explore_project(
        self,
        project_path: Path,
        project_name: str,
        seed_question: str = "",
        max_depth: int = 2,
        max_nodes: int = 40,
        branch_min: int = 3,
        branch_max: int = 5,
        strategy: str = "bfs",
    ) -> ExplorationResult | None:
        """Run a possibility exploration on a project.

        This is the pre-planning integration point.
        Called when the daemon encounters a new project with no tasks.
        """
        if not self._possibilities_available:
            self.logger.log("EXPLORER: possibilities not available")
            return None

        if not self._check_budget():
            self.logger.log("EXPLORER: daily budget exhausted")
            return None

        if not self._check_cooldown(project_name):
            return None

        if not seed_question:
            seed_question = (
                f"What should we build next in {project_name}? "
                f"What directions would maximize future optionality?"
            )

        self.logger.log(f"EXPLORER: exploring {project_name} (depth={max_depth}, nodes={max_nodes})")

        try:
            from possibilities.explorer import PossibilityExplorer
            from possibilities.models import ExplorationConfig
        except ImportError:
            self.logger.log("EXPLORER: import failed")
            return None

        config = ExplorationConfig(
            seed_question=seed_question,
            project_path=str(project_path),
            max_depth=max_depth,
            max_nodes=max_nodes,
            branch_min=branch_min,
            branch_max=branch_max,
            model=self._pick_explore_model(),
            explore_strategy=strategy,
            temperature=0.9,
        )

        try:
            explorer = PossibilityExplorer(config)
            tree = explorer.explore()
        except Exception as e:
            self.logger.log(f"EXPLORER: exploration failed: {e}")
            return None

        # Process results
        result = self._process_tree(tree, project_name)
        result.model_used = self.model

        # Save to disk
        self._save_result(result, project_name)

        # Track for budget and cooldown
        self._calls_today += max_nodes  # rough estimate: each node ~= 1 LLM call
        self._last_exploration[project_name] = time.time()
        self._save_cooldowns()

        top_fert = result.top_paths[0]['score'] if result.top_paths else 0
        self.logger.log(
            f"EXPLORER: done ({result.total_nodes} nodes, "
            f"{len(result.top_paths)} paths, "
            f"top fertility={top_fert:.1f})"
        )

        return result

    def explore_stuck(
        self,
        project_path: Path,
        project_name: str,
        stuck_reason: str,
        failed_approaches: list[str] | None = None,
    ) -> ExplorationResult | None:
        """Run a focused exploration when the daemon is stuck.

        This is the stuck-recovery integration point.
        Uses higher temperature and forces contrarian/wildcard thinking.
        Called when stuck_level >= 2.
        """
        approaches_str = ""
        if failed_approaches:
            approaches_str = (
                "\n\nApproaches that have ALREADY FAILED (do not suggest these):\n"
                + "\n".join(f"  - {a}" for a in failed_approaches[-5:])
            )

        seed_question = (
            f"We are STUCK on {project_name}. "
            f"Reason: {stuck_reason}."
            f"{approaches_str}\n\n"
            f"What completely different approaches could break the deadlock? "
            f"Think wild. Think contrarian. What would someone who has never "
            f"seen this codebase suggest?"
        )

        return self.explore_project(
            project_path=project_path,
            project_name=project_name,
            seed_question=seed_question,
            max_depth=2,  # shallow but wide
            max_nodes=30,
            branch_min=4,  # force more diverse branches
            branch_max=7,
            strategy="bfs",
        )

    def explore_milestone(
        self,
        project_path: Path,
        project_name: str,
        completed_task: str,
    ) -> ExplorationResult | None:
        """Re-explore after a milestone to check trajectory.

        This is the periodic re-exploration integration point.
        Called every N successful cycles to see if the current
        path is still optimal.
        """
        seed_question = (
            f"We just completed '{completed_task}' in {project_name}. "
            f"Given this progress, what new possibilities have opened up? "
            f"Are we still on the most fertile path, or has something "
            f"more promising emerged?"
        )

        return self.explore_project(
            project_path=project_path,
            project_name=project_name,
            seed_question=seed_question,
            max_depth=2,
            max_nodes=25,
            branch_min=3,
            branch_max=5,
            strategy="fertility_guided",  # use fertility to guide exploration
        )

    def _process_tree(self, tree: Any, project_name: str) -> ExplorationResult:
        """Process a possibility tree into an ExplorationResult."""
        result = ExplorationResult(
            tree_path=EXPLORATIONS_DIR / f"{project_name}_{int(time.time())}.json",
            seed_question=tree.description if hasattr(tree, 'description') else "",
        )

        # Count nodes
        def count(node: Any) -> int:
            n = 1
            for c in getattr(node, 'children', []):
                n += count(c)
            return n
        result.total_nodes = count(tree)

        # Extract ranked paths
        try:
            from possibilities.scorer import rank_paths
            paths = rank_paths(tree, top_n=5)
            for score, path_nodes in paths:
                result.top_paths.append({
                    "score": round(score, 1),
                    "nodes": [
                        {
                            "title": n.title,
                            "category": n.category,
                            "fertility": round(n.fertility_score, 1),
                        }
                        for n in path_nodes
                    ],
                })
        except Exception as e:
            self.logger.log(f"EXPLORER: path ranking failed: {e}")

        # Extract ideas by category
        def walk(node: Any) -> None:
            cat = getattr(node, 'category', '')
            idea = {
                "title": node.title,
                "description": getattr(node, 'description', ''),
                "category": cat,
                "enables": getattr(node, 'enables', []),
                "fertility": round(getattr(node, 'fertility_score', 0), 1),
            }
            if cat == "contrarian":
                result.contrarian_ideas.append(idea)
            elif cat == "wildcard":
                result.wildcard_ideas.append(idea)
            # Track all top-level ideas
            if getattr(node, 'depth', 0) == 1:
                result.top_ideas.append(idea)
            for c in getattr(node, 'children', []):
                walk(c)

        walk(tree)

        # Sort top ideas by fertility
        result.top_ideas.sort(key=lambda x: x["fertility"], reverse=True)

        # Build fertility scores map
        for idea in result.top_ideas:
            result.fertility_scores[idea["title"]] = idea["fertility"]

        return result

    def _save_result(self, result: ExplorationResult, project_name: str) -> None:
        """Save exploration result to DB and disk (dual-write for transition)."""
        # Primary: save to DB
        try:
            from .db import db
            project = db.get_project(project_name)
            if project:
                db.execute(
                    "INSERT INTO explorations (project_id, trigger_type, seed_question, "
                    "tree_data, top_ideas, contrarian, wildcards, node_count, depth) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        project['id'],
                        "explore",
                        result.seed_question,
                        json.dumps(result.top_paths),
                        json.dumps(result.top_ideas),
                        json.dumps(result.contrarian_ideas),
                        json.dumps(result.wildcard_ideas),
                        result.total_nodes,
                        2,
                    ),
                )
        except Exception as e:
            self.logger.log(f"EXPLORER: DB save failed: {e}")

        # Backup: save to disk
        EXPLORATIONS_DIR.mkdir(parents=True, exist_ok=True)

        # Save the JSON result
        result.tree_path.parent.mkdir(parents=True, exist_ok=True)
        result.tree_path.write_text(
            json.dumps(result.to_dict(), indent=2, default=str) + "\n"
        )

        # Also save a human-readable summary
        summary_path = EXPLORATIONS_DIR / f"{project_name}_latest.md"
        lines = [
            f"# Possibility Exploration: {project_name}",
            f"",
            f"Generated: {time.strftime('%Y-%m-%d %H:%M')}",
            f"Seed: {result.seed_question}",
            f"Nodes explored: {result.total_nodes}",
            f"Model: {result.model_used}",
            f"",
        ]

        if result.top_paths:
            lines.append("## Top Paths (by fertility)")
            for i, path in enumerate(result.top_paths[:5]):
                titles = " -> ".join(n["title"] for n in path["nodes"])
                lines.append(f"{i+1}. [{path['score']:.1f}] {titles}")
            lines.append("")

        if result.top_ideas:
            lines.append("## Top Ideas")
            for idea in result.top_ideas[:10]:
                lines.append(
                    f"- [{idea['fertility']:.1f}] **{idea['title']}** [{idea['category']}]"
                )
                lines.append(f"  {idea['description']}")
                if idea.get('enables'):
                    lines.append(f"  Enables: {', '.join(idea['enables'][:3])}")
            lines.append("")

        if result.contrarian_ideas:
            lines.append("## Contrarian Ideas")
            for idea in result.contrarian_ideas:
                lines.append(f"- **{idea['title']}**: {idea['description'][:100]}")
            lines.append("")

        if result.wildcard_ideas:
            lines.append("## Wildcard Ideas")
            for idea in result.wildcard_ideas:
                lines.append(f"- **{idea['title']}**: {idea['description'][:100]}")
            lines.append("")

        summary_path.write_text("\n".join(lines) + "\n")
        self.logger.log(f"EXPLORER: saved to {summary_path}")

    def build_exploration_context(self, project_name: str) -> str:
        """Build context from latest exploration for the brain.

        Tries DB first, falls back to file.
        """
        # Try DB first
        try:
            from .db import db
            project = db.get_project(project_name)
            if project:
                rows = db.execute(
                    "SELECT seed_question, top_ideas, contrarian, wildcards, node_count "
                    "FROM explorations WHERE project_id = %s ORDER BY created_at DESC LIMIT 1",
                    (project['id'],), fetch=True
                )
                if rows:
                    r = rows[0]
                    lines = [
                        f"## Previous Exploration Results",
                        f"Seed: {r.get('seed_question', '?')}",
                        f"Nodes explored: {r.get('node_count', '?')}",
                    ]
                    top_ideas = r.get('top_ideas', [])
                    if isinstance(top_ideas, str):
                        import json as _json
                        top_ideas = _json.loads(top_ideas)
                    if top_ideas:
                        lines.append("Top ideas:")
                        for idea in (top_ideas if isinstance(top_ideas, list) else [])[:5]:
                            lines.append(f"  - {idea.get('title', '?')} [{idea.get('fertility', '?')}]")
                    contrarian = r.get('contrarian', [])
                    if isinstance(contrarian, str):
                        contrarian = json.loads(contrarian)
                    if contrarian and isinstance(contrarian, list):
                        lines.append("Contrarian ideas:")
                        for idea in contrarian[:3]:
                            lines.append(f"  - {idea.get('title', '?')}: {idea.get('description', '')[:80]}")
                    return "\n".join(lines)
        except Exception:
            pass

        # Fallback: read from file
        summary_path = EXPLORATIONS_DIR / f"{project_name}_latest.md"
        if not summary_path.exists():
            return ""

        try:
            content = summary_path.read_text()
            # Trim to 2000 chars for brain context budget
            if len(content) > 2000:
                content = content[:2000] + "\n> (trimmed)"
            return f"## Previous Exploration Results\n{content}"
        except Exception:
            return ""

    def load_latest_result(self, project_name: str) -> ExplorationResult | None:
        """Load the latest exploration result for a project."""
        # Find the most recent JSON file for this project
        if not EXPLORATIONS_DIR.exists():
            return None

        files = sorted(EXPLORATIONS_DIR.glob(f"{project_name}_*.json"))
        if not files:
            return None

        try:
            data = json.loads(files[-1].read_text())
            result = ExplorationResult(files[-1], data.get("seed_question", ""))
            result.top_paths = data.get("top_paths", [])
            result.top_ideas = data.get("top_ideas", [])
            result.contrarian_ideas = data.get("contrarian_ideas", [])
            result.wildcard_ideas = data.get("wildcard_ideas", [])
            result.fertility_scores = data.get("fertility_scores", {})
            result.total_nodes = data.get("total_nodes", 0)
            result.created_at = data.get("created_at", 0)
            result.model_used = data.get("model_used", "")
            return result
        except Exception:
            return None
