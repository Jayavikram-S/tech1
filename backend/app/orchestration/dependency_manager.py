"""NetworkX-powered dependency graph manager for multi-agent workflow stages."""

from dataclasses import dataclass

import networkx as nx

from app.core.exceptions import ValidationError


@dataclass(frozen=True)
class DependencyEdge:
    """Directed dependency from an upstream source stage to a downstream target stage."""

    source_stage_key: str
    target_stage_key: str
    dependency_type: str = "hard"
    condition: str | None = None


class DependencyManager:
    """Builds, validates, and queries directed acyclic graphs (DAGs) of workflow stages."""

    def build_graph(
        self,
        stage_keys: list[str],
        edges: list[DependencyEdge],
    ) -> nx.DiGraph:
        """Construct and validate an acyclic NetworkX DiGraph for the workflow stages."""
        graph = nx.DiGraph()
        known = set(stage_keys)
        for key in stage_keys:
            graph.add_node(key)

        for edge in edges:
            if edge.source_stage_key not in known:
                raise ValidationError(
                    f"Unknown source stage '{edge.source_stage_key}' in dependency edge.",
                    details={"source_stage_key": edge.source_stage_key},
                )
            if edge.target_stage_key not in known:
                raise ValidationError(
                    f"Unknown target stage '{edge.target_stage_key}' in dependency edge.",
                    details={"target_stage_key": edge.target_stage_key},
                )
            if edge.source_stage_key == edge.target_stage_key:
                raise ValidationError(
                    f"Stage '{edge.source_stage_key}' cannot depend on itself.",
                    details={"stage_key": edge.source_stage_key},
                )
            graph.add_edge(
                edge.source_stage_key,
                edge.target_stage_key,
                dependency_type=edge.dependency_type,
                condition=edge.condition,
            )

        if not nx.is_directed_acyclic_graph(graph):
            cycle = nx.find_cycle(graph, orientation="original")
            cycle_path = " -> ".join(f"{u}->{v}" for u, v, _ in cycle)
            raise ValidationError(
                f"Circular stage dependency detected: {cycle_path}",
                details={"cycle": [[u, v] for u, v, _ in cycle]},
            )
        return graph

    def get_execution_layers(self, graph: nx.DiGraph) -> list[list[str]]:
        """Return topological generations (each inner list can execute in parallel)."""
        return [sorted(layer) for layer in nx.topological_generations(graph)]

    def get_prerequisites(self, graph: nx.DiGraph, stage_key: str) -> list[str]:
        """Return direct upstream prerequisite stage keys for a stage."""
        if stage_key not in graph:
            return []
        return sorted(graph.predecessors(stage_key))

    def get_unmet_prerequisites(
        self,
        graph: nx.DiGraph,
        stage_key: str,
        stage_statuses: dict[str, str],
    ) -> list[str]:
        """Return prerequisite stage keys that are not yet completed."""
        unmet: list[str] = []
        for prereq in self.get_prerequisites(graph, stage_key):
            edge_data = graph.get_edge_data(prereq, stage_key) or {}
            dep_type = edge_data.get("dependency_type", "hard")
            if dep_type == "soft":
                # Soft dependencies only block while upstream is still pending/running
                if stage_statuses.get(prereq) in {"pending", "queued", "running"}:
                    unmet.append(prereq)
            else:
                if stage_statuses.get(prereq) != "completed":
                    unmet.append(prereq)
        return unmet

    def get_downstream_dependents(self, graph: nx.DiGraph, stage_key: str) -> list[str]:
        """Return all direct and transitive downstream stage keys depending on `stage_key`."""
        if stage_key not in graph:
            return []
        return sorted(nx.descendants(graph, stage_key))

    def compute_blocked_stages(
        self,
        graph: nx.DiGraph,
        stage_statuses: dict[str, str],
    ) -> set[str]:
        """Identify stages blocked by a failed, blocked, or cancelled upstream prerequisite."""
        blocked: set[str] = set()
        for key, status in stage_statuses.items():
            if status in {"failed", "cancelled"}:
                for downstream in self.get_downstream_dependents(graph, key):
                    edge_path_blocked = True
                    # Direct hard/approval edges propagate block cleanly
                    for prereq in graph.predecessors(downstream):
                        edge_type = (graph.get_edge_data(prereq, downstream) or {}).get(
                            "dependency_type", "hard"
                        )
                        if edge_type == "soft" and prereq == key:
                            edge_path_blocked = False
                    if edge_path_blocked and stage_statuses.get(downstream) not in {
                        "completed",
                        "failed",
                        "cancelled",
                    }:
                        blocked.add(downstream)
        return blocked

    def get_ready_stages(
        self,
        graph: nx.DiGraph,
        stage_statuses: dict[str, str],
    ) -> list[str]:
        """Return pending/queued/blocked-eligible stages whose prerequisites are satisfied."""
        blocked = self.compute_blocked_stages(graph, stage_statuses)
        ready: list[str] = []
        for stage_key in graph.nodes:
            status = stage_statuses.get(stage_key, "pending")
            if status not in {"pending", "queued"}:
                continue
            if stage_key in blocked:
                continue
            if not self.get_unmet_prerequisites(graph, stage_key, stage_statuses):
                ready.append(stage_key)
        return sorted(ready)
