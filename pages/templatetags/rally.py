from django import template

from pages import content

register = template.Library()


@register.simple_tag
def fill(template_text, **values):
    """``{% fill template key=value ... %}``: fill named placeholders.

    Returns plain text; Django's autoescaping applies to the result.
    """
    return content.fill(template_text, values)
