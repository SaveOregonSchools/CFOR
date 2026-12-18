"""Keep SQL preview limits independent from each query's export limit."""


def row_limit(
    form, preview_limit=None, *, default=5000, maximum=1_048_000, zero_as_default=True
) -> int:
    """Respect the submitted maximum even when the browser asks for more rows."""
    try:
        requested = int((form or {}).get("max_rows", default))
    except (TypeError, ValueError, OverflowError):
        requested = default
    if zero_as_default and requested == 0:
        requested = default
    requested = max(1, min(requested, maximum))
    if preview_limit is not None:
        return min(requested, max(1, preview_limit))
    return requested
