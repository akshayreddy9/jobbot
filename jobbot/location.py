"""Understand a job's location: is it remote / hybrid, which countries, which regions.

Job sites write locations in many ways: "Bengaluru", "Remote - US", "London, UK", "Anywhere in the World",
"Hybrid (Berlin)", "EMEA". This module turns that into:
    {"remote": bool, "hybrid": bool, "countries": ["India", ...], "regions": ["Europe", ...], "worldwide": bool}
It only reads the location text (and the title), not the whole description, so it isn't fooled by
lines like "we have offices in 20 countries".
"""
import re

# Country -> other ways it is written (lowercase). ISO 2-letter codes are matched separately.
COUNTRIES = {
    "India": ["india", "bharat"],
    "United States": ["united states", "united states of america", "usa", "u.s.", "u.s.a.", "us", "america"],
    "United Kingdom": ["united kingdom", "uk", "u.k.", "england", "scotland", "wales", "great britain", "britain"],
    "Canada": ["canada"], "Germany": ["germany", "deutschland"], "France": ["france"], "Netherlands": ["netherlands", "holland"],
    "Ireland": ["ireland"], "Spain": ["spain", "españa"], "Portugal": ["portugal"], "Italy": ["italy"], "Poland": ["poland"],
    "Sweden": ["sweden"], "Norway": ["norway"], "Denmark": ["denmark"], "Finland": ["finland"], "Switzerland": ["switzerland"],
    "Austria": ["austria"], "Belgium": ["belgium"], "Czech Republic": ["czech republic", "czechia"], "Romania": ["romania"],
    "Greece": ["greece"], "Turkey": ["turkey", "türkiye", "turkiye"], "Ukraine": ["ukraine"], "Estonia": ["estonia"],
    "Lithuania": ["lithuania"], "Hungary": ["hungary"], "Serbia": ["serbia"], "Bulgaria": ["bulgaria"], "Croatia": ["croatia"],
    "Israel": ["israel"], "United Arab Emirates": ["united arab emirates", "uae", "u.a.e."], "Saudi Arabia": ["saudi arabia", "ksa"],
    "Qatar": ["qatar"], "Egypt": ["egypt"], "South Africa": ["south africa"], "Nigeria": ["nigeria"], "Kenya": ["kenya"],
    "Singapore": ["singapore"], "Malaysia": ["malaysia"], "Indonesia": ["indonesia"], "Philippines": ["philippines"],
    "Vietnam": ["vietnam", "viet nam"], "Thailand": ["thailand"], "Japan": ["japan"], "South Korea": ["south korea", "korea"],
    "China": ["china"], "Hong Kong": ["hong kong"], "Taiwan": ["taiwan"], "Australia": ["australia"], "New Zealand": ["new zealand"],
    "Pakistan": ["pakistan"], "Bangladesh": ["bangladesh"], "Sri Lanka": ["sri lanka"], "Nepal": ["nepal"],
    "Brazil": ["brazil", "brasil"], "Mexico": ["mexico", "méxico"], "Argentina": ["argentina"], "Colombia": ["colombia"],
    "Chile": ["chile"], "Peru": ["peru"], "Costa Rica": ["costa rica"],
}
ISO2 = {"IN": "India", "US": "United States", "GB": "United Kingdom", "UK": "United Kingdom", "CA": "Canada", "DE": "Germany",
        "FR": "France", "NL": "Netherlands", "IE": "Ireland", "ES": "Spain", "PT": "Portugal", "IT": "Italy", "PL": "Poland",
        "SE": "Sweden", "NO": "Norway", "DK": "Denmark", "FI": "Finland", "CH": "Switzerland", "AT": "Austria", "BE": "Belgium",
        "CZ": "Czech Republic", "RO": "Romania", "GR": "Greece", "TR": "Turkey", "UA": "Ukraine", "IL": "Israel",
        "AE": "United Arab Emirates", "SA": "Saudi Arabia", "SG": "Singapore", "MY": "Malaysia", "ID": "Indonesia",
        "PH": "Philippines", "VN": "Vietnam", "JP": "Japan", "KR": "South Korea", "CN": "China", "HK": "Hong Kong",
        "AU": "Australia", "NZ": "New Zealand", "PK": "Pakistan", "BR": "Brazil", "MX": "Mexico", "AR": "Argentina",
        "CO": "Colombia", "ZA": "South Africa", "EG": "Egypt", "NG": "Nigeria", "KE": "Kenya", "LK": "Sri Lanka", "BD": "Bangladesh"}

