from fraud_detection.utils.scoring import clamp_score, score_to_status


def detect_wifi(payload, rules):
    reasons = []
    score = 0

    ssid = (payload.get("ssid") or "").strip().lower()
    security = (payload.get("security") or "").strip().lower()

    if not security or security == "open":
        score += 25
        reasons.append("Unsecured network")
    elif security == "wep":
        score += 25
        reasons.append("Weak encryption")

    suspicious_terms = rules.get("suspicious_wifi", [])
    if any(term in ssid for term in suspicious_terms):
        score += 20
        reasons.append("Suspicious SSID")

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
