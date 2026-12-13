def minutes_remaining(seconds):
    if seconds <= 0:
        return 0
    return -(-seconds // 60)
