from slug import slugify


def destination(title):
    return "/notes/" + slugify(title)
