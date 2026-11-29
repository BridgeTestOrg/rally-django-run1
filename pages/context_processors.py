from pages.content import get_content


def rally(request):
    """Expose the page copy to every template as ``content``."""
    return {"content": get_content()}
