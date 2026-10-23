"""Matching engine placeholder for comparing user profiles against job positions."""

from __future__ import annotations

from kamudan.models import (
    JobPosition,
    MatchingStatus,
    MatchResult,
    Profile,
)


class MatchingEngine:
    """Evaluates suitability of job positions for a user profile."""

    def evaluate_position(self, profile: Profile, position: JobPosition) -> MatchResult:
        """Evaluate a single job position against a user profile."""
        # Core full implementation will be completed in Stage 4
        return MatchResult(
            status=MatchingStatus.INCELEME_GEREKLI,
            position_title=position.title,
            explanation="Eşleştirme motoru hazırlandı.",
        )
