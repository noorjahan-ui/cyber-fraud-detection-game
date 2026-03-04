from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from django.db import transaction

from core.models import Badge, FraudType, Level, Question, UserBadge, UserProgress


LEVELS = [
    {
        "order": 1,
        "title": "Basic Awareness",
        "description": "Identify obvious scam signals in day-to-day messages.",
        "time_limit_sec": 120,
        "pass_score": 60,
        "question_count": 5,
    },
    {
        "order": 2,
        "title": "Common Scams",
        "description": "Spot OTP, KYC, and UPI fraud patterns.",
        "time_limit_sec": 140,
        "pass_score": 65,
        "question_count": 5,
    },
    {
        "order": 3,
        "title": "Financial Frauds",
        "description": "Detect higher-risk payment and investment fraud attempts.",
        "time_limit_sec": 150,
        "pass_score": 70,
        "question_count": 5,
    },
    {
        "order": 4,
        "title": "Advanced Attacks",
        "description": "Recognize malware, impersonation, and social engineering.",
        "time_limit_sec": 160,
        "pass_score": 70,
        "question_count": 5,
    },
    {
        "order": 5,
        "title": "Real Simulation",
        "description": "Scenario-based final challenge with mixed fraud vectors.",
        "time_limit_sec": 180,
        "pass_score": 75,
        "question_count": 5,
    },
]


