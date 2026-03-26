from collections import defaultdict
import importlib
import random
import re

from django.db.models import Max, Avg, Sum, Count, Q
from django.contrib.auth import get_user_model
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
    AdminUserSerializer,
    AuditLogSerializer,
    AdminSettingsSerializer,
)
from .wifi_risk import assess_wifi_risk

VALID_PERIODS = {"all_time", "weekly", "monthly"}
DIFFICULTY_ORDER = [Question.Difficulty.EASY, Question.Difficulty.MEDIUM, Question.Difficulty.HARD]
User = get_user_model()

ADMIN_SETTINGS_STATE = {
    "enable_ai_fraud_detection": True,
    "enable_wifi_detection": True,
    "max_scenarios_per_level": 10,
    "difficulty_score_weight": 1.0,
}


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

        urgent_terms = [
            "urgent",
            "immediately",
            "today",
            "now",
            "asap",
            "act now",
            "limited time",
            "expires",
            "verify immediately",
            "verify now",
            "action required",
        ]
        account_threat_terms = [
            "account will be blocked",
            "account blocked",
            "account is locked",
            "account locked",
            "account has been locked",
            "suspended",
            "verify account",
            "legal action",
            "penalty notice",
            "payment failed",
            "billing issue",
            "billing problem",
            "avoid interruption",
            "service interruption",
        ]
        credential_terms = [
            "kyc",
            "otp",
            "pin",
            "password",
            "cvv",
            "aadhaar",
            "pan",
            "bank details",
            "debit card",
            "credit card",
            "card details",
            "billing details",
        ]
        safety_disclaimer_terms = [
            "we will never ask",
            "we never ask",
            "never ask for",
            "do not share",
            "don't share",
            "do not disclose",
            "never share",
            "do not click unknown links",
            "do not click unknown link",
            "visit the official website directly",
        ]
        transactional_notice_terms = [
            "successfully completed",
            "payment completed",
            "payment successful",
            "transaction successful",
            "transaction completed",
            "account statement",
            "bank balance",
            "balance is",
            "out for delivery",
            "will reach today",
            "thank you for using our service",
        ]
        otp_notice_terms = [
            "otp for login",
            "otp for your login",
            "otp for transaction",
            "otp for your transaction",
            "otp is",
            "use this otp",
        ]
        benign_notice_terms = [
            "password was changed",
            "password changed",
            "account password",
            "this is a confirmation",
            "if you did not make this change",
            "secure your account",
        ]
        verification_terms = [
            "verify",
            "verification",
            "login",
            "log in",
            "sign in",
            "unlock",
            "reset password",
            "update address",
            "address update",
            "confirm address",
            "confirm delivery address",
            "update billing",
            "billing update",
            "update payment",
            "payment update",
            "billing details",
        ]
        strong_link_terms = ["http://", "https://", "www.", ".com", ".net", ".org", "bit.ly", "tinyurl", "goo.gl"]
        weak_link_terms = ["click here", "tap here", "link", "[link]"]
        prize_terms = ["congratulations", "won", "winner", "lottery", "prize", "reward", "jackpot", "claim here", "claim now"]
        payment_terms = [
            "upi",
            "collect request",
            "send money",
            "transfer",
            "processing fee",
            "documentation fee",
            "registration fee",
            "security deposit",
            "shipping fee",
            "delivery fee",
            "customs fee",
            "reschedule fee",
            "billing",
            "billing details",
            "payment failed",
            "pay now",
            "pay fine",
            "fine payment",
            "payment required",
            "fee required",
            "lawyer",
            "bail",
            "legal fee",
            "legal fees",
            "emergency money",
            "send money",
            "wire",
        ]
        payment_negation_terms = [
            "no payment",
            "no payment required",
            "no payment is required",
            "no fee",
            "no fees",
            "no fees required",
            "no fees are required",
            "no money required",
        ]
        money_app_terms = [
            "cashapp",
            "cash app",
            "venmo",
            "zelle",
            "paypal",
            "apple pay",
            "google pay",
        ]
        impersonation_terms = [
            "hi grandma",
            "hi grandpa",
            "it's your grandson",
            "its your grandson",
            "it's your granddaughter",
            "its your granddaughter",
            "mom",
            "dad",
            "grandma",
            "grandpa",
            "aunt",
            "uncle",
            "cousin",
            "family emergency",
            "i'm in trouble",
            "im in trouble",
            "need money",
            "urgent help",
        ]
        job_offer_terms = [
            "job offer",
            "offer letter",
            "appointment letter",
            "work permit",
            "joining",
            "recruitment",
            "hr department",
            "position of",
            "salary of",
            "resume",
            "remote position",
            "work from home",
            "part time",
        ]
        transport_scam_terms = ["challan", "rto", "traffic violation", "vehicle has a pending", "e-challan"]
        delivery_terms = [
            "package",
            "parcel",
            "shipment",
            "delivery",
            "courier",
            "on hold",
            "held",
            "failed delivery",
            "delivery failed",
            "unable to deliver",
            "address required",
        ]

        # Catch plain or bracketed domains like rto-fine-gov.in even without protocol.
        domain_like = re.search(r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b", text) is not None
        money_amount = re.search(r"(\$|₹|rs\.?|inr|usd)\s*\d+", text) is not None
        has_strong_link = any(term in text for term in strong_link_terms) or domain_like
        has_weak_link = any(term in text for term in weak_link_terms)
        has_effective_link = has_strong_link or (has_weak_link and not (has_benign_notice and has_disclaimer))
        has_link = has_effective_link
        has_disclaimer = any(term in text for term in safety_disclaimer_terms)
        has_benign_notice = any(term in text for term in benign_notice_terms)
        has_transactional_notice = any(term in text for term in transactional_notice_terms)
        has_otp_notice = any(term in text for term in otp_notice_terms)
        has_credential_terms = any(term in text for term in credential_terms)
        has_verification_terms = any(term in text for term in verification_terms)
        has_payment_terms = any(term in text for term in payment_terms)
        has_payment_negation = any(term in text for term in payment_negation_terms)
        has_account_threat = any(term in text for term in account_threat_terms)
        has_urgency = any(term in text for term in urgent_terms)
        has_benign_urgency = has_urgency and has_transactional_notice and not (has_link or has_account_threat)
        has_effective_urgency = has_urgency and not has_benign_urgency
        has_payment_trigger = has_payment_terms and not (
            (has_payment_negation or has_transactional_notice)
            and not (has_link or has_effective_urgency or has_account_threat)
        )
        has_risky_context = has_effective_link or has_effective_urgency or has_account_threat or has_payment_trigger

        if has_effective_urgency and not (
            (has_benign_notice or has_transactional_notice) and not has_risky_context
        ):
            signals.append("urgency_language")
        if any(term in text for term in account_threat_terms):
            signals.append("account_threat")
        if has_disclaimer:
            signals.append("safety_disclaimer")
        if has_credential_terms and not (
            (has_disclaimer or has_benign_notice or has_transactional_notice or has_otp_notice)
            and not (has_link or has_verification_terms or has_payment_trigger or has_account_threat)
        ):
            signals.append("credential_request")
        if any(term in text for term in verification_terms) and has_link:
            signals.append("credential_request")
        if has_link and not (
            has_weak_link
            and not has_strong_link
            and has_benign_notice
            and has_disclaimer
        ):
            signals.append("external_link")
        if any(term in text for term in prize_terms):
            signals.append("prize_lure")
        if has_payment_trigger:
            signals.append("payment_trigger")
        if any(term in text for term in money_app_terms):
            signals.append("money_app")
        if any(term in text for term in impersonation_terms):
            signals.append("impersonation")
        if money_amount and not (has_transactional_notice and not has_risky_context):
            signals.append("money_amount")
        if any(term in text for term in ["shipping fee", "delivery fee", "customs fee", "reschedule fee"]):
            signals.append("delivery_issue")
        if any(term in text for term in job_offer_terms):
            signals.append("job_offer")
        if any(term in text for term in transport_scam_terms):
            signals.append("transport_notice")
        if any(term in text for term in delivery_terms) and not (has_transactional_notice and not has_link):
            signals.append("delivery_issue")

        is_fraud_signal = (
            ("external_link" in signals and ("credential_request" in signals or "account_threat" in signals or "prize_lure" in signals or "payment_trigger" in signals or "transport_notice" in signals or "delivery_issue" in signals))
            or ("account_threat" in signals and "credential_request" in signals)
            or ("urgency_language" in signals and "credential_request" in signals and ("external_link" in signals or "account_threat" in signals))
            or ("prize_lure" in signals and ("external_link" in signals or "payment_trigger" in signals))
            or ("transport_notice" in signals and "external_link" in signals and "payment_trigger" in signals)
            or ("delivery_issue" in signals and ("external_link" in signals or "payment_trigger" in signals or "credential_request" in signals))
            or ("impersonation" in signals and ("payment_trigger" in signals or "money_app" in signals or "urgency_language" in signals))
            or ("impersonation" in signals and "money_amount" in signals)
            or ("money_app" in signals and ("payment_trigger" in signals or "urgency_language" in signals))
            or ("money_app" in signals and "money_amount" in signals)
            or ("job_offer" in signals and ("payment_trigger" in signals or "external_link" in signals))
            or ("account_threat" in signals and "urgency_language" in signals)
            or ("credential_request" in signals and ("urgency_language" in signals or "account_threat" in signals))
            or (len(signals) >= 2 and ("credential_request" in signals or "account_threat" in signals) and has_risky_context)
        )
        return is_fraud_signal, signals

    @staticmethod
    def _extract_email_parts(message):
        if not message:
            return None
        lines = [line.strip() for line in message.splitlines() if line.strip()]
        if not lines:
            return None
        subject = ""
        sender = ""
        body_lines = []
        for line in lines:
            lower = line.lower()
            if lower.startswith("subject:"):
                subject = line.split(":", 1)[1].strip()
                continue
            if lower.startswith("from:"):
                sender = line.split(":", 1)[1].strip()
                continue
            body_lines.append(line)
        if not subject and not sender:
            return None
        return {"subject": subject, "from": sender, "body": "\n".join(body_lines).strip()}

    @staticmethod
    def _email_sender_suspicious(sender, body_text):
        sender_lower = (sender or "").lower()
        if not sender_lower:
            return False
        free_domains = ["gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com", "aol.com"]
        brand_terms = ["bank", "support", "security", "account", "verify", "payment"]
        has_brand_term = any(term in sender_lower for term in brand_terms)
        uses_free_domain = any(domain in sender_lower for domain in free_domains)
        if has_brand_term and uses_free_domain:
            return True
        if "@" in sender_lower and body_text:
            sender_domain = sender_lower.split("@")[-1]
            if sender_domain and sender_domain not in body_text.lower():
                return False
        return False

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

        model_available = True
        try:
            result = predict_fraud_type(message)
        except MissingMlDependencyError:
            model_available = False
            result = {"predicted_fraud_type": "unknown", "probabilities": None}
        except Exception:
            model_available = False
            result = {"predicted_fraud_type": "unknown", "probabilities": None}

        probabilities = result.get("probabilities") or {}
        top_confidence = max(probabilities.values()) if probabilities else None
        predicted_type = str(result.get("predicted_fraud_type", "")).strip().lower()
        email_parts = self._extract_email_parts(message)
        if email_parts:
            subject_flag, subject_signals = self._rule_based_fraud_signal(email_parts["subject"])
            body_flag, body_signals = self._rule_based_fraud_signal(email_parts["body"])
            from_flag, from_signals = self._rule_based_fraud_signal(email_parts["from"])
            rule_signals = list({*subject_signals, *body_signals, *from_signals})
            if self._email_sender_suspicious(email_parts["from"], email_parts["body"]):
                rule_signals.append("suspicious_sender")
            subject_urgent = "urgency_language" in subject_signals or "account_threat" in subject_signals
            body_link = "external_link" in body_signals
            rule_flag = subject_flag or body_flag or from_flag or (subject_urgent and body_link) or ("suspicious_sender" in rule_signals)
        else:
            rule_flag, rule_signals = self._rule_based_fraud_signal(message)

        safe_labels = {"safe", "legitimate", "ham", "normal"}
        is_safe = (predicted_type in safe_labels or (top_confidence is not None and top_confidence < 0.55)) and not rule_flag
        verdict = "safe" if is_safe else "fraud"

        if verdict == "fraud":
            if rule_flag:
                description = "This message appears fraudulent due to scam indicators (payment request, job offer fee, urgency, account threat, or suspicious link)."
            else:
                description = "This message appears fraudulent. Avoid sharing OTP, PIN, or personal details."
        else:
            description = "This message appears safe based on current checks. Continue normal caution."

        if not model_available:
            if rule_flag:
                description = "Model unavailable. Rule-based checks detected scam indicators (payment request, job offer fee, urgency, account threat, or suspicious link)."
            else:
                description = "Model unavailable. Rule-based checks found no strong scam indicators."

        if not model_available and verdict == "fraud":
            lowered = message.lower()
            if "otp" in lowered:
                result["predicted_fraud_type"] = "otp_scam"
            elif "upi" in lowered:
                result["predicted_fraud_type"] = "upi_scam"
            elif "kyc" in lowered:
                result["predicted_fraud_type"] = "kyc_fraud"
            elif "apk" in lowered:
                result["predicted_fraud_type"] = "apk_malware"
            elif "invest" in lowered or "crypto" in lowered or "trading" in lowered:
                result["predicted_fraud_type"] = "investment_fraud"
            else:
                result["predicted_fraud_type"] = "phishing"

        # Keep response internally consistent: safe verdict should not expose a fraud label.
        if verdict == "safe":
            result["predicted_fraud_type"] = "safe"

        result["verdict"] = verdict
        result["description"] = description
        result["confidence"] = round(float(top_confidence), 4) if top_confidence is not None else None
        result["rule_signals"] = rule_signals
        result["model_available"] = model_available

        input_type = "file" if uploaded else "message"
        if email_parts:
            input_type = "email"
        preview_text = (message or "").replace("\n", " ").strip()
        if len(preview_text) > 140:
            preview_text = preview_text[:140] + "..."
        AuditLog.objects.create(
            actor=request.user,
            action="fraud_check",
            entity_type="FraudDetection",
            entity_id="",
            metadata={
                "input_type": input_type,
                "verdict": result.get("verdict"),
                "predicted_fraud_type": result.get("predicted_fraud_type"),
                "confidence": result.get("confidence"),
                "preview": preview_text,
                "rule_signals": rule_signals,
            },
        )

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


class AdminUserListView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        users = (
            User.objects.all()
            .annotate(
                total_score=Sum("progress__best_score"),
                levels_completed=Count("progress", filter=Q(progress__completed=True)),
            )
            .order_by("-date_joined")
        )
        for user in users:
            user.total_score = user.total_score or 0
            user.levels_completed = user.levels_completed or 0
        return Response(AdminUserSerializer(users, many=True).data)


class AdminUserResetProgressView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request):
        user_id = request.data.get("user_id") or request.query_params.get("user_id")
        user = get_object_or_404(User, id=user_id)
        LevelAttempt.objects.filter(user=user).delete()
        progress_entries = UserProgress.objects.filter(user=user).select_related("level")
        for entry in progress_entries:
            entry.attempts = 0
            entry.best_score = 0
            entry.latest_score = 0
            entry.completed = False
            entry.completed_at = None
            entry.failed_fraud_counts = {}
            entry.unlocked = entry.level.order == 1
            entry.save(
                update_fields=[
                    "attempts",
                    "best_score",
                    "latest_score",
                    "completed",
                    "completed_at",
                    "failed_fraud_counts",
                    "unlocked",
                ]
            )

        AuditLog.objects.create(
            actor=request.user,
            action="user_progress_reset",
            entity_type="User",
            entity_id=str(user.id),
            metadata={"username": user.username},
        )
        return Response({"status": "ok"})


