from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.template.response import TemplateResponse
from django.urls import path

from .analytics import average_score_per_level, global_failed_fraud_distribution, leaderboard_rows
from .models import (
    AuditLog,
    AwarenessPrediction,
    Badge,
    Leaderboard,
    Level,
    LevelAttempt,
    Question,
    User,
    UserBadge,
    UserProgress,
    WifiAssessment,
)


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    fieldsets = DjangoUserAdmin.fieldsets + (
        ("Project Fields", {"fields": ("role", "institution")}),
    )


@admin.register(Level)
class LevelAdmin(admin.ModelAdmin):
    list_display = ("order", "title", "question_count", "pass_score", "is_active")
    list_filter = ("is_active",)
    search_fields = ("title",)


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ("id", "level", "fraud_type", "difficulty", "is_active")
    list_filter = ("level", "fraud_type", "is_active")
    search_fields = ("prompt",)


@admin.register(UserProgress)
class UserProgressAdmin(admin.ModelAdmin):
    list_display = ("user", "level", "attempts", "best_score", "completed", "unlocked")
    list_filter = ("completed", "unlocked", "level")


@admin.register(LevelAttempt)
class LevelAttemptAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "level", "difficulty", "status", "score", "created_at", "submitted_at")
    list_filter = ("difficulty", "status", "level")


@admin.register(Badge)
class BadgeAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "min_score", "min_completed_levels")


@admin.register(UserBadge)
class UserBadgeAdmin(admin.ModelAdmin):
    list_display = ("user", "badge", "awarded_at")


@admin.register(Leaderboard)
class LeaderboardAdmin(admin.ModelAdmin):
    list_display = ("user", "period", "total_score", "rank", "updated_at")
    list_filter = ("period",)


@admin.register(WifiAssessment)
class WifiAssessmentAdmin(admin.ModelAdmin):
    list_display = ("user", "ssid", "security_type", "risk_level", "confidence_score", "created_at")
    list_filter = ("security_type", "risk_level", "is_public", "is_hidden")
    search_fields = ("ssid", "user__username")


@admin.register(AwarenessPrediction)
class AwarenessPredictionAdmin(admin.ModelAdmin):
    list_display = ("user", "predicted_level", "confidence_score", "created_at")
    list_filter = ("predicted_level",)


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("actor", "action", "entity_type", "entity_id", "created_at")
    list_filter = ("action", "entity_type")
    search_fields = ("entity_type", "entity_id", "actor__username")


def analytics_dashboard_view(request):
    period = request.GET.get("period", "all_time")
    context = {
        **admin.site.each_context(request),
        "title": "Cyber Fraud Analytics Dashboard",
        "period": period,
        "top_players": leaderboard_rows(period=period, limit=10),
        "level_averages": average_score_per_level(period=period),
        "failed_distribution": global_failed_fraud_distribution(),
    }
    return TemplateResponse(request, "admin/core/analytics_dashboard.html", context)


_original_get_urls = admin.site.get_urls


def _custom_admin_urls():
    custom_urls = [
        path(
            "core/analytics-dashboard/",
            admin.site.admin_view(analytics_dashboard_view),
            name="core-analytics-dashboard",
        ),
    ]
    return custom_urls + _original_get_urls()


admin.site.get_urls = _custom_admin_urls