QUESTIONS = {
    1: [
        {
            "prompt": "You receive: 'You won a lottery, send bank details now.'",
            "option_a": "Safe",
            "option_b": "Fraud",
            "correct_option": "B",
            "fraud_type": FraudType.PHISHING,
            "difficulty": Question.Difficulty.EASY,
            "explanation": "Unsolicited prize claims requesting financial details are scams.",
        },
        {
            "prompt": "Your bank app asks you to confirm login from a new device.",
            "option_a": "Likely safe if from official app",
            "option_b": "Always fraud",
            "correct_option": "A",
            "fraud_type": FraudType.IMPERSONATION,
            "difficulty": Question.Difficulty.EASY,
            "explanation": "Official app security prompts can be legitimate; verify in-app only.",
        },
        {
            "prompt": "A caller asks for OTP to 'cancel' a charge.",
            "option_a": "Share OTP immediately",
            "option_b": "Never share OTP",
            "correct_option": "B",
            "fraud_type": FraudType.OTP_SCAM,
            "difficulty": Question.Difficulty.MEDIUM,
            "explanation": "OTP is confidential. Legitimate staff never ask for it.",
        },
        {
            "prompt": "You manually typed your bank URL and checked the lock icon.",
            "option_a": "Safe practice",
            "option_b": "Unsafe practice",
            "correct_option": "A",
            "fraud_type": FraudType.PHISHING,
            "difficulty": Question.Difficulty.EASY,
            "explanation": "Manual URL entry plus HTTPS/domain checks reduce phishing risk.",
        },
        {
            "prompt": "A text asks to click a shortened link to update KYC.",
            "option_a": "Fraud",
            "option_b": "Safe",
            "correct_option": "A",
            "fraud_type": FraudType.KYC_FRAUD,
            "difficulty": Question.Difficulty.HARD,
            "explanation": "KYC updates should be done only in official channels, not unknown links.",
        },
    ],
    2: [
        {
            "prompt": "A UPI collect request arrives from an unknown name.",
            "option_a": "Approve quickly",
            "option_b": "Decline and verify",
            "correct_option": "B",
            "fraud_type": FraudType.UPI_SCAM,
            "difficulty": Question.Difficulty.EASY,
            "explanation": "Unknown UPI collect requests are a common fraud vector.",
        },
        {
            "prompt": "Google result shows a random support number asking card PIN.",
            "option_a": "Continue call",
            "option_b": "Hang up, use official number",
            "correct_option": "B",
            "fraud_type": FraudType.IMPERSONATION,
            "difficulty": Question.Difficulty.MEDIUM,
            "explanation": "Fraudsters post fake support contacts; never share PIN/CVV.",
        },
        {
            "prompt": "Bank SMS says 'maintenance at 2AM', no links or actions.",
            "option_a": "Potentially normal",
            "option_b": "Always phishing",
            "correct_option": "A",
            "fraud_type": FraudType.PHISHING,
            "difficulty": Question.Difficulty.EASY,
            "explanation": "Informational notices without credential/payment requests can be normal.",
        },
        {
            "prompt": "Message claims your account will freeze unless KYC is updated now.",
            "option_a": "Urgency means genuine",
            "option_b": "Urgency is a scam sign",
            "correct_option": "B",
            "fraud_type": FraudType.KYC_FRAUD,
            "difficulty": Question.Difficulty.MEDIUM,
            "explanation": "Scams exploit panic and urgency to force risky actions.",
        },
        {
            "prompt": "You get an APK over chat promising cashback on install.",
            "option_a": "Install now",
            "option_b": "Reject and delete",
            "correct_option": "B",
            "fraud_type": FraudType.APK_MALWARE,
            "difficulty": Question.Difficulty.HARD,
            "explanation": "Untrusted APKs can install malware and steal credentials.",
        },
    ],
    3: [
        {
            "prompt": "Investment app promises guaranteed 2x returns in 7 days.",
            "option_a": "High chance of fraud",
            "option_b": "Legitimate wealth product",
            "correct_option": "A",
            "fraud_type": FraudType.INVESTMENT,
            "difficulty": Question.Difficulty.MEDIUM,
            "explanation": "Guaranteed high returns are a key investment fraud indicator.",
        },
        {
            "prompt": "Caller claims to be from RBI and asks ATM PIN verification.",
            "option_a": "Share PIN",
            "option_b": "Never share PIN",
            "correct_option": "B",
            "fraud_type": FraudType.OTP_SCAM,
            "difficulty": Question.Difficulty.EASY,
            "explanation": "No regulator asks for PIN/OTP/CVV.",
        },
        {
            "prompt": "Refund link asks for full card number, CVV, OTP.",
            "option_a": "Fraud",
            "option_b": "Safe refund process",
            "correct_option": "A",
            "fraud_type": FraudType.PHISHING,
            "difficulty": Question.Difficulty.MEDIUM,
            "explanation": "Refunds never require OTP/PIN sharing via unknown links.",
        },
        {
            "prompt": "A known contact requests urgent money but avoids verification.",
            "option_a": "Potential account takeover scam",
            "option_b": "Always genuine",
            "correct_option": "A",
            "fraud_type": FraudType.IMPERSONATION,
            "difficulty": Question.Difficulty.HARD,
            "explanation": "Compromised accounts often run urgent payment scams.",
        },
        {
            "prompt": "You enabled transaction alerts and daily spend limits.",
            "option_a": "Good safety practice",
            "option_b": "No security value",
            "correct_option": "A",
            "fraud_type": FraudType.UPI_SCAM,
            "difficulty": Question.Difficulty.EASY,
            "explanation": "Alerts and limits reduce fraud impact.",
        },
    ],
    4: [
        {
            "prompt": "A remote support caller asks to install a screen-share app.",
            "option_a": "Refuse",
            "option_b": "Proceed if confident",
            "correct_option": "A",
            "fraud_type": FraudType.IMPERSONATION,
            "difficulty": Question.Difficulty.MEDIUM,
            "explanation": "Screen-sharing enables account takeover and unauthorized payments.",
        },
        {
            "prompt": "Email domain is visually similar: payrnents-bank.com",
            "option_a": "Legitimate domain",
            "option_b": "Lookalike phishing domain",
            "correct_option": "B",
            "fraud_type": FraudType.PHISHING,
            "difficulty": Question.Difficulty.HARD,
            "explanation": "Lookalike domains are common phishing tactics.",
        },
        {
            "prompt": "Police impersonator demands immediate QR payment to avoid arrest.",
            "option_a": "Pay instantly",
            "option_b": "Refuse and verify through official channels",
            "correct_option": "B",
            "fraud_type": FraudType.IMPERSONATION,
            "difficulty": Question.Difficulty.HARD,
            "explanation": "Law enforcement does not collect fines by random QR over phone.",
        },
        {
            "prompt": "You only install finance apps from official stores.",
            "option_a": "Safe practice",
            "option_b": "Unsafe practice",
            "correct_option": "A",
            "fraud_type": FraudType.APK_MALWARE,
            "difficulty": Question.Difficulty.EASY,
            "explanation": "Official stores reduce malware risk compared to side-loading APKs.",
        },
        {
            "prompt": "A message offers money for forwarding OTPs 'for testing'.",
            "option_a": "Fraud",
            "option_b": "Safe side gig",
            "correct_option": "A",
            "fraud_type": FraudType.OTP_SCAM,
            "difficulty": Question.Difficulty.MEDIUM,
            "explanation": "OTP sharing enables unauthorized logins and transactions.",
        },
    ],
    5: [
        {
            "prompt": "Sim swap warning appears after many OTP failures.",
            "option_a": "Ignore",
            "option_b": "Contact telecom and bank immediately",
            "correct_option": "B",
            "fraud_type": FraudType.OTP_SCAM,
            "difficulty": Question.Difficulty.HARD,
            "explanation": "Rapid response can prevent full account compromise.",
        },
        {
            "prompt": "Unknown sender shares UPI QR and says scanning will receive money.",
            "option_a": "Scan to receive",
            "option_b": "Do not scan unknown QR",
            "correct_option": "B",
            "fraud_type": FraudType.UPI_SCAM,
            "difficulty": Question.Difficulty.MEDIUM,
            "explanation": "Scanning can authorize payment out, not money in.",
        },
        {
            "prompt": "You verify sender domain, app source, and callback number independently.",
            "option_a": "Strong anti-fraud behavior",
            "option_b": "Unnecessary",
            "correct_option": "A",
            "fraud_type": FraudType.PHISHING,
            "difficulty": Question.Difficulty.EASY,
            "explanation": "Independent verification blocks many impersonation attempts.",
        },
        {
            "prompt": "A fake KYC app asks camera, SMS, and accessibility permissions.",
            "option_a": "Allow all",
            "option_b": "Reject and uninstall",
            "correct_option": "B",
            "fraud_type": FraudType.APK_MALWARE,
            "difficulty": Question.Difficulty.HARD,
            "explanation": "Overreaching permissions are a red flag for spyware/fraud tools.",
        },
        {
            "prompt": "You report suspicious numbers/links to cybercrime portal.",
            "option_a": "Useful defense step",
            "option_b": "Waste of time",
            "correct_option": "A",
            "fraud_type": FraudType.IMPERSONATION,
            "difficulty": Question.Difficulty.MEDIUM,
            "explanation": "Reporting helps response teams and reduces spread.",
        },
    ],
}

