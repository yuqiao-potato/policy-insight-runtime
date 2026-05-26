def slice_events(events: list[dict], *, limit: int = 5) -> list[dict]:
    if limit <= 0:
        return []
    return events[:limit]
