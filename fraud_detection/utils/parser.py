import re
from urllib.parse import urlparse


URL_REGEX = re.compile(r"(https?://[^\s]+|www\.[^\s]+)", re.IGNORECASE)
DOMAIN_REGEX = re.compile(r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b", re.IGNORECASE)


def extract_urls(text):
    if not text:
        return []
    matches = URL_REGEX.findall(text)
    return [m.strip(").,]}>\"'") for m in matches]


def extract_domains(text):
    if not text:
        return []
    domains = set(DOMAIN_REGEX.findall(text))
    for url in extract_urls(text):
        parsed = urlparse(url if url.startswith("http") else f"http://{url}")
        if parsed.netloc:
            domains.add(parsed.netloc.lower())
    return sorted(domains)


def get_domain_from_email(email):
    if not email or "@" not in email:
        return ""
    return email.split("@")[-1].strip().lower()
