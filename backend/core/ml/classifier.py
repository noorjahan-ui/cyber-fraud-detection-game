from pathlib import Path

from django.conf import settings

from .training_data import SAMPLE_MESSAGES


MODEL_DIR = Path(settings.BASE_DIR) / "core" / "ml" / "artifacts"
MODEL_PATH = MODEL_DIR / "fraud_classifier.joblib"


class MissingMlDependencyError(RuntimeError):
    pass


def _import_ml_dependencies():
    try:
        import joblib
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import Pipeline
    except Exception as exc:
        raise MissingMlDependencyError(
            "scikit-learn and joblib are required. Install with: "
            "pip install scikit-learn joblib"
        ) from exc
    return joblib, Pipeline, TfidfVectorizer, LogisticRegression


def train_and_save_model():
    joblib, Pipeline, TfidfVectorizer, LogisticRegression = _import_ml_dependencies()

    texts = [row[0] for row in SAMPLE_MESSAGES]
    labels = [row[1] for row in SAMPLE_MESSAGES]

    pipeline = Pipeline(
        [
            ("tfidf", TfidfVectorizer(ngram_range=(1, 2), lowercase=True, stop_words="english")),
            ("clf", LogisticRegression(max_iter=1000)),
        ]
    )
    pipeline.fit(texts, labels)

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump(pipeline, MODEL_PATH)
    return pipeline


def load_or_train_model():
    joblib, _, _, _ = _import_ml_dependencies()
    if MODEL_PATH.exists():
        return joblib.load(MODEL_PATH)
    return train_and_save_model()


def predict_fraud_type(message):
    model = load_or_train_model()
    prediction = model.predict([message])[0]
    probabilities = None

    if hasattr(model, "predict_proba"):
        proba = model.predict_proba([message])[0]
        classes = list(model.classes_)
        probabilities = {classes[i]: round(float(proba[i]), 4) for i in range(len(classes))}

    return {
        "predicted_fraud_type": prediction,
        "probabilities": probabilities,
    }
