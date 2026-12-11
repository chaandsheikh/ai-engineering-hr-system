from django.apps import AppConfig


class AiAssistantConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "ai_assistant"
    verbose_name = "AI Assistant"

    def ready(self):
        from ai_assistant import signals  # noqa: F401  (connects the logout signal)
