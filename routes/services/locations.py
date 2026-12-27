from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256

from django.conf import settings
from django.core.cache import cache

from routes.models import City
from routes.services import ors
from routes.services.ors import Location
from routes.services.places import city_key, parse_city_state


def resolve_locations(*texts: str) -> tuple[list[Location], int]:
    """Resolve each text, returning the locations and the external calls made.

    "City, ST" inputs resolve from the local gazetteer; the rest are geocoded
    concurrently and cached.
    """
    resolved = {text: _find_locally(text) for text in texts}
    missing = [text for text, location in resolved.items() if location is None]
    if missing:
        with ThreadPoolExecutor(max_workers=len(missing)) as pool:
            for text, location in zip(missing, pool.map(ors.geocode, missing)):
                cache.set(_cache_key(text), location, settings.GEOCODE_CACHE_SECONDS)
                resolved[text] = location
    return [resolved[text] for text in texts], len(missing)


def _find_locally(text: str) -> Location | None:
    if parsed := parse_city_state(text):
        name, state = parsed
        city = City.objects.filter(state=state, key=city_key(name)).first()
        if city:
            return Location(str(city), city.latitude, city.longitude, city.source)
    return cache.get(_cache_key(text))


def _cache_key(text: str) -> str:
    normalized = " ".join(text.lower().split())
    return f"geocode:{sha256(normalized.encode()).hexdigest()}"
