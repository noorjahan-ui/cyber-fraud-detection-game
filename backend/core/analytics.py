from collections import defaultdict
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone

from .models import Level, LevelAttempt, UserProgress

User = get_user_model()


def _period_start(period):
    now = timezone.now()
    if period == "weekly":
        return now - timedelta(days=7)
    if period == "monthly":
        return now - timedelta(days=30)
    return None


def _submitted_attempts(period="all_time"):
    queryset = LevelAttempt.objects.filter(
        status=LevelAttempt.Status.SUBMITTED,
        score__isnull=False,
        submitted_at__isnull=False,
    )
    start = _period_start(period)
    if start is not None:
        queryset = queryset.filter(submitted_at__gte=start)
    return queryset


def leaderboard_rows(period="all_time", limit=None):
    attempts = _submitted_attempts(period).select_related("user")
    user_stats = defaultdict(lambda: {"total_score": 0, "attempts": 0})

    for row in attempts:
        stats = user_stats[row.user_id]
        stats["user"] = row.user
        stats["total_score"] += int(row.score or 0)
        stats["attempts"] += 1

    rows = []
    for user_id, stats in user_stats.items():
        attempts_count = stats["attempts"]
        average_score = round(stats["total_score"] / attempts_count, 2) if attempts_count else 0
        rows.append(
            {
                "user_id": user_id,
                "username": stats["user"].username,
                "total_score": stats["total_score"],
                "attempts": attempts_count,
                "average_score": average_score,
            }
        )

    rows.sort(
        key=lambda item: (
            -item["total_score"],
            -item["average_score"],
            item["username"].lower(),
        )
    )
    ranked = []
    for index, row in enumerate(rows, start=1):
        ranked.append({"rank": index, **row})

    if limit is not None:
        return ranked[:limit]
    return ranked


def user_rank_summary(user, period="all_time"):
    ranked = leaderboard_rows(period=period, limit=None)
    total_players = len(ranked)
    row = next((item for item in ranked if item["user_id"] == user.id), None)
    if not row:
        return {
            "period": period,
            "total_players": total_players,
            "rank": None,
            "percentile": None,
            "total_score": 0,
            "attempts": 0,
            "average_score": 0,
        }

    percentile = round((total_players - row["rank"]) / max(total_players, 1) * 100, 2)
    return {
        "period": period,
        "total_players": total_players,
        "rank": row["rank"],
        "percentile": percentile,
        "total_score": row["total_score"],
        "attempts": row["attempts"],
        "average_score": row["average_score"],
    }


def failed_fraud_distribution_for_user(user):
    totals = defaultdict(int)
    for row in UserProgress.objects.filter(user=user):
        for fraud_type, count in row.failed_fraud_counts.items():
            totals[str(fraud_type)] += int(count)
    return dict(sorted(totals.items(), key=lambda item: item[1], reverse=True))


def global_failed_fraud_distribution():
    totals = defaultdict(int)
    for row in UserProgress.objects.all():
        for fraud_type, count in row.failed_fraud_counts.items():
            totals[str(fraud_type)] += int(count)
    return dict(sorted(totals.items(), key=lambda item: item[1], reverse=True))


def average_score_per_level(period="all_time"):
    attempts = _submitted_attempts(period)
    totals = defaultdict(lambda: {"score_sum": 0, "attempts": 0})
    for row in attempts:
        stats = totals[row.level_id]
        stats["score_sum"] += int(row.score or 0)
        stats["attempts"] += 1

    level_map = {level.id: level for level in Level.objects.filter(id__in=totals.keys())}
    output = []
    for level_id, stats in totals.items():
        level = level_map.get(level_id)
        attempts_count = stats["attempts"]
        avg = round(stats["score_sum"] / attempts_count, 2) if attempts_count else 0
        output.append(
            {
                "level_id": level_id,
                "level_order": level.order if level else None,
                "level_title": level.title if level else f"Level {level_id}",
                "attempts": attempts_count,
                "average_score": avg,
            }
        )
    output.sort(key=lambda row: (row["level_order"] is None, row["level_order"] or 0))
    return output