class AdminUserDeactivateView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request):
        user_id = request.data.get("user_id") or request.query_params.get("user_id")
        user = get_object_or_404(User, id=user_id)
        user.is_active = False
        user.save(update_fields=["is_active"])
        AuditLog.objects.create(
            actor=request.user,
            action="user_deactivated",
            entity_type="User",
            entity_id=str(user.id),
            metadata={"username": user.username},
        )
        return Response({"status": "ok"})


class AdminUserDeleteView(APIView):
    permission_classes = [IsAdminRole]

    def delete(self, request):
        user_id = request.data.get("user_id") or request.query_params.get("user_id")
        user = get_object_or_404(User, id=user_id)
        AuditLog.objects.create(
            actor=request.user,
            action="user_deleted",
            entity_type="User",
            entity_id=str(user.id),
            metadata={"username": user.username},
        )
        user.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AdminFraudLogsView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        fraud_type = request.query_params.get("fraud_type")
        actor = request.query_params.get("user")
        qs = AuditLog.objects.filter(action="fraud_check")
        if fraud_type:
            qs = qs.filter(metadata__predicted_fraud_type=fraud_type)
        if actor:
            qs = qs.filter(actor__username__icontains=actor)
        rows = qs[:200]
        return Response(AuditLogSerializer(rows, many=True).data)


