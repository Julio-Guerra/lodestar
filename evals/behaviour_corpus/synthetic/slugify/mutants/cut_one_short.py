"""Turn titles into URL slugs."""
import re

_SEPARATORS = re.compile(r"[^a-z0-9]+")


def slugify(title: str, max_len: int = 40) -> str:
    """Return a lower-case, hyphen-separated slug of `title`, at most `max_len` characters long."""
    slug = _SEPARATORS.sub("-", title.lower()).strip("-")
    return slug[:max_len - 1].rstrip("-")
