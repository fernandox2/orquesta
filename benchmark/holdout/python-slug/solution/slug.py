import re


def slugify(title):
    return re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-").lower() or "untitled"
