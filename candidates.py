"""
Sample people-search connector.

Stands in for a real people-data source (for example a licensed recruitment
database). Every person it returns is generated and marked as sample data:
LinkedIn URLs start with "sample-" and work emails end in ".example".

Variables:
  CITIES         - city name -> (country, latitude, longitude, local languages), Germany and Switzerland
  CITY_ALIASES   - local spellings mapped to the keys in CITIES
  FIRST_NAMES    - sample first names
  LAST_NAMES     - sample surnames
  EMPLOYERS      - sample employers, used when a search does not target specific companies
  EXTRA_SKILLS   - general skills mixed into profiles so they are not perfect copies of the advert
  ROAD_FACTOR    - road distance divided by straight-line distance (assumption)
  AVG_SPEED_KMH  - assumed average door-to-door commuting speed (assumption)
  COMMUTE_LIMIT  - commute limit in minutes from the brief
  LOCAL_SHARE    - share of search results placed within the commute limit
  EMAIL_SHARE    - share of people with a known work email
"""
import math
import re

CITIES = {
    # Germany
    "Berlin": ("Germany", 52.520, 13.405, ["German"]),
    "Potsdam": ("Germany", 52.391, 13.065, ["German"]),
    "Hamburg": ("Germany", 53.551, 9.993, ["German"]),
    "Hanover": ("Germany", 52.376, 9.732, ["German"]),
    "Munich": ("Germany", 48.137, 11.575, ["German"]),
    "Freising": ("Germany", 48.403, 11.749, ["German"]),
    "Augsburg": ("Germany", 48.370, 10.898, ["German"]),
    "Nuremberg": ("Germany", 49.452, 11.077, ["German"]),
    "Erlangen": ("Germany", 49.590, 11.004, ["German"]),
    "Frankfurt": ("Germany", 50.110, 8.682, ["German"]),
    "Offenbach": ("Germany", 50.100, 8.766, ["German"]),
    "Darmstadt": ("Germany", 49.873, 8.651, ["German"]),
    "Wiesbaden": ("Germany", 50.078, 8.240, ["German"]),
    "Mainz": ("Germany", 49.993, 8.247, ["German"]),
    "Cologne": ("Germany", 50.938, 6.960, ["German"]),
    "Bonn": ("Germany", 50.737, 7.098, ["German"]),
    "Düsseldorf": ("Germany", 51.227, 6.773, ["German"]),
    "Essen": ("Germany", 51.456, 7.012, ["German"]),
    "Dortmund": ("Germany", 51.514, 7.468, ["German"]),
    "Stuttgart": ("Germany", 48.776, 9.183, ["German"]),
    "Esslingen": ("Germany", 48.740, 9.310, ["German"]),
    "Karlsruhe": ("Germany", 49.007, 8.404, ["German"]),
    "Mannheim": ("Germany", 49.487, 8.466, ["German"]),
    "Heidelberg": ("Germany", 49.398, 8.672, ["German"]),
    "Leipzig": ("Germany", 51.340, 12.375, ["German"]),
    "Dresden": ("Germany", 51.050, 13.738, ["German"]),
    # Switzerland
    "Zurich": ("Switzerland", 47.377, 8.541, ["German"]),
    "Winterthur": ("Switzerland", 47.500, 8.724, ["German"]),
    "Zug": ("Switzerland", 47.166, 8.515, ["German"]),
    "Baden": ("Switzerland", 47.473, 8.306, ["German"]),
    "Basel": ("Switzerland", 47.560, 7.589, ["German"]),
    "Bern": ("Switzerland", 46.948, 7.447, ["German"]),
    "Lucerne": ("Switzerland", 47.050, 8.309, ["German"]),
    "Geneva": ("Switzerland", 46.204, 6.143, ["French"]),
    "Lausanne": ("Switzerland", 46.520, 6.633, ["French"]),
    "Lugano": ("Switzerland", 46.005, 8.952, ["Italian"]),
}

CITY_ALIASES = {
    "münchen": "Munich", "munchen": "Munich", "nürnberg": "Nuremberg", "nurnberg": "Nuremberg",
    "köln": "Cologne", "koln": "Cologne", "hannover": "Hanover", "frankfurt am main": "Frankfurt",
    "zürich": "Zurich", "genève": "Geneva", "geneve": "Geneva", "genf": "Geneva", "luzern": "Lucerne",
    "bâle": "Basel", "basle": "Basel", "berne": "Bern",
}