# Big tech cities -> country (so "Bengaluru" alone still means India)
CITIES = {
    "India": ["bengaluru", "bangalore", "hyderabad", "pune", "mumbai", "chennai", "delhi", "new delhi", "gurgaon", "gurugram",
              "noida", "kolkata", "ahmedabad", "kochi", "coimbatore", "jaipur", "chandigarh", "indore", "thiruvananthapuram",
              "trivandrum", "mysore", "mysuru", "vizag", "visakhapatnam", "bhubaneswar", "nagpur", "lucknow", "vadodara"],
    "United States": ["new york", "nyc", "san francisco", "seattle", "austin", "boston", "chicago", "los angeles", "denver",
                      "atlanta", "san jose", "palo alto", "mountain view", "sunnyvale", "menlo park", "redwood city",
                      "washington dc", "washington, dc", "miami", "dallas", "houston", "portland", "philadelphia",
                      "pittsburgh", "san diego", "salt lake city", "raleigh", "phoenix", "minneapolis", "detroit",
                      "nashville", "bellevue", "kirkland", "irvine", "brooklyn", "cambridge, ma", "santa clara",
                      "spring, tx", "spring tx", "milpitas", "fremont"],
    "United Kingdom": ["london", "manchester", "edinburgh", "cambridge, uk", "oxford", "bristol", "leeds", "birmingham", "glasgow", "belfast"],
    "Canada": ["toronto", "vancouver", "montreal", "montréal", "ottawa", "calgary", "waterloo", "edmonton"],
    "Germany": ["berlin", "munich", "münchen", "hamburg", "frankfurt", "cologne", "köln", "stuttgart", "düsseldorf", "dusseldorf"],
    "France": ["paris", "lyon"], "Netherlands": ["amsterdam", "rotterdam", "utrecht", "eindhoven", "the hague"],
    "Ireland": ["dublin", "cork"], "Spain": ["madrid", "barcelona", "valencia"], "Portugal": ["lisbon", "porto"],
    "Poland": ["warsaw", "krakow", "kraków", "wroclaw", "wrocław", "gdansk"], "Sweden": ["stockholm", "gothenburg"],
    "Switzerland": ["zurich", "zürich", "geneva", "basel"], "Denmark": ["copenhagen"], "Norway": ["oslo"], "Finland": ["helsinki"],
    "Austria": ["vienna"], "Czech Republic": ["prague"], "Romania": ["bucharest", "cluj"], "Greece": ["athens"],
    "Israel": ["tel aviv", "haifa"], "United Arab Emirates": ["dubai", "abu dhabi"], "Singapore": [],
    "Japan": ["tokyo", "osaka"], "South Korea": ["seoul"], "Australia": ["sydney", "melbourne", "brisbane", "perth", "canberra"],
    "New Zealand": ["auckland", "wellington"], "Brazil": ["são paulo", "sao paulo", "rio de janeiro"],
    "Mexico": ["mexico city", "guadalajara"], "Argentina": ["buenos aires"], "Colombia": ["bogota", "bogotá", "medellin"],
    "Philippines": ["manila"], "Malaysia": ["kuala lumpur"], "Indonesia": ["jakarta"], "Vietnam": ["ho chi minh", "hanoi"],
    "Turkey": ["istanbul", "i̇stanbul", "ankara"], "China": ["beijing", "shanghai", "shenzhen"],
}

