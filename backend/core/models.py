from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    ROLE_CHOICES = (
        ("student", "Student"),
        ("admin", "Admin"),
    )

    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default="student")
    institution = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class FraudType(models.TextChoices):
    PHISHING = "phishing", "Phishing"
    OTP_SCAM = "otp_scam", "OTP Scam"
    UPI_SCAM = "upi_scam", "UPI Scam"
    KYC_FRAUD = "kyc_fraud", "KYC Fraud"
    INVESTMENT = "investment_fraud", "Investment Fraud"
    APK_MALWARE = "apk_malware", "APK Malware"
    IMPERSONATION = "impersonation", "Impersonation"


class Level(models.Model):
    order = models.PositiveIntegerField(unique=True)
    title = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    time_limit_sec = models.PositiveIntegerField(default=120)
    pass_score = models.PositiveIntegerField(default=60)
    question_count = models.PositiveIntegerField(default=5)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["order"]

    def __str__(self):
        return f"Level {self.order} - {self.title}"


class Question(models.Model):
    class Difficulty(models.TextChoices):
        EASY = "easy", "Easy"
        MEDIUM = "medium", "Medium"
        HARD = "hard", "Hard"

    level = models.ForeignKey(Level, on_delete=models.CASCADE, related_name="questions")
    prompt = models.TextField()
    option_a = models.CharField(max_length=255)
    option_b = models.CharField(max_length=255)
    option_c = models.CharField(max_length=255, blank=True)
    option_d = models.CharField(max_length=255, blank=True)
    correct_option = models.CharField(max_length=1)
    fraud_type = models.CharField(max_length=32, choices=FraudType.choices)
    explanation = models.TextField()
    difficulty = models.CharField(
        max_length=10,
        choices=Difficulty.choices,
        default=Difficulty.EASY,
    )
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"Q{self.id} L{self.level.order}"


class UserProgress(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="progress")
    level = models.ForeignKey(Level, on_delete=models.CASCADE, related_name="progress_entries")
    attempts = models.PositiveIntegerField(default=0)
    best_score = models.IntegerField(default=0)
    latest_score = models.IntegerField(default=0)
    unlocked = models.BooleanField(default=False)
    completed = models.BooleanField(default=False)
    completed_at = models.DateTimeField(null=True, blank=True)
    failed_fraud_counts = models.JSONField(default=dict)

    class Meta:
        unique_together = ("user", "level")


class LevelAttempt(models.Model):
    class Status(models.TextChoices):
        IN_PROGRESS = "in_progress", "In Progress"
        SUBMITTED = "submitted", "Submitted"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="level_attempts")
    level = models.ForeignKey(Level, on_delete=models.CASCADE, related_name="attempts")
    difficulty = models.CharField(max_length=10, choices=Question.Difficulty.choices)
    question_ids = models.JSONField(default=list)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.IN_PROGRESS)
    score = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class Badge(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=100)
    description = models.TextField()
    min_score = models.PositiveIntegerField(default=0)
    min_completed_levels = models.PositiveIntegerField(default=0)

    def __str__(self):
        return self.name


class UserBadge(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    badge = models.ForeignKey(Badge, on_delete=models.CASCADE)
    awarded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("user", "badge")


class Leaderboard(models.Model):
    PERIOD_CHOICES = (
        ("all_time", "All Time"),
        ("weekly", "Weekly"),
        ("monthly", "Monthly"),
    )

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="leaderboard_rows")
    period = models.CharField(max_length=20, choices=PERIOD_CHOICES, default="all_time")
    total_score = models.IntegerField(default=0)
    rank = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("user", "period")


class WifiAssessment(models.Model):
    class SecurityType(models.TextChoices):
        OPEN = "open", "Open"
        WEP = "wep", "WEP"
        WPA = "wpa", "WPA"
        WPA2 = "wpa2", "WPA2"
        WPA3 = "wpa3", "WPA3"

    class RiskLevel(models.TextChoices):
        SAFE = "safe", "Safe"
        SUSPICIOUS = "suspicious", "Suspicious"
        HIGH_RISK = "high_risk", "High Risk"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="wifi_assessments")
    ssid = models.CharField(max_length=120)
    security_type = models.CharField(max_length=10, choices=SecurityType.choices)
    is_public = models.BooleanField(default=True)
    is_hidden = models.BooleanField(default=False)
    signal_strength = models.IntegerField(help_text="Signal in dBm. Example: -30 (strong) to -90 (weak).")
    risk_level = models.CharField(max_length=20, choices=RiskLevel.choices)
    confidence_score = models.FloatField(default=0.0)
    explanation = models.TextField()
    prevention_tips = models.JSONField(default=list)
    risk_factors = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class AwarenessPrediction(models.Model):
    class Level(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="awareness_predictions")
    predicted_level = models.CharField(max_length=10, choices=Level.choices)
    confidence_score = models.FloatField(default=0.0)
    reasons = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class AuditLog(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=100)
    entity_type = models.CharField(max_length=100)
    entity_id = models.CharField(max_length=100, blank=True)
    metadata = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
