from __future__ import annotations

from enum import StrEnum

from common.config.models import ScenarioConfig


class TelehealthScenarioKind(StrEnum):
    """Scenario kinds the telehealth project understands (CO-3, PLAN §6.T.3)."""

    demand_surge = "demand_surge"
    provider_shortage = "provider_shortage"
    provider_onboarding_wave = "provider_onboarding_wave"
    payer_contract_change = "payer_contract_change"
    license_lapse = "license_lapse"
    routing_policy_change = "routing_policy_change"
    denial_rule_change = "denial_rule_change"
    eligibility_api_outage = "eligibility_api_outage"
    marketing_campaign = "marketing_campaign"


class TelehealthScenarioConfig(ScenarioConfig):
    """Telehealth scenario with a validated ``kind`` (unknown kinds raise)."""

    kind: TelehealthScenarioKind