US_STATES = {"al", "ak", "az", "ar", "ca", "co", "ct", "de", "fl", "ga", "hi", "ia", "il", "ks", "ky", "la", "ma", "md", "mi",
             "mn", "mo", "ms", "mt", "nc", "nd", "ne", "nh", "nj", "nm", "nv", "ny", "oh", "ok", "or", "pa", "ri", "sc", "sd", "tn",
             "tx", "ut", "va", "vt", "wa", "wi", "wv", "wy", "dc"}
US_STATE_NAMES = ["california", "texas", "new york", "washington", "massachusetts", "illinois", "colorado", "georgia", "florida",
                  "virginia", "north carolina", "oregon", "pennsylvania", "new jersey", "arizona", "utah", "michigan", "ohio"]

# Regions -> countries in them (used for "Remote - EMEA" style jobs)
EUROPE = ["United Kingdom", "Germany", "France", "Netherlands", "Ireland", "Spain", "Portugal", "Italy", "Poland", "Sweden",
          "Norway", "Denmark", "Finland", "Switzerland", "Austria", "Belgium", "Czech Republic", "Romania", "Greece", "Ukraine",
          "Estonia", "Lithuania", "Hungary", "Serbia", "Bulgaria", "Croatia"]
REGIONS = {
    "Europe": EUROPE,
    "EMEA": EUROPE + ["Israel", "United Arab Emirates", "Saudi Arabia", "Qatar", "Egypt", "South Africa", "Nigeria", "Kenya", "Turkey"],
    "APAC": ["India", "Singapore", "Malaysia", "Indonesia", "Philippines", "Vietnam", "Thailand", "Japan", "South Korea", "China",
             "Hong Kong", "Taiwan", "Australia", "New Zealand", "Pakistan", "Bangladesh", "Sri Lanka", "Nepal"],
    "Asia": ["India", "Singapore", "Malaysia", "Indonesia", "Philippines", "Vietnam", "Thailand", "Japan", "South Korea", "China",
             "Hong Kong", "Taiwan", "Pakistan", "Bangladesh", "Sri Lanka", "Nepal", "United Arab Emirates", "Israel"],
    "North America": ["United States", "Canada", "Mexico"],
    "LATAM": ["Brazil", "Mexico", "Argentina", "Colombia", "Chile", "Peru", "Costa Rica"],
    "Americas": ["United States", "Canada", "Mexico", "Brazil", "Argentina", "Colombia", "Chile", "Peru", "Costa Rica"],
}
REGION_WORDS = {"europe": "Europe", "european": "Europe", "eu": "Europe", "emea": "EMEA", "apac": "APAC", "asia": "Asia",
                "asia pacific": "APAC", "north america": "North America", "latam": "LATAM", "latin america": "LATAM",
                "americas": "Americas", "south asia": "Asia"}

REMOTE_RE = re.compile(r"\b(remote|anywhere|work from home|wfh|distributed|fully[- ]remote|remote[- ]first|worldwide|"
                       r"work from anywhere|telecommute|home[- ]based)\b", re.I)
HYBRID_RE = re.compile(r"\bhybrid\b", re.I)
WORLDWIDE_RE = re.compile(r"\b(anywhere|worldwide|world ?wide|global(ly)?|any location|all countries|international)\b", re.I)


