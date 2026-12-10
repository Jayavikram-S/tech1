"""Cost calculation and pricing-source resolution service."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.integrations.agents import AgentExecutionState


@dataclass(frozen=True)
class CostAttribution:
    """Resolved cost calculation with explicit provenance."""

    cost_usd: Decimal
    cost_type: str  # simulated | reported | configured | unconfigured
    pricing_source: str
    pricing_config: dict[str, Any]


class CostCalculatorService:
    """Computes or preserves execution costs using explicit adapter reports or configured rates.

    Never invents third-party vendor prices: external providers either report cost directly
    from the adapter or use operator-supplied ``PROVIDER_PRICING_CONFIG``.
    """

    def __init__(self, provider_pricing_config: dict[str, dict[str, Any]] | None = None) -> None:
        self._pricing = provider_pricing_config or {}

    def resolve_execution_cost(
        self,
        *,
        provider: str,
        state: AgentExecutionState,
    ) -> CostAttribution:
        """Resolve cost USD and provenance metadata for an agent execution."""
        if state.cost_type == "simulated":
            return CostAttribution(
                cost_usd=state.estimated_cost,
                cost_type="simulated",
                pricing_source=state.pricing_source,
                pricing_config=dict(state.pricing_config),
            )

        if state.cost_type == "reported":
            return CostAttribution(
                cost_usd=state.estimated_cost,
                cost_type="reported",
                pricing_source=state.pricing_source,
                pricing_config=dict(state.pricing_config),
            )

        # Look up operator-configured provider or model pricing
        cfg = (
            self._pricing.get(state.token_usage.model_name)
            or self._pricing.get(provider)
            or self._pricing.get(state.framework.value)
        )
        if isinstance(cfg, dict):
            prompt_rate = Decimal(str(cfg.get("prompt_per_1k_usd", "0")))
            completion_rate = Decimal(str(cfg.get("completion_per_1k_usd", "0")))
            cost = (
                (Decimal(state.token_usage.prompt_tokens) / Decimal(1000)) * prompt_rate
                + (Decimal(state.token_usage.completion_tokens) / Decimal(1000)) * completion_rate
            ).quantize(Decimal("0.000001"))
            return CostAttribution(
                cost_usd=cost,
                cost_type="configured",
                pricing_source=str(cfg.get("pricing_source", f"provider_config:{provider}")),
                pricing_config={
                    "provider": provider,
                    "model_name": state.token_usage.model_name,
                    "prompt_per_1k_usd": str(prompt_rate),
                    "completion_per_1k_usd": str(completion_rate),
                },
            )

        return CostAttribution(
            cost_usd=state.estimated_cost,
            cost_type="unconfigured",
            pricing_source=state.pricing_source or "unconfigured_provider",
            pricing_config={},
        )
