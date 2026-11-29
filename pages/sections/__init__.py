"""Page sections. Each module owns its section's context and routes.

``section_context(request) -> dict`` supplies the section's template context on
every render of ``/``; ``urlpatterns`` holds the section's own routes, included
at the root by ``rally/urls.py``.
"""
