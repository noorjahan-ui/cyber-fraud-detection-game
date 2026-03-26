from fraud_detection.utils.scoring import clamp_score, score_to_status


SCRIPT_SNIPPETS = [b"<script", b"powershell", b"cmd.exe", b"wscript", b"cscript"]


def detect_file(uploaded, rules):
    reasons = []
    score = 0

    filename = (uploaded.filename or "").lower()
    extension = ""
    if "." in filename:
        extension = filename.rsplit(".", 1)[-1]

    dangerous = set(rules.get("dangerous_files", []))
    if extension and extension in dangerous:
        score += 50
        reasons.append("Suspicious file extension")

    content = uploaded.file.read() or b""
    for snippet in SCRIPT_SNIPPETS:
        if snippet in content.lower():
            score += 30
            reasons.append("Possible malware file")
            break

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
