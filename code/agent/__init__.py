"""Campaign-agent orchestration and bounded evidence tools."""

from importlib import import_module

_EXPORTS = {
    "AgentToolError": ("agent.tools", "AgentToolError"),
    "CampaignAgent": ("agent.agent", "CampaignAgent"),
    "CampaignAgentError": ("agent.agent", "CampaignAgentError"),
    "CampaignAgentTools": ("agent.tools", "CampaignAgentTools"),
    "CampaignPlan": ("agent.agent", "CampaignPlan"),
    "CreativeAssetReference": ("agent.tools", "CreativeAssetReference"),
    "CreativeInspection": ("agent.tools", "CreativeInspection"),
}

__all__ = list(_EXPORTS)


def __getattr__(name: str):
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    module_name, attribute_name = _EXPORTS[name]
    module = import_module(module_name)
    value = getattr(module, attribute_name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))
