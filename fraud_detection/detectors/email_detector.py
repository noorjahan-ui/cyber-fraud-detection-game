from fraud_detection.utils.parser import extract_domains, extract_urls, get_domain_from_email
from fraud_detection.utils.scoring import clamp_score, score_to_status


def detect_email(payload, rules):
    reasons = []
    score = 0

    sender = (payload.get("from") or "").strip()
    subject = (payload.get("subject") or "").strip()
    body = (payload.get("body") or "").strip()
    combined = f"{subject}\n{body}".lower()

    keywords = rules.get("keywords", [])
    for keyword in keywords:
        if keyword.lower() in combined:
            score += 20
            reasons.append("Suspicious login keyword")
            break

    urls = extract_urls(combined)
    domains = extract_domains(combined)
    shorteners = set(rules.get("shorteners", []))
    safe_domains = set(rules.get("safe_domains", []))
    bank_domains = set(rules.get("bank_domains", []))

    if any(any(short in url for short in shorteners) for url in urls):
        score += 30
        reasons.append("Phishing link detected")

    sender_domain = get_domain_from_email(sender)
    if sender_domain and sender_domain not in safe_domains:
        if bank_domains and sender_domain not in bank_domains:
            score += 20
            reasons.append("Unknown sender domain")

    for domain in domains:
        if domain not in safe_domains and domain not in bank_domains:
            score += 20
            reasons.append("Unknown link domain")
            break

    if sender_domain and domains and sender_domain not in domains:
        score += 20
        reasons.append("Sender domain mismatch")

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
