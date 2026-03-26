def score_to_status(score):
    if score >= 61:
        return "fraud"
    if score >= 31:
        return "suspicious"
    return "safe"


def clamp_score(score):
    return max(0, int(score))
