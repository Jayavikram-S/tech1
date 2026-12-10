"""NetworkX-powered dependency graph and failure impact analysis engine."""

from dataclasses import dataclass, field
from typing import Any

import networkx as nx

from app.orchestration.dependency_manager import DependencyEdge, DependencyManager


@dataclass
class ImpactAnalysisResult:
    """Computed downstream impact and safe-continuation breakdown for a failed stage."""

    failed_stage_key: str
    direct_impacted_stages: list[str] = field(default_factory=list)
    indirect_impacted_stages: list[str] = field(default_factory=list)
    all_impacted_stages: list[str] = field(default_factory=list)
    safe_to_continue_stages: list[str] = field(default_factory=list)
    explanation: str = ""
    recovery_steps: list[str] = field(default_factory=list)


class DependencyAnalysisEngine:
    """Analyzes directed stage/agent DAGs for downstream impact, blocked work, and safe paths."""

    def __init__(self, dependency_manager: DependencyManager | None = None) -> None:
        self.dep_manager = dependency_manager or DependencyManager()

    def build_workflow_graph(
        self,
        stage_keys: list[str],
        edges: list[DependencyEdge],
    ) -> nx.DiGraph:
        """Build a validated NetworkX DiGraph for the workflow stages."""
        return self.dep_manager.build_graph(stage_keys, edges)

    def analyze_stage_failure(
        self,
        graph: nx.DiGraph,
        failed_stage_key: str,
        stage_statuses: dict[str, str],
        *,
        stage_names: dict[str, str] | None = None,
        error_message: str | None = None,
    ) -> ImpactAnalysisResult:
        """Analyze direct, indirect, blocked, and safe-to-continue stages after a failure."""
        names = stage_names or {}
        if failed_stage_key not in graph:
            return ImpactAnalysisResult(
                failed_stage_key=failed_stage_key,
                explanation=error_message or f"Stage '{failed_stage_key}' failed.",
                recovery_steps=[
                    f"Inspect error logs for {names.get(failed_stage_key, failed_stage_key)}",
                    "Resolve root cause and retry the failed stage",
                ],
            )

        direct: list[str] = []
        for succ in sorted(graph.successors(failed_stage_key)):
            edge_type = (graph.get_edge_data(failed_stage_key, succ) or {}).get(
                "dependency_type", "hard"
            )
            if edge_type != "soft":
                direct.append(succ)

        # Traverse downstream hard/approval edges only
        hard_graph = nx.DiGraph()
        hard_graph.add_nodes_from(graph.nodes)
        for u, v, data in graph.edges(data=True):
            if data.get("dependency_type", "hard") != "soft":
                hard_graph.add_edge(u, v)

        all_descendants = sorted(nx.descendants(hard_graph, failed_stage_key))
        direct_set = set(direct)
        indirect = [s for s in all_descendants if s not in direct_set]

        # Determine which stages have NO failing/blocked upstream dependency and are not completed/failed
        blocked_or_failed = {failed_stage_key, *all_descendants}
        for k, st in stage_statuses.items():
            if st in {"failed", "blocked", "cancelled"}:
                blocked_or_failed.add(k)
                if k in hard_graph:
                    blocked_or_failed.update(nx.descendants(hard_graph, k))

        safe_to_continue = sorted(
            node
            for node in graph.nodes
            if node not in blocked_or_failed
            and stage_statuses.get(node) not in {"completed", "failed", "cancelled"}
        )

        failed_label = names.get(failed_stage_key, failed_stage_key)
        explanation = (
            f"{failed_label} failed"
            + (f" ({error_message})" if error_message else "")
            + f", impacting {len(all_descendants)} downstream stage(s) "
            f"({len(direct)} direct, {len(indirect)} indirect)."
        )
        if safe_to_continue:
            safe_labels = ", ".join(names.get(k, k) for k in safe_to_continue)
            explanation += f" Independent stage(s) safe to continue: {safe_labels}."

        recovery_steps = [
            f"Inspect error logs and stack trace for {failed_label}",
            f"Resolve underlying issue and retry {failed_label}",
            "Validate output artifacts and clear blocked downstream stages",
            "Resume workflow execution across dependent stages",
        ]

        return ImpactAnalysisResult(
            failed_stage_key=failed_stage_key,
            direct_impacted_stages=direct,
            indirect_impacted_stages=indirect,
            all_impacted_stages=all_descendants,
            safe_to_continue_stages=safe_to_continue,
            explanation=explanation,
            recovery_steps=recovery_steps,
        )

    def get_critical_path(self, graph: nx.DiGraph) -> list[str]:
        """Return longest dependency chain in the DAG when non-empty."""
        if graph.number_of_nodes() == 0:
            return []
        return list(nx.dag_longest_path(graph))

    def summarize_graph(
        self,
        graph: nx.DiGraph,
        stage_info: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Produce node/edge/layer/critical-path summary for API visualization."""
        layers = self.dep_manager.get_execution_layers(graph)
        critical_path = self.get_critical_path(graph)
        statuses = {k: str(v.get("status", "pending")) for k, v in stage_info.items()}
        blocked = sorted(
            {k for k, st in statuses.items() if st == "blocked"}
            | self.dep_manager.compute_blocked_stages(graph, statuses)
        )
        nodes = [
            {
                "stage_key": key,
                **(stage_info.get(key) or {}),
                "upstream_dependencies": sorted(graph.predecessors(key)),
                "downstream_dependents": sorted(graph.successors(key)),
                "is_blocked": key in blocked,
                "on_critical_path": key in critical_path,
            }
            for key in graph.nodes
        ]
        edges = [
            {
                "source_stage_key": u,
                "target_stage_key": v,
                "dependency_type": data.get("dependency_type", "hard"),
                "condition": data.get("condition"),
            }
            for u, v, data in graph.edges(data=True)
        ]
        return {
            "nodes": nodes,
            "edges": edges,
            "execution_layers": layers,
            "blocked_stages": blocked,
            "critical_path": critical_path,
            "is_acyclic": nx.is_directed_acyclic_graph(graph),
        }
