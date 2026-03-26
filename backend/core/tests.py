from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase
from unittest.mock import patch

from .models import Badge, FraudType, Level, LevelAttempt, Question, UserBadge, UserProgress


class ProgressScoringFlowTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="tester",
            email="tester@example.com",
            password="SecurePass123!",
        )
        self.client.force_authenticate(self.user)

        self.level1 = Level.objects.create(order=1, title="L1", pass_score=50, question_count=2, is_active=True)
        self.level2 = Level.objects.create(order=2, title="L2", pass_score=50, question_count=2, is_active=True)

        self.q1 = Question.objects.create(
            level=self.level1,
            prompt="Q1",
            option_a="A1",
            option_b="B1",
            correct_option="A",
            fraud_type=FraudType.PHISHING,
            explanation="e1",
            difficulty=Question.Difficulty.EASY,
            is_active=True,
        )
        self.q2 = Question.objects.create(
            level=self.level1,
            prompt="Q2",
            option_a="A2",
            option_b="B2",
            correct_option="B",
            fraud_type=FraudType.OTP_SCAM,
            explanation="e2",
            difficulty=Question.Difficulty.EASY,
            is_active=True,
        )

        Badge.objects.create(
            code="first_win",
            name="First Win",
            description="Pass first level",
            min_score=50,
            min_completed_levels=1,
        )

    def _start_attempt(self):
        response = self.client.get(
            reverse("level-questions", kwargs={"level_id": self.level1.id}),
            {"difficulty": Question.Difficulty.EASY},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return response.data["attempt_id"], response.data["questions"]

    def test_level_list_initializes_progress_and_unlocks_first_level(self):
        response = self.client.get(reverse("level-list"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)
        level1_row = next(row for row in response.data if row["id"] == self.level1.id)
        level2_row = next(row for row in response.data if row["id"] == self.level2.id)
        self.assertTrue(level1_row["unlocked"])
        self.assertFalse(level2_row["unlocked"])

    def test_rejects_frontend_score_manipulation_with_incomplete_answer_set(self):
        attempt_id, questions = self._start_attempt()
        payload = {
            "attempt_id": attempt_id,
            "answers": [{"question_id": questions[0]["id"], "selected_option": "A"}],
        }

        response = self.client.post(
            reverse("level-submit", kwargs={"level_id": self.level1.id}),
            payload,
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("served question", str(response.data["detail"]).lower())

    def test_submit_calculates_score_unlocks_next_level_and_awards_badge(self):
        attempt_id, questions = self._start_attempt()
        by_id = {q["id"]: q for q in questions}
        answers = [
            {"question_id": self.q1.id, "selected_option": "A"},
            {"question_id": self.q2.id, "selected_option": "B"},
        ]
        # Ensure only served question ids are sent, preserving backend attempt integrity.
        answers = [a for a in answers if a["question_id"] in by_id]

        response = self.client.post(
            reverse("level-submit", kwargs={"level_id": self.level1.id}),
            {"attempt_id": attempt_id, "answers": answers},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["score"], 100)
        self.assertTrue(response.data["passed"])

        progress_level1 = UserProgress.objects.get(user=self.user, level=self.level1)
        progress_level2 = UserProgress.objects.get(user=self.user, level=self.level2)
        self.assertTrue(progress_level1.completed)
        self.assertEqual(progress_level1.best_score, 100)
        self.assertTrue(progress_level2.unlocked)
        self.assertTrue(UserBadge.objects.filter(user=self.user, badge__code="first_win").exists())

    def test_level_with_easy_medium_hard_requires_all_sections_to_complete(self):
        tri_level = Level.objects.create(order=3, title="Tri", pass_score=50, question_count=1, is_active=True)
        Question.objects.create(
            level=tri_level,
            prompt="E",
            option_a="a",
            option_b="b",
            correct_option="A",
            fraud_type=FraudType.PHISHING,
            explanation="e",
            difficulty=Question.Difficulty.EASY,
            is_active=True,
        )
        Question.objects.create(
            level=tri_level,
            prompt="M",
            option_a="a",
            option_b="b",
            correct_option="A",
            fraud_type=FraudType.PHISHING,
            explanation="e",
            difficulty=Question.Difficulty.MEDIUM,
            is_active=True,
        )
        Question.objects.create(
            level=tri_level,
            prompt="H",
            option_a="a",
            option_b="b",
            correct_option="A",
            fraud_type=FraudType.PHISHING,
            explanation="e",
            difficulty=Question.Difficulty.HARD,
            is_active=True,
        )
        UserProgress.objects.create(user=self.user, level=tri_level, unlocked=True)

        def play_once(diff):
            qres = self.client.get(
                reverse("level-questions", kwargs={"level_id": tri_level.id}),
                {"difficulty": diff},
            )
            self.assertEqual(qres.status_code, status.HTTP_200_OK)
            attempt_id = qres.data["attempt_id"]
            question = qres.data["questions"][0]
            sres = self.client.post(
                reverse("level-submit", kwargs={"level_id": tri_level.id}),
                {
                    "attempt_id": attempt_id,
                    "answers": [{"question_id": question["id"], "selected_option": "A"}],
                },
                format="json",
            )
            self.assertEqual(sres.status_code, status.HTTP_200_OK)
            return sres.data

        easy_result = play_once(Question.Difficulty.EASY)
        self.assertTrue(easy_result["attempt_passed"])
        self.assertFalse(easy_result["level_completed"])
        self.assertIn(Question.Difficulty.MEDIUM, easy_result["remaining_difficulties"])
        self.assertIn(Question.Difficulty.HARD, easy_result["remaining_difficulties"])

        blocked_hard = self.client.get(
            reverse("level-questions", kwargs={"level_id": tri_level.id}),
            {"difficulty": Question.Difficulty.HARD},
        )
        self.assertEqual(blocked_hard.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("complete medium section first", str(blocked_hard.data["detail"]).lower())

        medium_result = play_once(Question.Difficulty.MEDIUM)
        self.assertTrue(medium_result["attempt_passed"])
        self.assertFalse(medium_result["level_completed"])
        self.assertIn(Question.Difficulty.HARD, medium_result["remaining_difficulties"])

        hard_result = play_once(Question.Difficulty.HARD)
        self.assertTrue(hard_result["attempt_passed"])
        self.assertTrue(hard_result["level_completed"])

        tri_progress = UserProgress.objects.get(user=self.user, level=tri_level)
        self.assertTrue(tri_progress.completed)


class LeaderboardAnalyticsTests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.user_a = User.objects.create_user(username="alpha", password="StrongPass123!")
        self.user_b = User.objects.create_user(username="beta", password="StrongPass123!")

        self.level1 = Level.objects.create(order=1, title="L1", pass_score=60, question_count=2, is_active=True)

        UserProgress.objects.create(
            user=self.user_a,
            level=self.level1,
            unlocked=True,
            completed=True,
            best_score=90,
            latest_score=90,
            failed_fraud_counts={"phishing": 2, "otp_scam": 1},
        )
        UserProgress.objects.create(
            user=self.user_b,
            level=self.level1,
            unlocked=True,
            completed=True,
            best_score=70,
            latest_score=70,
            failed_fraud_counts={"phishing": 1},
        )

        LevelAttempt.objects.create(
            user=self.user_a,
            level=self.level1,
            difficulty=Question.Difficulty.EASY,
            question_ids=[1, 2],
            status=LevelAttempt.Status.SUBMITTED,
            score=90,
            submitted_at=timezone.now(),
        )
        LevelAttempt.objects.create(
            user=self.user_b,
            level=self.level1,
            difficulty=Question.Difficulty.EASY,
            question_ids=[1, 2],
            status=LevelAttempt.Status.SUBMITTED,
            score=70,
            submitted_at=timezone.now(),
        )

        self.client.force_authenticate(self.user_a)

    def test_top10_endpoint_returns_ranked_players(self):
        response = self.client.get(reverse("leaderboard-top10"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 2)
        self.assertEqual(response.data["results"][0]["username"], "alpha")
        self.assertEqual(response.data["results"][0]["rank"], 1)

    def test_global_analytics_has_failed_type_and_level_average(self):
        response = self.client.get(reverse("analytics-global"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["most_failed_fraud_type"], "phishing")
        self.assertGreaterEqual(len(response.data["average_score_per_level"]), 1)
        self.assertGreaterEqual(len(response.data["top_10_players"]), 1)


class FraudAiPredictionApiTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="aiuser", password="StrongPass123!")
        self.client.force_authenticate(self.user)

    @patch("core.views.predict_fraud_type")
    def test_predict_endpoint_returns_predicted_category(self, mock_predict):
        mock_predict.return_value = {
            "predicted_fraud_type": "otp_scam",
            "probabilities": {"otp_scam": 0.91, "phishing": 0.09},
        }
        response = self.client.post(
            reverse("ai-predict-fraud-type"),
            {"message": "Share OTP now to unblock account"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["predicted_fraud_type"], "otp_scam")
        self.assertEqual(response.data["verdict"], "fraud")
        self.assertIn("fraud", response.data["description"].lower())

    @patch("core.views.predict_fraud_type")
    def test_predict_endpoint_accepts_uploaded_text_file(self, mock_predict):
        mock_predict.return_value = {
            "predicted_fraud_type": "phishing",
            "probabilities": {"phishing": 0.88, "otp_scam": 0.12},
        }
        uploaded = SimpleUploadedFile(
            "suspicious.txt",
            b"Urgent: click this link to verify your bank account now.",
            content_type="text/plain",
        )

        response = self.client.post(
            reverse("ai-predict-fraud-type"),
            {"file": uploaded},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["predicted_fraud_type"], "phishing")
        self.assertEqual(response.data["verdict"], "fraud")

    def test_predict_endpoint_rejects_unsupported_file_type(self):
        uploaded = SimpleUploadedFile(
            "invoice.png",
            b"\x89PNG",
            content_type="image/png",
        )
        response = self.client.post(
            reverse("ai-predict-fraud-type"),
            {"file": uploaded},
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("core.views.predict_fraud_type")
    @patch("core.views.FraudTypePredictionView._extract_message_from_upload")
    def test_predict_endpoint_accepts_uploaded_pdf(self, mock_extract, mock_predict):
        mock_extract.return_value = "Urgent payment request from unknown sender."
        mock_predict.return_value = {
            "predicted_fraud_type": "phishing",
            "probabilities": {"phishing": 0.77, "otp_scam": 0.23},
        }
        uploaded = SimpleUploadedFile(
            "sample.pdf",
            b"%PDF-1.4 mock-content",
            content_type="application/pdf",
        )
        response = self.client.post(
            reverse("ai-predict-fraud-type"),
            {"file": uploaded},
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["predicted_fraud_type"], "phishing")
        self.assertEqual(response.data["verdict"], "fraud")

    @patch("core.views.predict_fraud_type")
    def test_predict_endpoint_can_return_safe_verdict_on_low_confidence(self, mock_predict):
        mock_predict.return_value = {
            "predicted_fraud_type": "phishing",
            "probabilities": {"phishing": 0.41, "otp_scam": 0.34, "upi_scam": 0.25},
        }
        response = self.client.post(
            reverse("ai-predict-fraud-type"),
            {"message": "Meeting starts at 10 AM, see you there."},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["verdict"], "safe")
        self.assertEqual(response.data["predicted_fraud_type"], "safe")
        self.assertIn("safe", response.data["description"].lower())

    @patch("core.views.predict_fraud_type")
    def test_predict_endpoint_keeps_benign_today_plus_link_message_safe(self, mock_predict):
        mock_predict.return_value = {
            "predicted_fraud_type": "phishing",
            "probabilities": {"phishing": 0.39, "otp_scam": 0.33, "upi_scam": 0.2},
        }
        response = self.client.post(
            reverse("ai-predict-fraud-type"),
            {"message": "Meeting moved to today 5 PM. Join via https://meet.google.com/abc-defg-hij"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["verdict"], "safe")
        self.assertEqual(response.data["predicted_fraud_type"], "safe")

    @patch("core.views.predict_fraud_type")
    def test_predict_endpoint_marks_obvious_kyc_link_scam_as_fraud(self, mock_predict):
        mock_predict.return_value = {
            "predicted_fraud_type": "phishing",
            "probabilities": {"phishing": 0.22, "kyc_fraud": 0.21, "otp_scam": 0.19},
        }
        response = self.client.post(
            reverse("ai-predict-fraud-type"),
            {
                "message": (
                    "Dear Customer, your SBI account will be blocked today. "
                    "Update KYC immediately: http://sbi-verify-now.com"
                )
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["verdict"], "fraud")
        self.assertIn("suspicious link", response.data["description"].lower())

    @patch("core.views.predict_fraud_type")
    def test_predict_endpoint_marks_lottery_claim_link_message_as_fraud(self, mock_predict):
        mock_predict.return_value = {
            "predicted_fraud_type": "phishing",
            "probabilities": {"phishing": 0.33, "investment_fraud": 0.31, "otp_scam": 0.2},
        }
        response = self.client.post(
            reverse("ai-predict-fraud-type"),
            {
                "message": (
                    "Congratulations! You won ₹5,00,000. "
                    "Claim here: http://lottery-india-win.com"
                )
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["verdict"], "fraud")
        self.assertIn("suspicious link", response.data["description"].lower())

    @patch("core.views.predict_fraud_type")
    def test_predict_endpoint_marks_rto_challan_domain_message_as_fraud(self, mock_predict):
        mock_predict.return_value = {
            "predicted_fraud_type": "phishing",
            "probabilities": {"phishing": 0.37, "upi_scam": 0.31, "kyc_fraud": 0.18},
        }
        response = self.client.post(
            reverse("ai-predict-fraud-type"),
            {
                "message": (
                    "Your vehicle has a pending RTO challan. "
                    "Pay fine immediately: [rto-fine-gov.in]"
                )
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["verdict"], "fraud")
        self.assertIn("fraud", response.data["description"].lower())


class AdaptiveAndWifiApiTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="wifiuser", password="StrongPass123!")
        self.client.force_authenticate(self.user)

    def test_adaptive_difficulty_recommendation(self):
        response = self.client.post(
            reverse("ai-adaptive-difficulty"),
            {
                "current_difficulty": "easy",
                "accuracy": 90,
                "avg_response_time_ms": 7000,
                "weak_categories": ["phishing"],
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["recommended_difficulty"], "medium")

    def test_wifi_analyze_creates_log(self):
        response = self.client.post(
            reverse("wifi-analyze"),
            {
                "ssid": "Free_Airport_WiFi",
                "security_type": "open",
                "is_public": True,
                "is_hidden": True,
                "signal_strength": -40,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn(response.data["risk_level"], {"suspicious", "high_risk"})


class AdminApisTests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.admin_user = User.objects.create_user(
            username="adminuser",
            password="StrongPass123!",
            role="admin",
        )
        self.student_user = User.objects.create_user(username="studentuser", password="StrongPass123!")
        self.level = Level.objects.create(order=1, title="L1", pass_score=60, question_count=1, is_active=True)

    def test_admin_dashboard_requires_admin_role(self):
        self.client.force_authenticate(self.student_user)
        denied = self.client.get(reverse("admin-dashboard"))
        self.assertEqual(denied.status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(self.admin_user)
        allowed = self.client.get(reverse("admin-dashboard"))
        self.assertEqual(allowed.status_code, status.HTTP_200_OK)

    def test_admin_can_create_scenario(self):
        self.client.force_authenticate(self.admin_user)
        response = self.client.post(
            reverse("admin-scenarios"),
            {
                "level": self.level.id,
                "prompt": "You receive an urgent OTP call.",
                "option_a": "Share OTP",
                "option_b": "Refuse and verify official channels",
                "option_c": "",
                "option_d": "",
                "correct_option": "B",
                "fraud_type": FraudType.OTP_SCAM,
                "explanation": "Never share OTP.",
                "difficulty": "easy",
                "is_active": True,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