BADGES = [
    {
        "code": "first_win",
        "name": "First Win",
        "description": "Pass your first level.",
        "min_score": 60,
        "min_completed_levels": 1,
    },
    {
        "code": "fraud_fighter",
        "name": "Fraud Fighter",
        "description": "Complete 3 levels with strong scores.",
        "min_score": 70,
        "min_completed_levels": 3,
    },
    {
        "code": "cyber_guardian",
        "name": "Cyber Guardian",
        "description": "Complete all levels with high performance.",
        "min_score": 80,
        "min_completed_levels": 5,
    },
]


class Command(BaseCommand):
    help = "Seed default cyber fraud game levels and questions."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete existing levels/questions before seeding.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if options["reset"]:
            Question.objects.all().delete()
            Level.objects.all().delete()
            self.stdout.write(self.style.WARNING("Existing levels/questions deleted."))

        level_map = {}
        for payload in LEVELS:
            level, _ = Level.objects.update_or_create(
                order=payload["order"],
                defaults=payload,
            )
            level_map[payload["order"]] = level

        processed_count = 0
        for level_order, rows in QUESTIONS.items():
            level = level_map[level_order]
            for row in rows:
                Question.objects.update_or_create(
                    level=level,
                    prompt=row["prompt"],
                    defaults={
                        "option_a": row["option_a"],
                        "option_b": row["option_b"],
                        "option_c": row.get("option_c", ""),
                        "option_d": row.get("option_d", ""),
                        "correct_option": row["correct_option"],
                        "fraud_type": row["fraud_type"],
                        "difficulty": row["difficulty"],
                        "explanation": row["explanation"],
                        "is_active": True,
                    },
                )
                processed_count += 1

        for badge_payload in BADGES:
            Badge.objects.update_or_create(
                code=badge_payload["code"],
                defaults=badge_payload,
            )

        User = get_user_model()
        for user in User.objects.all():
            completed_rows = UserProgress.objects.filter(user=user, completed=True)
            completed_count = completed_rows.count()
            if completed_count == 0:
                continue

            best_completed_score = completed_rows.order_by("-best_score").values_list("best_score", flat=True).first() or 0
            for badge in Badge.objects.all():
                eligible = completed_count >= badge.min_completed_levels and best_completed_score >= badge.min_score
                if eligible:
                    UserBadge.objects.get_or_create(user=user, badge=badge)

        self.stdout.write(
            self.style.SUCCESS(
                (
                    f"Seed complete. Levels: {Level.objects.count()} | "
                    f"Questions processed: {processed_count} | "
                    f"Badges: {Badge.objects.count()}"
                )
            )
        )
