import re

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware",
    "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii",
    "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island",
    "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}  # fmt: skip
_STATE_CODES = {name.lower(): code for code, name in US_STATES.items()}
_ABBREVIATIONS = {
    "st": "saint", "ste": "sainte", "mt": "mount", "ft": "fort",
    "n": "north", "s": "south", "e": "east", "w": "west",
}  # fmt: skip
_COUNTRY_SUFFIX = re.compile(r",?\s*(usa|u\.s\.a\.|us|united states)\s*$", re.IGNORECASE)


def city_key(name: str) -> str:
    """Spelling-insensitive key, so "Mc Leansville" and "McLeansville" match."""
    words = re.sub(r"[.'’]", "", name.lower().replace("&", " and ")).replace("-", " ")
    expanded = (_ABBREVIATIONS.get(word, word) for word in words.split())
    return re.sub(r"[^a-z0-9]", "", "".join(expanded))


def parse_city_state(text: str) -> tuple[str, str] | None:
    """Split "City, ST" or "City, State" into (city, state code)."""
    parts = [part.strip() for part in _COUNTRY_SUFFIX.sub("", text).split(",")]
    if len(parts) != 2 or not all(parts):
        return None
    city, state = parts
    code = state.upper() if state.upper() in US_STATES else _STATE_CODES.get(state.lower())
    return (city, code) if code else None
