"""
Small supervised dataset for initial NLP fraud-type classification.
Labels align with core.models.FraudType values.
"""

SAMPLE_MESSAGES = [
    ("Your KYC expired. Click this link now to update and avoid account suspension.", "kyc_fraud"),
    ("Complete KYC verification immediately by sharing Aadhaar and OTP.", "kyc_fraud"),
    ("Account blocked due to incomplete KYC. Open this short link to reactivate.", "kyc_fraud"),
    ("Share OTP to cancel suspicious transaction right now.", "otp_scam"),
    ("Bank executive asking for OTP to verify your account.", "otp_scam"),
    ("Provide one-time password to receive cashback reward.", "otp_scam"),
    ("Unknown UPI collect request of Rs 4999 approved accidentally?", "upi_scam"),
    ("Scan this QR code to receive money in your account.", "upi_scam"),
    ("Payment request from unknown UPI ID, approve quickly.", "upi_scam"),
    ("Guaranteed 3x return crypto investment in 10 days.", "investment_fraud"),
    ("Join premium stock tip group, double your money instantly.", "investment_fraud"),
    ("Risk-free forex investment with fixed monthly returns.", "investment_fraud"),
    ("Install this APK to update secure banking app.", "apk_malware"),
    ("Download attached app for reward points and login with bank account.", "apk_malware"),
    ("Use this unofficial APK for faster UPI transactions.", "apk_malware"),
    ("Dear customer, your account will be suspended, login here: secure-bank-login.biz", "phishing"),
    ("You won lottery prize, submit card details immediately.", "phishing"),
    ("Urgent: verify account credentials on this external website.", "phishing"),
    ("This is police cyber cell. Pay fine now via QR code or face arrest.", "impersonation"),
    ("Fake support call claiming to be RBI officer asking PIN details.", "impersonation"),
    ("Customer care agent asks remote access to fix your payment app.", "impersonation"),
]
