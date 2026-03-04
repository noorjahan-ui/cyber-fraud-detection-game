from collections import defaultdict
import importlib
import random

from django.db.models import Max, Avg
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.utils import timezone
from rest_framework import generics, permissions, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView

from .analytics import (
    average_score_per_level,
    failed_fraud_distribution_for_user,
    global_failed_fraud_distribution,
    leaderboard_rows,
    user_rank_summary,
)
from .adaptive import recommend_difficulty
from .ml.classifier import MissingMlDependencyError, predict_fraud_type
from .models import (
    AuditLog,
    AwarenessPrediction,
    Badge,
    Leaderboard,
    Level,
    LevelAttempt,
    Question,
    UserBadge,
    UserProgress,
    WifiAssessment,
)
from .permissions import IsAdminRole
from .serializers import (
    AdaptiveDifficultyRequestSerializer,
    AwarenessPredictionSerializer,
    FraudPredictRequestSerializer,
    LevelWithProgressSerializer,
    LoginTokenSerializer,
    QuestionAdminSerializer,
    ProgressSerializer,
    QuestionSerializer,
    RegisterSerializer,
    SubmitAnswersSerializer,
    UserBadgeSerializer,
    UserSerializer,
    WifiAssessmentSerializer,
    WifiRiskAnalyzeSerializer,
)
from .wifi_risk import assess_wifi_risk

VALID_PERIODS = {"all_time", "weekly", "monthly"}
DIFFICULTY_ORDER = [Question.Difficulty.EASY, Question.Difficulty.MEDIUM, Question.Difficulty.HARD]


