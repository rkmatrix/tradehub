"""Static registry of the 4 project agents. Order here = render order on home page."""
from __future__ import annotations

from shell.agents.ai_trade_bot import AITradeBotAgent
from shell.agents.base import Agent
from shell.agents.market_agents import MarketAgentsAgent
from shell.agents.options_bot import OptionsBotAgent
from shell.agents.strategy_lab import StrategyLabAgent


REGISTRY: list[Agent] = [
    AITradeBotAgent(),
    MarketAgentsAgent(),
    StrategyLabAgent(),
    OptionsBotAgent(),
]


def get_agent(agent_id: str) -> Agent | None:
    for a in REGISTRY:
        if a.id == agent_id:
            return a
    return None