class AdminSystemLogsView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        rows = AuditLog.objects.all()[:200]
        return Response(AuditLogSerializer(rows, many=True).data)


class AdminSettingsView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        serializer = AdminSettingsSerializer(ADMIN_SETTINGS_STATE)
        return Response(serializer.data)

    def post(self, request):
        serializer = AdminSettingsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ADMIN_SETTINGS_STATE.update(serializer.validated_data)
        return Response(AdminSettingsSerializer(ADMIN_SETTINGS_STATE).data)


class AdminDashboardView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        users_with_progress = UserProgress.objects.values("user").distinct().count()
        total_users = User.objects.count()
        attempts = LevelAttempt.objects.count()
        wifi_analyses = WifiAssessment.objects.count()
        high_risk_wifi = WifiAssessment.objects.filter(risk_level=WifiAssessment.RiskLevel.HIGH_RISK).count()
        avg_score = UserProgress.objects.aggregate(avg=Avg("best_score")).get("avg") or 0
        fraud_runs = AuditLog.objects.filter(action="fraud_check").count()
        return Response(
            {
                "total_users": total_users,
                "total_users_with_progress": users_with_progress,
                "total_attempts": attempts,
                "wifi_analysis_total": wifi_analyses,
                "wifi_high_risk_total": high_risk_wifi,
                "fraud_detection_runs": fraud_runs,
                "avg_best_score": round(float(avg_score), 2),
            }
        )