def _has(text: str, word: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", text) is not None


def countries_in(location: str) -> list[str]:
    """Countries mentioned in a location text (names, cities, US states, 2-letter codes after a comma)."""
    text = (location or "").lower()
    found = []

    def add(c):
        if c not in found:
            found.append(c)

    for country, names in COUNTRIES.items():
        if any(_has(text, n) for n in names if n not in ("us", "america")):
            add(country)
    # "US" / "America" only as separate words in short location text, e.g. "Remote - US", "Remote (US only)"
    if re.search(r"(?<![a-z])(us|usa|u\.s\.?)(?![a-z])", text) or "united states" in text:
        add("United States")
    for country, cities in CITIES.items():
        if any(_has(text, c) for c in cities):
            add(country)
    if any(_has(text, s) for s in US_STATE_NAMES):
        add("United States")
    # ", CA" / ", NY" style US states, and ISO codes like "Chennai, in" (SmartRecruiters) or "Athens, GR"
    for code in re.findall(r",\s*([A-Za-z]{2})\b", location or ""):
        lc = code.lower()
        if lc in US_STATES and code.isupper():
            add("United States")
        elif code.upper() in ISO2:
            add(ISO2[code.upper()])
    return found


# "Remote" jobs often limit WHERE you can live in the description, e.g. "must be based in the US",
# "authorized to work in the United States", "US-based", "EU only"
RESTRICT_RE = re.compile(
    r"(?:must|need to|required to|should)\s+(?:be\s+)?(?:based|located|living|reside|residing|live)\s+(?:in|within)\s+(?:the\s+)?([^.;\n]{2,60})"
    r"|(?:authori[sz]ed|eligible|legally able)\s+to\s+work\s+in\s+(?:the\s+)?([^.;\n]{2,40})"
    r"|\b([A-Z][A-Za-z]{1,15})[- ](?:based|only)\b", re.I)


def restriction_countries(description: str) -> tuple[list[str], list[str]]:
    """Countries / regions a remote job is limited to, read from the first part of its description."""
    countries, regions = [], []
    for m in RESTRICT_RE.finditer((description or "")[:4000]):
        chunk = next(g for g in m.groups() if g)
        for c in countries_in(chunk):
            if c not in countries:
                countries.append(c)
        low = chunk.lower()
        for word, region in REGION_WORDS.items():
            if _has(low, word) and region not in regions:
                regions.append(region)
    return countries, regions


def detect(location: str, title: str = "", remote_flag: bool | None = None, extra_countries: list | None = None,
           description: str = "") -> dict:
    """Remote / hybrid / countries / regions for one job. remote_flag = what the job site itself says, if anything."""
    loc = location or ""
    head = f"{loc} {title or ''}"
    remote = bool(remote_flag) or bool(REMOTE_RE.search(head))
    hybrid = bool(HYBRID_RE.search(head))
    if hybrid and not remote_flag and not re.search(r"\bremote\b", loc, re.I):
        remote = False                      # "Hybrid - Berlin" is not remote
    countries = countries_in(loc)
    for c in extra_countries or []:
        c = ISO2.get(str(c).upper(), c) if len(str(c)) == 2 else str(c)
        if c in COUNTRIES and c not in countries:
            countries.append(c)
    low = loc.lower()
    regions = []
    for word, region in REGION_WORDS.items():
        if _has(low, word) and region not in regions:
            regions.append(region)
    if remote and not countries and not regions and description and not WORLDWIDE_RE.search(loc):
        countries, regions = restriction_countries(description)    # "Remote" + "must be based in the US"
    worldwide = remote and (bool(WORLDWIDE_RE.search(loc)) or (not countries and not regions))
    return {"remote": remote, "hybrid": hybrid, "countries": countries, "regions": regions, "worldwide": worldwide}


def open_to_country(info: dict, country: str) -> bool:
    """Can someone in `country` take this job? (listed country, a region containing it, or remote worldwide)."""
    if country in info.get("countries", []):
        return True
    if info.get("remote"):
        if info.get("worldwide"):
            return True
        return any(country in REGIONS.get(r, []) for r in info.get("regions", []))
    return False


def canonical_country(name: str) -> str | None:
    """'india' / 'IN' / 'Bharat' -> 'India'. None if unknown."""
    n = (name or "").strip()
    if not n:
        return None
    if n.upper() in ISO2 and len(n) == 2:
        return ISO2[n.upper()]
    for country, names in COUNTRIES.items():
        if n.lower() == country.lower() or n.lower() in names:
            return country
    return None


ALL_COUNTRIES = sorted(COUNTRIES)
