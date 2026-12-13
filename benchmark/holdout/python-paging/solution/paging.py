def page_bounds(page, per_page):
    start = (page - 1) * per_page
    return start, start + per_page
