from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from pages.sections import finder, live, waitlist


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def home(request):
    """Render the whole page, per request and never cached.

    Each section builds its own context from the request; a POST re-renders the
    whole page and the section that owns the form processes it.
    """
    return render(
        request,
        "pages/home.html",
        {
            "live": live.section_context(request),
            "finder": finder.section_context(request),
            "waitlist": waitlist.section_context(request),
        },
    )
