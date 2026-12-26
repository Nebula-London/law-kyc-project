from django.core.cache import cache


def hit(key, limit, seconds):
    """Count one attempt. Returns True while the caller is within the limit."""
    key = f"rl:{key}"
    if cache.add(key, 1, seconds):
        return True
    try:
        return cache.incr(key) <= limit
    except ValueError:  # expired between add and incr
        cache.add(key, 1, seconds)
        return True


def blocked(key, limit):
    return (cache.get(f"rl:{key}") or 0) >= limit


def clear(key):
    cache.delete(f"rl:{key}")
