from .models import Question


_DIFFICULTY_ORDER = [
    Question.Difficulty.EASY,
    Question.Difficulty.MEDIUM,
    Question.Difficulty.HARD,
]


def _shift_difficulty(current, shift):
    index = _DIFFICULTY_ORDER.index(current)
    next_index = min(max(index + shift, 0), len(_DIFFICULTY_ORDER) - 1)
    return _DIFFICULTY_ORDER[next_index]


def recommend_difficulty(current_difficulty, accuracy, avg_response_time_ms, weak_categories=None):
    weak_categories = weak_categories or []
    reasons = []
    shift = 0

    if accuracy >= 85.0 and avg_response_time_ms <= 8000:
        shift = 1
        reasons.append("High accuracy with fast response time.")
    elif accuracy < 50.0 or avg_response_time_ms > 20000:
        shift = -1
        reasons.append("Low accuracy or slow response time.")
    else:
        reasons.append("Stable performance; maintain current difficulty.")

    if weak_categories:
        reasons.append("Target weak categories with focused explanations.")

    next_difficulty = _shift_difficulty(current_difficulty, shift)
    return {
        "recommended_difficulty": next_difficulty,
        "reasons": reasons,
        "target_categories": weak_categories,
    }
