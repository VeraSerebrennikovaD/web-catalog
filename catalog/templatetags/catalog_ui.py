import hashlib
from pathlib import Path
from django import template
from django.contrib.staticfiles import finders
from django.templatetags.static import static

register = template.Library()


@register.simple_tag
def asset(path):
    version = hashlib.sha256(Path(finders.find(path)).read_bytes()).hexdigest()[:12]
    return f"{static(path)}?v={version}"
