"""
flashloan_opportunity_detector.py - Generic multi-pair flash-loan opportunity detection.

This is the flash-loan twin of the callback detector, but it routes the
Uniswap leg across all configured pools for that pair. It is intentionally
separate from callback_opportunity_detector.py so the working callback flow is
not affected.
"""

from optimizer.opportunity_detector import Opportunity, OpportunityDetector

__all__ = ["FlashLoanOpportunity", "FlashLoanOpportunityDetector"]


FlashLoanOpportunity = Opportunity


class FlashLoanOpportunityDetector(OpportunityDetector):
    """Alias the generic multi-pool detector under the flash-loan namespace."""