FIRST_NAMES = ["Anna", "Lukas", "Sophie", "Jonas", "Lea", "Felix", "Marie", "Leon", "Laura", "Elias",
               "Julia", "Noah", "Mia", "Luca", "Sara", "David", "Nina", "Jan", "Lena", "Marco",
               "Chiara", "Matteo", "Camille", "Louis", "Emma", "Tim", "Hannah", "Nico", "Lara", "Ben"]
LAST_NAMES = ["Müller", "Schmidt", "Schneider", "Fischer", "Weber", "Meyer", "Wagner", "Becker",
              "Hoffmann", "Keller", "Huber", "Brunner", "Baumann", "Frei", "Gerber", "Steiner",
              "Bernasconi", "Rossi", "Dubois", "Favre", "Zimmermann", "Koch", "Richter", "Wolf"]
EMPLOYERS = ["Northwind Systems", "Alpenlink AG", "Rheinwerk Digital", "Helvetia Data GmbH",
             "Brightline Consulting", "Nordstern Software", "Lakeside Analytics", "Isarbyte GmbH",
             "Matterhorn Tech AG", "Elbe Solutions"]
EXTRA_SKILLS = ["Excel", "Jira", "Scrum", "Stakeholder management", "Project management",
                "Presentation skills", "Agile", "Documentation"]

ROAD_FACTOR = 1.3
AVG_SPEED_KMH = 70
COMMUTE_LIMIT = 40
LOCAL_SHARE = 0.4
EMAIL_SHARE = 0.55


def find_city(name):
    """Return the CITIES key for a city name, or None if it is not in the table."""
    if not name:
        return None
    clean = name.strip().split(",")[0].strip()
    clean = CITY_ALIASES.get(clean.lower(), clean)
    for key in CITIES:
        if key.lower() == clean.lower():
            return key
    return None


def travel_minutes(lat1, lon1, lat2, lon2):
    """Estimate commute minutes: straight-line km x ROAD_FACTOR at AVG_SPEED_KMH."""
    r = 6371  # Earth radius in km
    dlat, dlon = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2)
    km = 2 * r * math.asin(math.sqrt(a))
    return round(km * ROAD_FACTOR / AVG_SPEED_KMH * 60)


def nearby_cities(office):
    """Cities within the commute limit of the office (office = dict with lat, lon)."""
    return [c for c, (_, lat, lon, _) in CITIES.items()
            if travel_minutes(office["lat"], office["lon"], lat, lon) <= COMMUTE_LIMIT]


def _ascii(text):
    """Lowercase ASCII slug for URLs and emails (ü -> ue, spaces -> dashes)."""
    for a, b in {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "é": "e", "è": "e", "â": "a"}.items():
        text = text.lower().replace(a, b)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def search_people(titles, skills, office, n, rng, companies=None, found_by=""):
    """
    Return n sample people for a search query.

    titles    - job titles to search for
    skills    - skills to look for (each person gets some of them)
    office    - dict with lat, lon of the client's office
    rng       - random.Random, so the same link gives the same results
    companies - optional list of current employers to target
    found_by  - label saying which search found the person
    """
    near = nearby_cities(office)
    people = []
    for _ in range(n):
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        city = rng.choice(near) if near and rng.random() < LOCAL_SHARE else rng.choice(list(CITIES))
        country, _, _, local_langs = CITIES[city]
        company = rng.choice(companies or EMPLOYERS)
        k = rng.randint(max(1, len(skills) // 2), len(skills)) if skills else 0
        person_skills = list(dict.fromkeys(rng.sample(skills, k) + rng.sample(EXTRA_SKILLS, 2)))
        languages = list(dict.fromkeys(local_langs + ["English"] + (["German"] if rng.random() < 0.3 else [])))
        tag = rng.randint(1000, 9999)
        email = (f"{_ascii(first)}.{_ascii(last)}@{_ascii(company)}.example"
                 if rng.random() < EMAIL_SHARE else "")
        people.append({
            "name": first,
            "surname": last,
            "linkedin_url": f"https://www.linkedin.com/in/sample-{_ascii(first)}-{_ascii(last)}-{tag}",
            "job_title": rng.choice(titles),
            "company": company,
            "work_email": email,
            "country": country,
            "city": city,
            "skills": "; ".join(person_skills),
            "languages": "; ".join(languages),
            "found_by": found_by,
        })
    return people
