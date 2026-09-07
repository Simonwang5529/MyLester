from v3.agents.investment.allocation import AllocationService
from v3.agents.investment.agent_advice_ledger import AgentAdviceLedger
from v3.agents.investment.calculator import (
    calculate_hypothetical,
    calculate_trade_pnl,
    project_future_value,
    project_to_goal,
)
from v3.agents.investment.daily_brief import DailyBriefService
from v3.agents.investment.experience_replay import ExperienceReplayService
from v3.agents.investment.entry_timing import EntryTimingService
from v3.agents.investment.gem_backtest import GemBacktestService
from v3.agents.investment.live_signal_journal import LiveSignalJournalService
from v3.agents.investment.optimization import OptimizationService
from v3.agents.investment.portfolio import PortfolioService
from v3.agents.investment.prices import PriceService
from v3.agents.investment.regime_router import RegimeRouterService
from v3.agents.investment.report import ReportService
from v3.agents.investment.research import ResearchService
from v3.agents.investment.signal_backtest import SignalBacktestService
from v3.agents.investment.tax import (
    calculate_capital_gains_tax,
    calculate_dividend_tax,
    generate_nra_tax_summary,
)
from v3.agents.investment.validation_service import ValidationService
from v3.agents.investment.verification import VerificationService

__all__ = [
    "AllocationService",
    "AgentAdviceLedger",
    "DailyBriefService",
    "ExperienceReplayService",
    "EntryTimingService",
    "GemBacktestService",
    "LiveSignalJournalService",
    "OptimizationService",
    "PortfolioService",
    "PriceService",
    "RegimeRouterService",
    "ReportService",
    "ResearchService",
    "SignalBacktestService",
    "ValidationService",
    "VerificationService",
    "calculate_capital_gains_tax",
    "calculate_dividend_tax",
    "calculate_hypothetical",
    "calculate_trade_pnl",
    "generate_nra_tax_summary",
    "project_to_goal",
    "project_future_value",
]
