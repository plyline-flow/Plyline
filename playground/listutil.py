def chunk(items, size):
    if size <= 0:
        raise ValueError("chunk size must be positive")
    return [items[i:i + size] for i in range(0, len(items), size)]


def dedupe(items):
    return list(dict.fromkeys(items))
