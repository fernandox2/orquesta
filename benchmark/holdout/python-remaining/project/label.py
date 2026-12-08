from duration import minutes_remaining


def remaining_label(seconds):
    minutes = minutes_remaining(seconds)
    return f"{minutes} minutes left"
