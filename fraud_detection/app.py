import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, UploadFile
from pydantic import BaseModel

from fraud_detection.detectors.email_detector import detect_email
from fraud_detection.detectors.file_detector import detect_file
from fraud_detection.detectors.message_detector import detect_message
from fraud_detection.detectors.wifi_detector import detect_wifi


BASE_DIR = Path(__file__).resolve().parent
RULES_PATH = BASE_DIR / "rules" / "fraud_rules.json"
LOG_PATH = BASE_DIR / "logs" / "fraud_log.json"

app = FastAPI(title="Fraud Detection Service", version="1.0.0")


class EmailPayload(BaseModel):
    from_: str | None = None
    subject: str | None = None
    body: str | None = None

    def to_detector_payload(self):
        return {"from": self.from_ or "", "subject": self.subject or "", "body": self.body or ""}


class MessagePayload(BaseModel):
    message: str


class WifiPayload(BaseModel):
    ssid: str
    security: str


def load_rules():
    if not RULES_PATH.exists():
        return {}
    with RULES_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def log_event(event):
    event["time"] = datetime.now(timezone.utc).isoformat()
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not LOG_PATH.exists():
        LOG_PATH.write_text("[]", encoding="utf-8")
    try:
        existing = json.loads(LOG_PATH.read_text(encoding="utf-8"))
        if not isinstance(existing, list):
            existing = []
    except json.JSONDecodeError:
        existing = []
    existing.append(event)
    LOG_PATH.write_text(json.dumps(existing, indent=2), encoding="utf-8")


@app.post("/fraud/email")
def fraud_email(payload: EmailPayload):
    rules = load_rules()
    result = detect_email(payload.to_detector_payload(), rules)
    log_event({"type": "email", "score": result["fraud_score"], "status": result["status"], "reasons": result["reasons"]})
    return result


@app.post("/fraud/message")
def fraud_message(payload: MessagePayload):
    rules = load_rules()
    result = detect_message(payload.model_dump(), rules)
    log_event({"type": "message", "score": result["fraud_score"], "status": result["status"], "reasons": result["reasons"]})
    return result


@app.post("/fraud/file")
def fraud_file(file: UploadFile = File(...)):
    rules = load_rules()
    result = detect_file(file, rules)
    log_event({"type": "file", "score": result["fraud_score"], "status": result["status"], "reasons": result["reasons"]})
    return result


@app.post("/fraud/wifi")
def fraud_wifi(payload: WifiPayload):
    rules = load_rules()
    result = detect_wifi(payload.model_dump(), rules)
    log_event({"type": "wifi", "score": result["fraud_score"], "status": result["status"], "reasons": result["reasons"]})
    return result
