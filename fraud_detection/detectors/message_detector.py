from fraud_detection.utils.parser import extract_urls, extract_domains
from fraud_detection.utils.scoring import clamp_score, score_to_status


def detect_message(payload, rules):
    reasons = []
    score = 0

    message = (payload.get("message") or "").strip().lower()
    if not message:
        return {"fraud_score": 0, "status": "safe", "reasons": ["Empty message"]}

    patterns = [
        "you won",
        "claim reward",
        "verify otp",
        "account blocked",
        "bank alert",
    ]
    for pattern in patterns:
        if pattern in message:
            score += 20
            reasons.append("Suspicious keyword detected")
            break

    urls = extract_urls(message)
    domains = extract_domains(message)
    shorteners = set(rules.get("shorteners", []))
    if any(any(short in url for short in shorteners) for url in urls):
        score += 30
        reasons.append("Suspicious link detected")

    if domains:
        score += 20
        reasons.append("External link present")

    score = clamp_score(score)
    return {"fraud_score": score, "status": score_to_status(score), "reasons": _dedupe(reasons)}


def _dedupe(items):
    seen = set()
    output = []
    for item in items:
        if item not in seen:
            seen.add(item)
            output.append(item)
    return output
