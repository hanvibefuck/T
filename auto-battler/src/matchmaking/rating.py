"""
Rating System (ELO/MMR)
========================
Glicko-2 inspired rating system for matchmaking.

Features:
- MMR with confidence (rating deviation)
- Placement matches with higher volatility
- Decay for inactivity
- Placement-based gains (1st place gains most, 8th loses most)

Rating components:
- MMR: Core skill rating (starts at 1200)
- RD: Rating Deviation (uncertainty, starts high)
- Volatility: How much a player's rating tends to fluctuate

In auto-battlers, placement matters:
- 1st: big gain
- 2nd-4th: small gain
- 5th-6th: small loss
- 7th-8th: big loss
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from enum import Enum, auto
import math
import time
import logging

logger = logging.getLogger(__name__)


# ============================================================
# CONSTANTS
# ============================================================

DEFAULT_MMR = 1200
DEFAULT_RD = 350  # High uncertainty for new players
MIN_RD = 50
MAX_RD = 500
DEFAULT_VOLATILITY = 0.06
K_FACTOR_BASE = 32
PLACEMENT_MATCHES = 5

# Rank thresholds
RANK_THRESHOLDS = {
    "Iron": 0,
    "Bronze": 800,
    "Silver": 1000,
    "Gold": 1200,
    "Platinum": 1400,
    "Diamond": 1600,
    "Master": 1800,
    "Grandmaster": 2000,
    "Challenger": 2200,
}

# Placement multipliers (1st = index 0, 8th = index 7)
# Positive = gain, Negative = loss
PLACEMENT_MULTIPLIERS = [
    1.0,    # 1st place
    0.7,    # 2nd
    0.4,    # 3rd
    0.15,   # 4th
    -0.15,  # 5th
    -0.4,   # 6th
    -0.7,   # 7th
    -1.0,   # 8th place
]


# ============================================================
# DATA STRUCTURES
# ============================================================

class Rank(Enum):
    IRON = auto()
    BRONZE = auto()
    SILVER = auto()
    GOLD = auto()
    PLATINUM = auto()
    DIAMOND = auto()
    MASTER = auto()
    GRANDMASTER = auto()
    CHALLENGER = auto()


@dataclass
class PlayerRating:
    """Complete rating profile for a player."""
    player_id: str
    mmr: float = DEFAULT_MMR
    rd: float = DEFAULT_RD  # Rating deviation (uncertainty)
    volatility: float = DEFAULT_VOLATILITY
    
    # Match history
    games_played: int = 0
    wins: int = 0  # 1st place finishes
    top4: int = 0  # Top 4 finishes
    
    # Tracking
    peak_mmr: float = DEFAULT_MMR
    last_game_time: float = 0.0
    placement_games_remaining: int = PLACEMENT_MATCHES
    
    # LP system (cosmetic, for ranked display)
    lp: int = 0  # League Points within current rank
    
    @property
    def is_in_placements(self) -> bool:
        return self.placement_games_remaining > 0
    
    @property
    def rank(self) -> str:
        """Get rank name based on MMR."""
        current_rank = "Iron"
        for rank_name, threshold in RANK_THRESHOLDS.items():
            if self.mmr >= threshold:
                current_rank = rank_name
        return current_rank
    
    @property
    def rank_division(self) -> int:
        """Get division within rank (1-4, 1 is highest)."""
        rank_name = self.rank
        threshold = RANK_THRESHOLDS.get(rank_name, 0)
        next_thresholds = sorted([v for v in RANK_THRESHOLDS.values() if v > threshold])
        if not next_thresholds:
            return 1
        next_threshold = next_thresholds[0]
        range_size = next_threshold - threshold
        progress = self.mmr - threshold
        division = 4 - int((progress / range_size) * 4)
        return max(1, min(4, division))
    
    @property
    def display_rank(self) -> str:
        """Human-readable rank string."""
        if self.is_in_placements:
            return f"Placement ({PLACEMENT_MATCHES - self.placement_games_remaining}/{PLACEMENT_MATCHES})"
        return f"{self.rank} {self.rank_division}"
    
    def serialize(self) -> Dict:
        return {
            "player_id": self.player_id,
            "mmr": round(self.mmr, 1),
            "rd": round(self.rd, 1),
            "rank": self.rank,
            "division": self.rank_division,
            "display_rank": self.display_rank,
            "games_played": self.games_played,
            "wins": self.wins,
            "top4": self.top4,
            "peak_mmr": round(self.peak_mmr, 1),
            "lp": self.lp,
        }


@dataclass
class MatchResult:
    """Result of a completed game for rating purposes."""
    player_id: str
    placement: int  # 1-8
    lobby_avg_mmr: float
    player_mmr: float  # MMR at game start


# ============================================================
# RATING SYSTEM
# ============================================================

class RatingSystem:
    """
    Manages player ratings and MMR calculations.
    
    Uses a simplified Glicko-2 approach:
    - Higher RD = less certain about skill = bigger rating changes
    - RD increases over time (decay)
    - Volatility adapts to how consistent a player is
    """

    def __init__(self):
        self._ratings: Dict[str, PlayerRating] = {}

    def get_or_create(self, player_id: str) -> PlayerRating:
        """Get existing rating or create new one."""
        if player_id not in self._ratings:
            self._ratings[player_id] = PlayerRating(player_id=player_id)
        return self._ratings[player_id]

    def get_rating(self, player_id: str) -> Optional[PlayerRating]:
        """Get player rating if exists."""
        return self._ratings.get(player_id)

    def get_mmr(self, player_id: str) -> float:
        """Get player's current MMR."""
        rating = self._ratings.get(player_id)
        return rating.mmr if rating else DEFAULT_MMR

    # --- Rating Updates ---

    def process_game_results(self, results: List[MatchResult]) -> Dict[str, float]:
        """
        Process results from a completed game.
        
        Args:
            results: List of MatchResult for each player
            
        Returns:
            Dict of player_id -> mmr_change
        """
        changes = {}
        
        for result in results:
            rating = self.get_or_create(result.player_id)
            mmr_change = self._calculate_mmr_change(rating, result)
            
            # Apply change
            rating.mmr += mmr_change
            rating.mmr = max(0, rating.mmr)  # Floor at 0
            
            # Update peak
            if rating.mmr > rating.peak_mmr:
                rating.peak_mmr = rating.mmr
            
            # Update stats
            rating.games_played += 1
            if result.placement == 1:
                rating.wins += 1
            if result.placement <= 4:
                rating.top4 += 1
            
            # Reduce RD (more certain after playing)
            rating.rd = max(MIN_RD, rating.rd * 0.9)
            
            # Placement games
            if rating.placement_games_remaining > 0:
                rating.placement_games_remaining -= 1
            
            rating.last_game_time = time.time()
            changes[result.player_id] = mmr_change
        
        return changes

    def _calculate_mmr_change(self, rating: PlayerRating, result: MatchResult) -> float:
        """
        Calculate MMR change for a single player.
        
        Factors:
        1. Placement (1st gains, 8th loses)
        2. Lobby strength (beating higher MMR = more gain)
        3. RD (uncertain players change more)
        4. Placement bonus (larger changes during placements)
        """
        # Base change from placement
        placement_idx = result.placement - 1  # 0-indexed
        if placement_idx >= len(PLACEMENT_MULTIPLIERS):
            placement_idx = len(PLACEMENT_MULTIPLIERS) - 1
        
        placement_factor = PLACEMENT_MULTIPLIERS[placement_idx]
        
        # K-factor (how much rating changes)
        k = K_FACTOR_BASE
        
        # Higher K during placements
        if rating.is_in_placements:
            k *= 2.0
        
        # RD factor (higher uncertainty = bigger changes)
        rd_factor = rating.rd / DEFAULT_RD  # 1.0 for new, lower for established
        k *= max(0.5, rd_factor)
        
        # Lobby strength factor
        mmr_diff = result.lobby_avg_mmr - rating.mmr
        # If lobby is stronger, gains are larger and losses smaller
        strength_factor = 1.0 + (mmr_diff / 400.0) * 0.2
        strength_factor = max(0.5, min(1.5, strength_factor))
        
        if placement_factor > 0:
            # Gaining: boost for beating stronger lobby
            mmr_change = k * placement_factor * strength_factor
        else:
            # Losing: reduce loss for losing to stronger lobby
            mmr_change = k * placement_factor * (2.0 - strength_factor)
        
        return mmr_change

    # --- Decay ---

    def apply_decay(self, player_id: str, days_inactive: int) -> float:
        """
        Apply rating decay for inactivity.
        RD increases (less certain) rather than MMR dropping directly.
        """
        rating = self._ratings.get(player_id)
        if not rating:
            return 0.0
        
        # Increase RD by 10 per inactive day (up to max)
        rd_increase = min(days_inactive * 10, MAX_RD - rating.rd)
        rating.rd = min(MAX_RD, rating.rd + rd_increase)
        
        # Small MMR decay for very long inactivity (>30 days)
        mmr_loss = 0.0
        if days_inactive > 30 and rating.mmr > DEFAULT_MMR:
            mmr_loss = min(5.0 * (days_inactive - 30), rating.mmr - DEFAULT_MMR)
            rating.mmr -= mmr_loss
        
        return mmr_loss

    # --- Matchmaking Queries ---

    def find_match_candidates(self, player_id: str, 
                              all_queued: List[str],
                              max_mmr_diff: float = 200) -> List[str]:
        """
        Find suitable opponents for a player based on MMR proximity.
        
        Args:
            player_id: Player looking for match
            all_queued: All players in queue
            max_mmr_diff: Maximum MMR difference allowed
            
        Returns:
            List of player_ids within MMR range, sorted by closest
        """
        player_mmr = self.get_mmr(player_id)
        
        candidates = []
        for pid in all_queued:
            if pid == player_id:
                continue
            candidate_mmr = self.get_mmr(pid)
            diff = abs(candidate_mmr - player_mmr)
            if diff <= max_mmr_diff:
                candidates.append((pid, diff))
        
        # Sort by closest MMR
        candidates.sort(key=lambda x: x[1])
        return [pid for pid, _ in candidates]

    def get_lobby_avg_mmr(self, player_ids: List[str]) -> float:
        """Calculate average MMR of a lobby."""
        if not player_ids:
            return DEFAULT_MMR
        total = sum(self.get_mmr(pid) for pid in player_ids)
        return total / len(player_ids)

    # --- Leaderboard ---

    def get_leaderboard(self, top_n: int = 100) -> List[PlayerRating]:
        """Get top players by MMR."""
        all_ratings = list(self._ratings.values())
        all_ratings.sort(key=lambda r: -r.mmr)
        return all_ratings[:top_n]

    def serialize(self) -> Dict:
        return {
            pid: rating.serialize() for pid, rating in self._ratings.items()
        }
