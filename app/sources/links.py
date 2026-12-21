from pydantic import HttpUrl, ValidationError


def validated_source_url(value: str) -> str | None:
    try:
        url = HttpUrl(value)
    except ValidationError:
        return None
    if url.scheme != "https" or url.host not in {"chechenenergo.ru", "www.chechenenergo.ru"}:
        return None
    return str(url) if not url.username and not url.password else None