class RegisterView(generics.CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(
            {
                "message": "Registration successful.",
                "user": UserSerializer(user).data,
            },
            status=status.HTTP_201_CREATED,
        )


class LoginView(TokenObtainPairView):
    serializer_class = LoginTokenSerializer
    permission_classes = [permissions.AllowAny]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        try:
            serializer.is_valid(raise_exception=True)
        except ValidationError:
            return Response(
                {"detail": "Invalid username or password."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        return Response(serializer.validated_data, status=status.HTTP_200_OK)


class MeView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return Response(UserSerializer(request.user).data)


class ProtectedHealthView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return Response(
            {
                "message": "Access granted to protected route.",
                "user_id": request.user.id,
                "username": request.user.username,
            }
        )


class TestApiView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        return Response({"status": "Backend working"})


class LevelListView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        levels = Level.objects.filter(is_active=True).order_by("order")
        output = []
        for level in levels:
            progress, _ = UserProgress.objects.get_or_create(
                user=request.user,
                level=level,
                defaults={"unlocked": level.order == 1},
            )
            output.append(
                {
                    "id": level.id,
                    "order": level.order,
                    "title": level.title,
                    "description": level.description,
                    "time_limit_sec": level.time_limit_sec,
                    "pass_score": level.pass_score,
                    "question_count": level.question_count,
                    "is_active": level.is_active,
                    "unlocked": progress.unlocked,
                    "completed": progress.completed,
                    "best_score": progress.best_score,
                }
            )
        return Response(LevelWithProgressSerializer(output, many=True).data)


class LevelQuestionsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, level_id):
        level = get_object_or_404(Level, id=level_id, is_active=True)
        progress, _ = UserProgress.objects.get_or_create(
            user=request.user,
            level=level,
            defaults={"unlocked": level.order == 1},
        )
        if not progress.unlocked:
            return Response({"detail": "Level is locked."}, status=status.HTTP_403_FORBIDDEN)

        difficulty = request.query_params.get("difficulty")
        valid_difficulties = {choice[0] for choice in Question.Difficulty.choices}
        if difficulty and difficulty not in valid_difficulties:
            return Response(
                {"detail": "Invalid difficulty. Use easy, medium, or hard."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        required_difficulties = list(
            Question.objects.filter(level=level, is_active=True)
            .values_list("difficulty", flat=True)
            .distinct()
        )
        required_difficulties = [d for d in DIFFICULTY_ORDER if d in required_difficulties]
        if not required_difficulties:
            required_difficulties = [Question.Difficulty.EASY]

        if not progress.completed:
            passed_difficulties = set(
                LevelAttempt.objects.filter(
                    user=request.user,
                    level=level,
                    status=LevelAttempt.Status.SUBMITTED,
                    score__gte=level.pass_score,
                ).values_list("difficulty", flat=True)
            )
            next_required = next((d for d in required_difficulties if d not in passed_difficulties), required_difficulties[0])

            if difficulty and difficulty != next_required:
                return Response(
                    {"detail": f"Complete {next_required} section first before attempting {difficulty}."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            difficulty = next_required

        queryset = Question.objects.filter(level=level, is_active=True)
        if difficulty:
            queryset = queryset.filter(difficulty=difficulty)

        question_ids = list(queryset.values_list("id", flat=True))
        if not question_ids:
            return Response(
                {"detail": "No questions available for this level and difficulty."},
                status=status.HTTP_404_NOT_FOUND,
            )

        selection_count = min(level.question_count, len(question_ids))
        selected_ids = random.sample(question_ids, selection_count)
        random.shuffle(selected_ids)
        selected_by_id = {
            question.id: question
            for question in queryset.filter(id__in=selected_ids)
        }
        questions = [selected_by_id[qid] for qid in selected_ids if qid in selected_by_id]
        attempt = LevelAttempt.objects.create(
            user=request.user,
            level=level,
            difficulty=difficulty or Question.Difficulty.EASY,
            question_ids=selected_ids,
        )

        return Response(
            {
                "attempt_id": attempt.id,
                "level": {
                    "id": level.id,
                    "title": level.title,
                    "time_limit_sec": level.time_limit_sec,
                    "pass_score": level.pass_score,
                    "question_count": level.question_count,
                },
                "questions": QuestionSerializer(questions, many=True).data,
            }
        )


class SubmitAnswersView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @transaction.atomic
    def post(self, request, level_id):
        serializer = SubmitAnswersSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        level = get_object_or_404(Level, id=level_id, is_active=True)
        progress, _ = UserProgress.objects.get_or_create(
            user=request.user,
            level=level,
            defaults={"unlocked": level.order == 1},
        )
        if not progress.unlocked:
            return Response({"detail": "Level is locked."}, status=status.HTTP_403_FORBIDDEN)

        attempt_id = serializer.validated_data["attempt_id"]
        answers = serializer.validated_data["answers"]
        attempt = LevelAttempt.objects.filter(
            id=attempt_id,
            user=request.user,
            level=level,
            status=LevelAttempt.Status.IN_PROGRESS,
        ).first()
        if not attempt:
            return Response(
                {"detail": "Invalid or already submitted attempt."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        expected_ids = [int(qid) for qid in (attempt.question_ids or [])]
        if not expected_ids:
            return Response(
                {"detail": "This attempt has no questions."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        answer_map = {item["question_id"]: item["selected_option"] for item in answers}
        answer_ids = set(answer_map.keys())
        expected_id_set = set(expected_ids)
        if answer_ids != expected_id_set:
            return Response(
                {"detail": "Answers must include each served question exactly once."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        selected_questions = {
            question.id: question
            for question in Question.objects.filter(
                id__in=expected_ids, level=level, is_active=True
            )
        }
        if len(selected_questions) != len(expected_id_set):
            return Response(
                {"detail": "Attempt questions are no longer available."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        correct = 0
        failed_by_type = defaultdict(int)
        answer_feedback = []

        for qid in expected_ids:
            selected = answer_map[qid]
            question = selected_questions[qid]
            is_correct = selected == question.correct_option.upper()
            if is_correct:
                correct += 1
            else:
                failed_by_type[question.fraud_type] += 1
            answer_feedback.append(
                {
                    "question_id": qid,
                    "prompt": question.prompt,
                    "selected_option": selected,
                    "correct_option": question.correct_option.upper(),
                    "is_correct": is_correct,
                    "fraud_type": question.fraud_type,
                    "explanation": question.explanation,
                }
            )

        total = len(expected_ids)
        score = int((correct / total) * 100)

        progress.attempts += 1
        progress.latest_score = score
        progress.best_score = max(progress.best_score, score)
        progress.failed_fraud_counts = {
            **progress.failed_fraud_counts,
            **{
                key: progress.failed_fraud_counts.get(key, 0) + value
                for key, value in failed_by_type.items()
            },
        }

        passed = score >= level.pass_score

        required_difficulties = list(
            Question.objects.filter(level=level, is_active=True)
            .values_list("difficulty", flat=True)
            .distinct()
        )
        required_difficulties = [d for d in DIFFICULTY_ORDER if d in required_difficulties]
        if not required_difficulties:
            required_difficulties = [Question.Difficulty.EASY]

        passed_difficulties = set(
            LevelAttempt.objects.filter(
                user=request.user,
                level=level,
                status=LevelAttempt.Status.SUBMITTED,
                score__gte=level.pass_score,
            ).values_list("difficulty", flat=True)
        )
        if passed:
            passed_difficulties.add(attempt.difficulty)

        completed_difficulties = [d for d in DIFFICULTY_ORDER if d in passed_difficulties]
        level_completed = set(required_difficulties).issubset(passed_difficulties)

        if level_completed:
            if not progress.completed:
                progress.completed = True
                progress.completed_at = timezone.now()
            next_level = Level.objects.filter(order=level.order + 1).first()
            if next_level:
                next_progress, _ = UserProgress.objects.get_or_create(
                    user=request.user,
                    level=next_level,
                    defaults={"unlocked": True},
                )
                if not next_progress.unlocked:
                    next_progress.unlocked = True
                    next_progress.save(update_fields=["unlocked"])
        else:
            progress.completed = False
            progress.completed_at = None

        progress.save()
        attempt.status = LevelAttempt.Status.SUBMITTED
        attempt.score = score
        attempt.submitted_at = timezone.now()
        attempt.save(update_fields=["status", "score", "submitted_at"])

        completed_levels_count = UserProgress.objects.filter(user=request.user, completed=True).count()
        user_best_score = (
            UserProgress.objects.filter(user=request.user).aggregate(max_best=Max("best_score")).get("max_best") or 0
        )
        badges_awarded = []
        for badge in Badge.objects.all():
            eligible = user_best_score >= badge.min_score and completed_levels_count >= badge.min_completed_levels
            if eligible:
                _, created = UserBadge.objects.get_or_create(user=request.user, badge=badge)
                if created:
                    badges_awarded.append(badge.name)

        board, _ = Leaderboard.objects.get_or_create(user=request.user, period="all_time")
        board.total_score += score
        board.save()

        ranked = Leaderboard.objects.filter(period="all_time").order_by("-total_score", "updated_at")
        for idx, row in enumerate(ranked, start=1):
            if row.rank != idx:
                row.rank = idx
                row.save(update_fields=["rank"])

        return Response(
            {
                "score": score,
                "correct_answers": correct,
                "total_answers": total,
                "passed": passed,
                "attempt_passed": passed,
                "level_completed": level_completed,
                "required_difficulties": required_difficulties,
                "completed_difficulties": completed_difficulties,
                "remaining_difficulties": [d for d in required_difficulties if d not in passed_difficulties],
                "unlocked_next_level": level_completed,
                "failed_fraud_types": failed_by_type,
                "badges_awarded": badges_awarded,
                "answer_feedback": answer_feedback,
            }
        )


class ProgressView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        rows = UserProgress.objects.filter(user=request.user).select_related("level").order_by("level__order")
        return Response(ProgressSerializer(rows, many=True).data)


class BadgeListView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        rows = UserBadge.objects.filter(user=request.user).select_related("badge").order_by("-awarded_at")
        return Response(UserBadgeSerializer(rows, many=True).data)


class LeaderboardView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        period = request.query_params.get("period", "all_time")
        if period not in VALID_PERIODS:
            return Response({"detail": "period must be all_time, weekly, or monthly."}, status=status.HTTP_400_BAD_REQUEST)
        limit = request.query_params.get("limit")
        try:
            limit = int(limit) if limit is not None else 50
        except ValueError:
            return Response({"detail": "limit must be an integer."}, status=status.HTTP_400_BAD_REQUEST)
        if limit < 1 or limit > 200:
            return Response({"detail": "limit must be between 1 and 200."}, status=status.HTTP_400_BAD_REQUEST)

        rows = leaderboard_rows(period=period, limit=limit)
        return Response({"period": period, "count": len(rows), "results": rows})


class TopTenLeaderboardView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        period = request.query_params.get("period", "all_time")
        if period not in VALID_PERIODS:
            return Response({"detail": "period must be all_time, weekly, or monthly."}, status=status.HTTP_400_BAD_REQUEST)
        rows = leaderboard_rows(period=period, limit=10)
        return Response({"period": period, "count": len(rows), "results": rows})


class MyRankView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        period = request.query_params.get("period", "all_time")
        if period not in VALID_PERIODS:
            return Response({"detail": "period must be all_time, weekly, or monthly."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(user_rank_summary(request.user, period=period))


class AnalyticsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        rows = UserProgress.objects.filter(user=request.user)
        if not rows.exists():
            return Response(
                {
                    "average_score": 0,
                    "most_failed_fraud_type": None,
                    "improvement": [],
                }
            )

        avg_score = round(sum(row.latest_score for row in rows) / rows.count(), 2)

        fail_map = failed_fraud_distribution_for_user(request.user)
        most_failed = next(iter(fail_map.keys()), None)

        history = [
            {
                "level_order": row.level.order,
                "latest_score": row.latest_score,
                "best_score": row.best_score,
            }
            for row in rows.order_by("level__order")
        ]

        return Response(
            {
                "average_score": avg_score,
                "most_failed_fraud_type": most_failed,
                "failed_fraud_distribution": fail_map,
                "improvement": history,
            }
        )


class LevelAverageScoreAnalyticsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        period = request.query_params.get("period", "all_time")
        if period not in VALID_PERIODS:
            return Response({"detail": "period must be all_time, weekly, or monthly."}, status=status.HTTP_400_BAD_REQUEST)
        rows = average_score_per_level(period=period)
        return Response({"period": period, "count": len(rows), "results": rows})


class GlobalAnalyticsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        period = request.query_params.get("period", "all_time")
        if period not in VALID_PERIODS:
            return Response({"detail": "period must be all_time, weekly, or monthly."}, status=status.HTTP_400_BAD_REQUEST)
        failed_distribution = global_failed_fraud_distribution()
        most_failed = next(iter(failed_distribution.keys()), None)
        level_avgs = average_score_per_level(period=period)
        top_players = leaderboard_rows(period=period, limit=10)

        return Response(
            {
                "period": period,
                "most_failed_fraud_type": most_failed,
                "failed_fraud_distribution": failed_distribution,
                "average_score_per_level": level_avgs,
                "top_10_players": top_players,
            }
        )


class FraudTypePredictionView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @staticmethod
    def _rule_based_fraud_signal(message):
        text = (message or "").lower()
        signals = []

        urgent_terms = ["urgent", "immediately", "today", "now", "asap"]
        account_threat_terms = ["account will be blocked", "account blocked", "suspended", "verify account"]
        credential_terms = ["kyc", "otp", "pin", "password", "cvv"]
        link_terms = ["http://", "https://", "www.", ".com", ".net", ".org", "bit.ly", "tinyurl"]

        if any(term in text for term in urgent_terms):
            signals.append("urgency_language")
        if any(term in text for term in account_threat_terms):
            signals.append("account_threat")
        if any(term in text for term in credential_terms):
            signals.append("credential_request")
        if any(term in text for term in link_terms):
            signals.append("external_link")

        is_fraud_signal = (
            ("external_link" in signals and "credential_request" in signals)
            or ("external_link" in signals and "account_threat" in signals)
            or ("urgency_language" in signals and "credential_request" in signals and "account_threat" in signals)
        )
        return is_fraud_signal, signals

    @staticmethod
    def _extract_message_from_upload(uploaded):
        name = (uploaded.name or "").lower()
        if name.endswith(".pdf"):
            try:
                pypdf = importlib.import_module("pypdf")
            except ModuleNotFoundError:
                raise MissingMlDependencyError("PDF support requires pypdf. Install it in the backend environment.")

            try:
                reader = pypdf.PdfReader(uploaded)
                text_parts = [page.extract_text() or "" for page in reader.pages]
                return "\n".join(text_parts).strip()
            except Exception as exc:
                raise ValidationError(f"Unable to read PDF content: {exc}")

        try:
            return uploaded.read().decode("utf-8").strip()
        except UnicodeDecodeError:
            raise ValidationError("File must be UTF-8 encoded text.")

    def post(self, request):
        serializer = FraudPredictRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        message = (serializer.validated_data.get("message") or "").strip()
        uploaded = serializer.validated_data.get("file")

        if uploaded:
            try:
                message = self._extract_message_from_upload(uploaded)
            except ValidationError as exc:
                return Response({"detail": str(exc.detail if hasattr(exc, "detail") else exc)}, status=status.HTTP_400_BAD_REQUEST)

        if not message:
            return Response({"detail": "message cannot be empty."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            result = predict_fraud_type(message)
        except MissingMlDependencyError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except Exception:
            return Response({"detail": "Prediction failed."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        probabilities = result.get("probabilities") or {}
        top_confidence = max(probabilities.values()) if probabilities else None
        predicted_type = str(result.get("predicted_fraud_type", "")).strip().lower()
        rule_flag, rule_signals = self._rule_based_fraud_signal(message)

        safe_labels = {"safe", "legitimate", "ham", "normal"}
        is_safe = (predicted_type in safe_labels or (top_confidence is not None and top_confidence < 0.55)) and not rule_flag
        verdict = "safe" if is_safe else "fraud"

        if verdict == "fraud":
            if rule_flag:
                description = "This message appears fraudulent due to scam indicators (urgency, account threat, or suspicious link)."
            else:
                description = "This message appears fraudulent. Avoid sharing OTP, PIN, or personal details."
        else:
            description = "This message appears safe based on current checks. Continue normal caution."

        # Keep response internally consistent: safe verdict should not expose a fraud label.
        if verdict == "safe":
            result["predicted_fraud_type"] = "safe"

        result["verdict"] = verdict
        result["description"] = description
        result["confidence"] = round(float(top_confidence), 4) if top_confidence is not None else None
        result["rule_signals"] = rule_signals

        return Response(result)


class AdaptiveDifficultyView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = AdaptiveDifficultyRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data

        recommendation = recommend_difficulty(
            current_difficulty=payload["current_difficulty"],
            accuracy=payload["accuracy"],
            avg_response_time_ms=payload["avg_response_time_ms"],
            weak_categories=payload.get("weak_categories", []),
        )
        return Response(recommendation)


class WifiAnalyzeView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = WifiRiskAnalyzeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data
        result = assess_wifi_risk(payload)

        assessment = WifiAssessment.objects.create(
            user=request.user,
            ssid=payload["ssid"],
            security_type=payload["security_type"],
            is_public=payload["is_public"],
            is_hidden=payload["is_hidden"],
            signal_strength=payload["signal_strength"],
            risk_level=result["risk_level"],
            confidence_score=result["confidence_score"],
            explanation=result["explanation"],
            prevention_tips=result["prevention_tips"],
            risk_factors=result["risk_factors"],
        )
        AuditLog.objects.create(
            actor=request.user,
            action="wifi_assessment_created",
            entity_type="WifiAssessment",
            entity_id=str(assessment.id),
            metadata={"risk_level": assessment.risk_level},
        )
        return Response(WifiAssessmentSerializer(assessment).data, status=status.HTTP_201_CREATED)


class WifiAssessmentHistoryView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        rows = WifiAssessment.objects.filter(user=request.user)[:50]
        return Response(WifiAssessmentSerializer(rows, many=True).data)


class AwarenessPredictionView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        progress = UserProgress.objects.filter(user=request.user)
        avg_score = progress.aggregate(avg=Avg("best_score")).get("avg") or 0
        completed_levels = progress.filter(completed=True).count()
        reasons = []

        if avg_score >= 80 and completed_levels >= 3:
            level = AwarenessPrediction.Level.HIGH
            confidence = 0.88
            reasons.append("Consistently high scores and strong level completion.")
        elif avg_score >= 55:
            level = AwarenessPrediction.Level.MEDIUM
            confidence = 0.74
            reasons.append("Moderate performance with improvement opportunity.")
        else:
            level = AwarenessPrediction.Level.LOW
            confidence = 0.67
            reasons.append("Low score trend indicates learning gaps.")

        prediction = AwarenessPrediction.objects.create(
            user=request.user,
            predicted_level=level,
            confidence_score=confidence,
            reasons=reasons,
        )
        return Response(AwarenessPredictionSerializer(prediction).data)


class AdminScenarioListCreateView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        questions = Question.objects.select_related("level").order_by("-id")
        return Response(QuestionAdminSerializer(questions, many=True).data)

    def post(self, request):
        serializer = QuestionAdminSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        question = serializer.save()
        AuditLog.objects.create(
            actor=request.user,
            action="scenario_created",
            entity_type="Question",
            entity_id=str(question.id),
            metadata={"difficulty": question.difficulty, "fraud_type": question.fraud_type},
        )
        return Response(QuestionAdminSerializer(question).data, status=status.HTTP_201_CREATED)


class AdminScenarioDetailView(APIView):
    permission_classes = [IsAdminRole]

    def put(self, request, question_id):
        question = get_object_or_404(Question, id=question_id)
        serializer = QuestionAdminSerializer(question, data=request.data)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        AuditLog.objects.create(
            actor=request.user,
            action="scenario_updated",
            entity_type="Question",
            entity_id=str(updated.id),
            metadata={"difficulty": updated.difficulty, "fraud_type": updated.fraud_type},
        )
        return Response(QuestionAdminSerializer(updated).data)

    def delete(self, request, question_id):
        question = get_object_or_404(Question, id=question_id)
        deleted_id = question.id
        question.delete()
        AuditLog.objects.create(
            actor=request.user,
            action="scenario_deleted",
            entity_type="Question",
            entity_id=str(deleted_id),
            metadata={},
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class AdminDashboardView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        users = UserProgress.objects.values("user").distinct().count()
        attempts = LevelAttempt.objects.count()
        wifi_analyses = WifiAssessment.objects.count()
        high_risk_wifi = WifiAssessment.objects.filter(risk_level=WifiAssessment.RiskLevel.HIGH_RISK).count()
        avg_score = UserProgress.objects.aggregate(avg=Avg("best_score")).get("avg") or 0
        return Response(
            {
                "total_users_with_progress": users,
                "total_attempts": attempts,
                "wifi_analysis_total": wifi_analyses,
                "wifi_high_risk_total": high_risk_wifi,
                "avg_best_score": round(float(avg_score), 2),
            }
        )
