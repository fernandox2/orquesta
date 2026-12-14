def page_bounds(page, per_page):
    start = page * per_page
    return start, start + per_page
