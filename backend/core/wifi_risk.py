def _ssid_flags(ssid):
    value = (ssid or "").lower()
    flags = []
    suspicious_terms = ("free", "public", "airport", "hotel", "wifi", "guest")
    if any(term in value for term in suspicious_terms):
        flags.append("generic_public_ssid_pattern")
    if value.count("_") >= 3 or value.count("-") >= 3:
        flags.append("obfuscated_ssid_pattern")
    return flags


def assess_wifi_risk(payload):
    security_type = payload["security_type"]
    is_public = payload["is_public"]
    is_hidden = payload["is_hidden"]
    signal_strength = payload["signal_strength"]
    ssid = payload["ssid"]

    score = 0
    factors = []

    if security_type == "open":
        score += 55
        factors.append("Open network without encryption.")
    elif security_type == "wep":
        score += 45
        factors.append("WEP encryption is outdated and weak.")
    elif security_type == "wpa":
        score += 30
        factors.append("WPA may be vulnerable compared to WPA2/WPA3.")
    elif security_type == "wpa2":
        score += 10
    elif security_type == "wpa3":
        score += 0

    if is_public:
        score += 20
        factors.append("Public network increases MITM and sniffing risk.")
    if is_hidden:
        score += 10
        factors.append("Hidden SSID can be used by rogue access points.")
    if signal_strength >= -45 and is_public:
        score += 10
        factors.append("Very strong public signal may indicate nearby fake hotspot.")

    for flag in _ssid_flags(ssid):
        score += 8
        factors.append(flag.replace("_", " "))

    if score >= 70:
        risk_level = "high_risk"
    elif score >= 35:
        risk_level = "suspicious"
    else:
        risk_level = "safe"

    confidence = min(round(0.55 + (score / 150), 2), 0.99)
    explanation = (
        "Configuration resembles a potentially unsafe WiFi network."
        if risk_level != "safe"
        else "Network profile appears reasonably secure."
    )
    tips = [
        "Avoid banking or payment activity on unknown WiFi.",
        "Use a trusted VPN on public networks.",
        "Disable auto-connect and forget untrusted SSIDs.",
        "Prefer WPA2/WPA3 protected networks.",
    ]

    return {
        "risk_level": risk_level,
        "confidence_score": confidence,
        "risk_factors": factors,
        "explanation": explanation,
        "prevention_tips": tips,
    }
