"""Test cases for content_processing module."""

import pytest

from cc_content_classification.content_processing import partial_ratio_with_min_length


class TestPartialRatioWithMinLength:
    """Tests for partial_ratio_with_min_length function."""

    @pytest.fixture
    def category(self) -> str:
        """Category to match against."""
        return "lesson plan"

    @pytest.fixture
    def high_scoring_targets(self) -> list[str]:
        """Targets that should score above 90."""
        return [
            "these are some lesson plans and they are great",
            "even more erally good lessonplans yes",
            "lesson plans",
        ]

    @pytest.fixture
    def low_scoring_targets(self) -> list[str]:
        """Targets that should score below 90."""
        return [
            "l",
            "plan",
        ]

    def test_long_text_with_match_scores_high(
        self, category: str, high_scoring_targets: list[str]
    ):
        """Test that long texts containing category score above 90."""
        for target in high_scoring_targets:
            score = partial_ratio_with_min_length(category, target)
            assert score > 90, f"Expected '{target}' to score > 90, got {score}"

    def test_short_text_scores_low(self, category: str, low_scoring_targets: list[str]):
        """Test that short texts score below 90 due to length penalty."""
        for target in low_scoring_targets:
            score = partial_ratio_with_min_length(category, target)
            assert score < 90, f"Expected '{target}' to score < 90, got {score}"

    def test_exact_match_scores_100(self):
        """Test that exact match scores 100."""
        score = partial_ratio_with_min_length("lesson plan", "lesson plan")
        assert score == 100.0

    def test_case_insensitive(self, category: str):
        """Test that matching is case insensitive."""
        score_lower = partial_ratio_with_min_length(category, "lesson plan")
        score_upper = partial_ratio_with_min_length(category, "LESSON PLAN")
        score_mixed = partial_ratio_with_min_length(category, "Lesson Plan")

        assert score_lower == score_upper == score_mixed == 100.0

    def test_empty_text_scores_zero(self, category: str):
        """Test that empty text scores zero."""
        score = partial_ratio_with_min_length(category, "")
        assert score == 0.0

    def test_single_char_heavily_penalized(self, category: str):
        """Test that single character text is heavily penalized."""
        # "l" is 1 char, "lesson plan" is 11 chars
        # Even if partial_ratio gives 100, len_ratio = 1/11 ≈ 0.09
        score = partial_ratio_with_min_length(category, "l")
        assert score < 10, f"Expected score < 10 for single char, got {score}"

    def test_partial_word_penalized(self, category: str):
        """Test that partial word match with short text is penalized."""
        # "plan" is 4 chars, "lesson plan" is 11 chars
        # len_ratio = 4/11 ≈ 0.36
        score = partial_ratio_with_min_length(category, "plan")
        assert score < 50, f"Expected score < 50 for 'plan', got {score}"

    def test_longer_text_not_penalized(self, category: str):
        """Test that text longer than category is not penalized."""
        long_text = "this is a very long lesson plan document with extra words"
        score = partial_ratio_with_min_length(category, long_text)
        # Should have len_ratio = 1.0 (capped), only raw score matters
        assert score > 90
