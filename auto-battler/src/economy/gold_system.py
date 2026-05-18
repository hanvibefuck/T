"""
Gold & Income System
====================
Handles all gold generation, spending, and economy rules.

Income sources (per round):
- Base income: 5g
- Interest: +1g per 10g saved (max 5g)
- Win streak: +1/+1/+2/+3 for 2/3/4/5+ wins
- Loss streak: +1/+1/+2/+3 for 2/3/4/5+ losses
- PvE rounds: bonus gold drops

Spending:
- Buy unit: 1-5g based on tier
- Refresh shop: 2g
- Buy XP: 4g for 4 XP
- Sell unit: refund based on cost/star level
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional
import logging

logger = logging.getLogger(__name__)


# ============================================================
# CONSTANTS
# ============================================================

# Interest: 1g per 10g, capped at 5g interest
INTEREST_RATE = 10  # Gold per 1 interest
MAX_INTEREST = 5

# Streak bonuses
WIN_STREAK_BONUS = {0: 0, 1: 0, 2: 1, 3: 1, 4: 2, 5: 3}  # streak_count -> bonus
LOSS_STREAK_BONUS = {0: 0, 1: 0, 2: 1, 3: 1, 4: 2, 5: 3}

# Base income per round
BASE_INCOME = 5

# Starting gold
STARTING_GOLD = 0

# Max gold (visual cap, can exceed in some cases)
MAX_GOLD = 999

# Unit cost by tier
UNIT_COST_BY_TIER = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5}

# Sell value: cost * multiplier per star level
SELL_MULTIPLIER = {1: 1, 2: 3, 3: 9}  # 1-star: cost, 2-star: 3x, 3-star: 9x

# XP purchase
XP_COST = 4
XP_AMOUNT = 4

# Refresh cost
REFRESH_COST = 2


# ============================================================
# INCOME BREAKDOWN
# ============================================================

@dataclass
class IncomeBreakdown:
    """Breakdown of gold income for a round."""
    base: int = BASE_INCOME
    interest: int = 0
    streak_bonus: int = 0
    first_blood: int = 0  # Bonus for first kill
    pve_drops: int = 0
    other: int = 0

    @property
    def total(self) -> int:
        return self.base + self.interest + self.streak_bonus + self.first_blood + self.pve_drops + self.other

    def serialize(self) -> Dict:
        return {
            "base": self.base,
            "interest": self.interest,
            "streak": self.streak_bonus,
            "pve": self.pve_drops,
            "total": self.total,
        }


# ============================================================
# GOLD SYSTEM
# ============================================================

class GoldSystem:
    """
    Manages gold economy for all players in a game.
    
    Called at the start of each planning phase to distribute income.
    Validates all gold spending operations.
    """

    def __init__(self):
        # Player gold tracking
        self._gold: Dict[str, int] = {}
        # Streak tracking
        self._win_streaks: Dict[str, int] = {}
        self._loss_streaks: Dict[str, int] = {}
        # Transaction log (for debugging/replay)
        self._transactions: List[Dict] = []

    def initialize_player(self, player_id: str, starting_gold: int = STARTING_GOLD):
        """Set up economy tracking for a player."""
        self._gold[player_id] = starting_gold
        self._win_streaks[player_id] = 0
        self._loss_streaks[player_id] = 0

    def get_gold(self, player_id: str) -> int:
        """Get current gold for a player."""
        return self._gold.get(player_id, 0)

    def set_gold(self, player_id: str, amount: int):
        """Directly set gold (for loading state, cheats, etc.)."""
        self._gold[player_id] = max(0, min(MAX_GOLD, amount))

    # --- Income ---

    def calculate_income(self, player_id: str) -> IncomeBreakdown:
        """Calculate income breakdown for a player."""
        gold = self._gold.get(player_id, 0)
        
        breakdown = IncomeBreakdown(
            base=BASE_INCOME,
            interest=self._calculate_interest(gold),
            streak_bonus=self._calculate_streak_bonus(player_id),
        )
        
        return breakdown

    def distribute_income(self, player_id: str) -> IncomeBreakdown:
        """Calculate and distribute income to a player. Returns breakdown."""
        breakdown = self.calculate_income(player_id)
        self._add_gold(player_id, breakdown.total, "income")
        return breakdown

    def _calculate_interest(self, current_gold: int) -> int:
        """Calculate interest based on current gold."""
        interest = current_gold // INTEREST_RATE
        return min(interest, MAX_INTEREST)

    def _calculate_streak_bonus(self, player_id: str) -> int:
        """Calculate streak bonus for a player."""
        win_streak = self._win_streaks.get(player_id, 0)
        loss_streak = self._loss_streaks.get(player_id, 0)
        
        if win_streak > 0:
            # Cap lookup at 5
            key = min(win_streak, 5)
            return WIN_STREAK_BONUS.get(key, 3)
        elif loss_streak > 0:
            key = min(loss_streak, 5)
            return LOSS_STREAK_BONUS.get(key, 3)
        
        return 0

    # --- Streak Tracking ---

    def record_win(self, player_id: str):
        """Record a combat win."""
        self._win_streaks[player_id] = self._win_streaks.get(player_id, 0) + 1
        self._loss_streaks[player_id] = 0

    def record_loss(self, player_id: str):
        """Record a combat loss."""
        self._loss_streaks[player_id] = self._loss_streaks.get(player_id, 0) + 1
        self._win_streaks[player_id] = 0

    def get_win_streak(self, player_id: str) -> int:
        return self._win_streaks.get(player_id, 0)

    def get_loss_streak(self, player_id: str) -> int:
        return self._loss_streaks.get(player_id, 0)

    # --- Spending ---

    def can_afford(self, player_id: str, cost: int) -> bool:
        """Check if player can afford a purchase."""
        return self._gold.get(player_id, 0) >= cost

    def spend_gold(self, player_id: str, amount: int, reason: str = "") -> bool:
        """Attempt to spend gold. Returns True if successful."""
        if not self.can_afford(player_id, amount):
            return False
        self._gold[player_id] -= amount
        self._log_transaction(player_id, -amount, reason)
        return True

    def add_gold(self, player_id: str, amount: int, reason: str = ""):
        """Add gold to a player."""
        self._add_gold(player_id, amount, reason)

    def buy_xp(self, player_id: str) -> bool:
        """Buy XP for gold. Returns True if successful."""
        return self.spend_gold(player_id, XP_COST, "buy_xp")

    def refresh_shop(self, player_id: str) -> bool:
        """Pay to refresh shop. Returns True if successful."""
        return self.spend_gold(player_id, REFRESH_COST, "refresh_shop")

    def buy_unit(self, player_id: str, tier: int) -> bool:
        """Buy a unit from shop. Returns True if successful."""
        cost = UNIT_COST_BY_TIER.get(tier, 1)
        return self.spend_gold(player_id, cost, f"buy_unit_tier{tier}")

    def sell_unit(self, player_id: str, tier: int, star_level: int) -> int:
        """Sell a unit. Returns gold gained."""
        base_cost = UNIT_COST_BY_TIER.get(tier, 1)
        multiplier = SELL_MULTIPLIER.get(star_level, 1)
        sell_value = base_cost * multiplier
        self._add_gold(player_id, sell_value, f"sell_unit_tier{tier}_star{star_level}")
        return sell_value

    # --- Internal ---

    def _add_gold(self, player_id: str, amount: int, reason: str):
        """Internal gold addition."""
        if player_id not in self._gold:
            self._gold[player_id] = 0
        self._gold[player_id] = min(MAX_GOLD, self._gold[player_id] + amount)
        self._log_transaction(player_id, amount, reason)

    def _log_transaction(self, player_id: str, amount: int, reason: str):
        """Log a transaction for debugging."""
        self._transactions.append({
            "player_id": player_id,
            "amount": amount,
            "reason": reason,
            "balance": self._gold.get(player_id, 0),
        })

    # --- Serialization ---

    def serialize_player(self, player_id: str) -> Dict:
        return {
            "gold": self._gold.get(player_id, 0),
            "win_streak": self._win_streaks.get(player_id, 0),
            "loss_streak": self._loss_streaks.get(player_id, 0),
        }
