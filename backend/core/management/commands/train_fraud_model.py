from django.core.management.base import BaseCommand

from core.ml.classifier import MODEL_PATH, MissingMlDependencyError, train_and_save_model


class Command(BaseCommand):
    help = "Train and save the NLP fraud classification model."

    def handle(self, *args, **options):
        try:
            train_and_save_model()
        except MissingMlDependencyError as exc:
            self.stderr.write(self.style.ERROR(str(exc)))
            return

        self.stdout.write(self.style.SUCCESS(f"Model trained and saved to {MODEL_PATH}"))
