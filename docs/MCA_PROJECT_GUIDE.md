# Cyber Fraud Detection Awareness Game with AI-Based Adaptive Learning and WiFi Fraud Detection System

## 1. System Architecture Diagram Description
- Client Layer: React SPA with JWT authentication and role-aware navigation.
- API Layer: Django REST Framework for auth, game engine, analytics, adaptive AI, WiFi risk analysis, and admin operations.
- Data Layer: PostgreSQL relational database with normalized user/game/scenario/wifi/audit entities.
- AI Layer:
  - Fraud text classifier (`core/ml/classifier.py`) for scam message category prediction.
  - Adaptive difficulty recommender (`core/adaptive.py`) based on accuracy and response time.
  - WiFi fraud scoring engine (`core/wifi_risk.py`) with explainable risk factors.
- Admin & Observability:
  - Django admin + custom admin APIs.
  - Audit logging in `AuditLog`.

## 2. Database Schema (Tables and Relationships)
- `core_user` (1) -> (M) `core_userprogress`, `core_levelattempt`, `core_userbadge`, `core_leaderboard`
- `core_level` (1) -> (M) `core_question`, `core_userprogress`, `core_levelattempt`
- `core_badge` (1) -> (M) `core_userbadge`
- `core_user` (1) -> (M) `core_wifiassessment`, `core_awarenessprediction`, `core_completioncertificate`
- `core_user` (1) -> (M) `core_auditlog` as actor

Key additional production entities:
- `WifiAssessment`: stores SSID metadata, risk level, confidence, explanation, prevention tips.
- `AwarenessPrediction`: stores predicted awareness level and reasons.
- `CompletionCertificate`: stores generated certificate number and score.
- `AuditLog`: immutable trace for key actions.

## 3. API Endpoint Structure
### Auth
- `POST /api/auth/register/`
- `POST /api/auth/login/`
- `POST /api/auth/refresh/`
- `GET /api/auth/me/`

### Game + Learning
- `GET /api/levels/`
- `GET /api/levels/{level_id}/questions/`
- `POST /api/levels/{level_id}/submit/`
- `GET /api/progress/me/`
- `GET /api/badges/me/`
- `GET /api/leaderboard/`
- `GET /api/leaderboard/top10/`
- `GET /api/analytics/me/`
- `GET /api/analytics/global/`

### AI
- `POST /api/ai/predict-fraud-type/`
- `POST /api/ai/adaptive-difficulty/`
- `GET /api/ai/awareness-level/`

### WiFi Fraud Detection
- `POST /api/wifi/analyze/`
- `GET /api/wifi/history/`

### Certificates
- `POST /api/certificates/generate/`

### Admin (role-protected)
- `GET /api/admin/dashboard/`
- `GET /api/admin/scenarios/`
- `POST /api/admin/scenarios/`
- `PUT /api/admin/scenarios/{question_id}/`
- `DELETE /api/admin/scenarios/{question_id}/`

## 4. Sample ML Model Logic
### Adaptive Difficulty
- Inputs: `current_difficulty`, `accuracy`, `avg_response_time_ms`, `weak_categories`.
- Rules:
  - Accuracy >= 85 and avg response <= 8s: increase difficulty.
  - Accuracy < 50 or avg response > 20s: decrease difficulty.
  - Otherwise: keep same; target weak categories.

### WiFi Risk Classification
- Features: security type, public/private, hidden network, signal strength, SSID pattern flags.
- Output:
  - `safe`
  - `suspicious`
  - `high_risk`
- Returns explanation + prevention tips + confidence score.

## 5. Folder Structure (React + Django)
```text
cyberfraudgame/
  backend/
    config/
    core/
      migrations/
      ml/
      adaptive.py
      wifi_risk.py
      models.py
      serializers.py
      views.py
      urls.py
      permissions.py
    requirements.txt
  frontend/
    src/
      api/
      auth/
      components/
      pages/
        Dashboard.jsx
        LevelPlay.jsx
        FraudAiCheck.jsx
        WifiCheck.jsx
        AdminPanel.jsx
  docs/
    MCA_PROJECT_GUIDE.md
```

## 6. Security Measures Implemented
- JWT access/refresh authentication.
- Django secure password hashing.
- Role-based admin access with `IsAdminRole`.
- Env-driven CORS and CSRF trusted origins.
- HTTPS and secure-cookie production settings.
- Security headers, HSTS, clickjacking prevention.
- Input validation via DRF serializers.
- Audit trail for sensitive operations.

## 7. Future Enhancements
- Real-time adaptive questioning with reinforcement learning.
- Rich analytics charts using a dedicated BI layer.
- Certificate PDF rendering and verification QR.
- Enterprise SSO and fine-grained permissions.
- SIEM integration and anomaly alerting.

## 8. Viva Questions and Answers
1. Why DRF + JWT for this system?
   - Stateless API suitable for React + scalable deployment.
2. Why PostgreSQL?
   - Strong relational integrity and analytics-friendly querying.
3. How is adaptive learning achieved?
   - Performance metrics drive dynamic difficulty recommendation.
4. How is WiFi risk explained to users?
   - Risk factors + confidence + prevention tips in every response.
5. How is admin security enforced?
   - Custom role permission plus authentication checks.
6. How do you track data changes?
   - `AuditLog` records actor, action, entity, and metadata.
7. How is user awareness measured?
   - Aggregated score and completion trend mapped to awareness level.
8. How does the project remain scalable?
   - Stateless APIs, normalized schema, modular services.
9. How are wrong answers converted into learning?
   - Explanations and prevention guidance per scenario.
10. How can this move to industry use?
    - Add SIEM integration, advanced model lifecycle, and governance controls.

## 9. Real-World Applications
- Campus cyber awareness labs.
- Bank anti-fraud customer education.
- Corporate phishing readiness training.
- Public WiFi risk self-assessment tools.
- Government digital safety literacy initiatives.
