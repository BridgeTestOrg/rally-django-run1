from django.apps import AppConfig


class PagesConfig(AppConfig):
    name = "pages"

    def ready(self):
        # Register the system checks.
        from pages import checks  # noqa: F401
