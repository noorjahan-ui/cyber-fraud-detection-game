from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from .models import (
    AwarenessPrediction,
    Badge,
    Leaderboard,
    Level,
    Question,
    UserBadge,
    UserProgress,
    WifiAssessment,
    AuditLog,
)

User = get_user_model()


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)
    email = serializers.EmailField(required=True)

    class Meta:
        model = User
        fields = ("id", "username", "email", "password", "institution")

    def validate_username(self, value):
        if User.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError("Username is already taken.")
        return value

    def validate_email(self, value):
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("Email is already registered.")
        return value

    def validate_password(self, value):
        try:
            validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages))
        return value

    def create(self, validated_data):
        password = validated_data.pop("password")
        user = User(**validated_data)
        user.set_password(password)
        user.save()
        return user


class LoginTokenSerializer(TokenObtainPairSerializer):
    email = serializers.EmailField(required=False, write_only=True)

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["username"] = user.username
        token["role"] = getattr(user, "role", "student")
        return token

    def validate(self, attrs):
        email = attrs.get("email")
        username_field = getattr(self, "username_field", "username")
        username = attrs.get(username_field)
        if email and not username:
            matched = User.objects.filter(email__iexact=email).first()
            if matched:
                attrs[username_field] = matched.get_username()

        data = super().validate(attrs)
        data["user"] = UserSerializer(self.user).data
        return data


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ("id", "username", "email", "role", "institution")


class QuestionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Question
        fields = (
            "id",
            "prompt",
            "option_a",
            "option_b",
            "option_c",
            "option_d",
            "correct_option",
            "fraud_type",
            "explanation",
            "difficulty",
        )


class LevelSerializer(serializers.ModelSerializer):
    class Meta:
        model = Level
        fields = (
            "id",
            "order",
            "title",
            "description",
            "time_limit_sec",
            "pass_score",
            "question_count",
            "is_active",
        )


class LevelWithProgressSerializer(LevelSerializer):
    unlocked = serializers.BooleanField()
    completed = serializers.BooleanField()
    best_score = serializers.IntegerField()

    class Meta(LevelSerializer.Meta):
        fields = LevelSerializer.Meta.fields + ("unlocked", "completed", "best_score")


class SubmitAnswersSerializer(serializers.Serializer):
    attempt_id = serializers.IntegerField(min_value=1)
    answers = serializers.ListField(child=serializers.DictField(), allow_empty=False)

    def validate_answers(self, value):
        normalized = []
        seen_question_ids = set()

        for item in value:
            if not isinstance(item, dict):
                raise serializers.ValidationError("Each answer must be an object.")

            question_id = item.get("question_id")
            selected_option = str(item.get("selected_option", "")).upper()

            if not isinstance(question_id, int):
                raise serializers.ValidationError("question_id must be an integer.")
            if question_id in seen_question_ids:
                raise serializers.ValidationError("Duplicate question_id in answers is not allowed.")
            if selected_option not in {"A", "B", "C", "D"}:
                raise serializers.ValidationError("selected_option must be one of A, B, C, D.")

            normalized.append({"question_id": question_id, "selected_option": selected_option})
            seen_question_ids.add(question_id)

        return normalized


class BadgeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Badge
        fields = ("code", "name", "description")


class UserBadgeSerializer(serializers.ModelSerializer):
    badge = BadgeSerializer()

    class Meta:
        model = UserBadge
        fields = ("badge", "awarded_at")


class ProgressSerializer(serializers.ModelSerializer):
    level = LevelSerializer()

    class Meta:
        model = UserProgress
        fields = (
            "level",
            "attempts",
            "best_score",
            "latest_score",
            "unlocked",
            "completed",
            "completed_at",
            "failed_fraud_counts",
        )


class LeaderboardSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username")

    class Meta:
        model = Leaderboard
        fields = ("username", "period", "total_score", "rank")


class FraudPredictRequestSerializer(serializers.Serializer):
    message = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    file = serializers.FileField(required=False, allow_null=True)

    def validate(self, attrs):
        message = (attrs.get("message") or "").strip()
        file_obj = attrs.get("file")

        if not message and not file_obj:
            raise serializers.ValidationError("Provide either a message or a file.")

        if file_obj:
            allowed_extensions = {".txt", ".csv", ".log", ".eml", ".pdf"}
            name = (file_obj.name or "").lower()
            if not any(name.endswith(ext) for ext in allowed_extensions):
                raise serializers.ValidationError("Unsupported file type. Use .txt, .csv, .log, .eml, or .pdf.")

            max_bytes = 200_000
            if file_obj.size > max_bytes:
                raise serializers.ValidationError("File too large. Maximum allowed size is 200KB.")

        return attrs


class AdaptiveDifficultyRequestSerializer(serializers.Serializer):
    current_difficulty = serializers.ChoiceField(choices=Question.Difficulty.choices)
    accuracy = serializers.FloatField(min_value=0.0, max_value=100.0)
    avg_response_time_ms = serializers.IntegerField(min_value=0)
    weak_categories = serializers.ListField(
        child=serializers.ChoiceField(choices=[choice[0] for choice in Question._meta.get_field("fraud_type").choices]),
        required=False,
        allow_empty=True,
    )


class WifiRiskAnalyzeSerializer(serializers.Serializer):
    ssid = serializers.CharField(max_length=120)
    security_type = serializers.ChoiceField(choices=WifiAssessment.SecurityType.choices)
    is_public = serializers.BooleanField()
    is_hidden = serializers.BooleanField()
    signal_strength = serializers.IntegerField(min_value=-100, max_value=0)


class WifiAssessmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = WifiAssessment
        fields = (
            "id",
            "ssid",
            "security_type",
            "is_public",
            "is_hidden",
            "signal_strength",
            "risk_level",
            "confidence_score",
            "explanation",
            "prevention_tips",
            "risk_factors",
          "created_at",
      )


class AdminUserSerializer(serializers.ModelSerializer):
    total_score = serializers.IntegerField()
    levels_completed = serializers.IntegerField()

    class Meta:
        model = User
        fields = (
            "id",
            "username",
            "email",
            "role",
            "is_active",
            "total_score",
            "levels_completed",
            "date_joined",
        )


class AuditLogSerializer(serializers.ModelSerializer):
    actor_username = serializers.CharField(source="actor.username", default="System")

    class Meta:
        model = AuditLog
        fields = (
            "id",
            "action",
            "entity_type",
            "entity_id",
            "metadata",
            "actor_username",
            "created_at",
        )


class AdminSettingsSerializer(serializers.Serializer):
    enable_ai_fraud_detection = serializers.BooleanField(default=True)
    enable_wifi_detection = serializers.BooleanField(default=True)
    max_scenarios_per_level = serializers.IntegerField(min_value=1, max_value=100, default=10)
    difficulty_score_weight = serializers.FloatField(min_value=0.5, max_value=2.0, default=1.0)


class AwarenessPredictionSerializer(serializers.ModelSerializer):
    class Meta:
        model = AwarenessPrediction
        fields = ("predicted_level", "confidence_score", "reasons", "created_at")


class QuestionAdminSerializer(serializers.ModelSerializer):
    class Meta:
        model = Question
        fields = (
            "id",
            "level",
            "prompt",
            "option_a",
            "option_b",
            "option_c",
            "option_d",
            "correct_option",
            "fraud_type",
            "explanation",
            "difficulty",
            "is_active",
        )
