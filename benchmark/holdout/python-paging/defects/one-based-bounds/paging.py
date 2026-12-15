def page_bounds(page, per_page):
    start = (page - 1) * per_page + 1
    return start, start + per_page
