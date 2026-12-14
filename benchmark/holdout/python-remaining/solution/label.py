from duration import minutes_remaining


def remaining_label(seconds):
    minutes = minutes_remaining(seconds)
    if minutes == 0:
        return "expired"
    if minutes == 1:
        return "1 minute left"
    return f"{minutes} minutes left"
