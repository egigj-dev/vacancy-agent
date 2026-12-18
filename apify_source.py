"""
Real-data people search through the Apify actor harvestapi/linkedin-profile-search (no LinkedIn login needed).
Used only when the data source is "apify" and an Apify token is set; otherwise candidates.py is used.

Variables:
  ACTOR_URL  - Apify endpoint that runs the actor and returns its results in one call
  WIDE_AREA  - locations for the wider search (the brief: Germany and Switzerland)
  MODES      - actor modes; only "Full + email search" looks for emails (about $12 per 1,000 profiles)
  NOT_A_SOURCE - past entries that are not companies to recruit from (universities, freelance...)
  QUICK_EMPTY  - seconds: a search that returns nothing faster than this was most likely blocked by an Apify limit
  warnings     - notes about empty searches, collected here and written to the run log by agent.py
"""
import collections
import re
import time

import requests

from candidates import find_city

ACTOR_URL = "https://api.apify.com/v2/acts/harvestapi~linkedin-profile-search/run-sync-get-dataset-items"
WIDE_AREA = ["Germany", "Switzerland"]
MODES = ["Full + email search", "Full", "Short"]
QUICK_EMPTY = 10
warnings = []


def run_actor(token, actor_input):
    """Run the actor once and return its profiles. Waits up to 5 minutes."""
    started = time.time()
    reply = requests.post(ACTOR_URL, json=actor_input, timeout=300,
                          headers={"Authorization": f"Bearer {token}"})
    reply.raise_for_status()
    profiles = [p for p in reply.json() if isinstance(p, dict) and p.get("linkedinUrl")]
    if not profiles:
        what = actor_input.get("searchQuery") or ", ".join(actor_input.get("currentJobTitles", [])[:2])
        if actor_input.get("locations"):
            what += " in " + ", ".join(actor_input["locations"])
        warnings.append(empty_search_note(what, time.time() - started))
    return profiles


def empty_search_note(what, seconds):
    """Explain an empty Apify search: blocked by a limit (it returned within seconds) or simply no matches."""
    if seconds < QUICK_EMPTY:
        return (f"Apify returned no profiles for '{what}' after {seconds:.0f} s. The run was most likely blocked "
                "by an Apify limit (the free plan allows 10 runs of this actor in total): see Runs in the Apify console.")
    return f"Apify found no matching profiles for '{what}'."


def pick_email(p):
    """
    Return (work email, status) for a profile, or ("", "").
    The actor returns emails as objects like
      {"email": ..., "free": False, "status": "valid" | "risky", "qualityScore": 90, ...}.
    free=True means a free mail service (e.g. Gmail): a personal address, so it is never used as a work email.
    Of the rest, a verified ("valid") address wins, then the highest quality score.
    status is "verified", "unverified" (e.g. a catch-all company domain) or "unknown" (no quality data).
    """
    options = []
    for key in ("emails", "email", "workEmail"):
        value = p.get(key)
        for v in (value if isinstance(value, list) else [value]):
            if isinstance(v, str) and "@" in v:
                options.append((v, "unknown", -1, 0))
            elif isinstance(v, dict) and "@" in str(v.get("email", "")) and not v.get("free"):
                valid = str(v.get("status", "")).lower() == "valid"
                options.append((v["email"], "verified" if valid else "unverified", int(valid), v.get("qualityScore") or 0))
    if not options:
        return "", ""
    best = max(options, key=lambda o: (o[2], o[3]))
    return best[0], best[1]


def current_job(p):
    """(job title, company) of the current role: an experience entry ending 'Present', else headline."""
    for e in p.get("experience") or []:
        if ((e.get("endDate") or {}).get("text") or "").lower() == "present":
            return e.get("position") or p.get("headline", ""), e.get("companyName", "")
    current = (p.get("currentPosition") or [{}])[0]
    return p.get("headline", ""), current.get("companyName", "")


def to_row(p, found_by):
    """Turn one actor profile into a row with the same keys as the sample data."""
    loc = (p.get("location") or {}).get("parsed") or {}
    title, company = current_job(p)
    email, email_status = pick_email(p)
    return {
        "name": p.get("firstName", ""),
        "surname": p.get("lastName", ""),
        "linkedin_url": p["linkedinUrl"],
        "job_title": title,
        "company": company,
        "work_email": email,
        "email_status": email_status,
        "country": loc.get("countryFull") or loc.get("country") or "",
        "city": find_city(loc.get("city")) or loc.get("city") or "",
        "skills": "; ".join(s["name"] for s in p.get("skills") or [] if s.get("name")),
        "languages": "; ".join(lang["name"] for lang in p.get("languages") or [] if lang.get("name")),
        "found_by": found_by,
    }


def search(token, mode, titles, locations, n, found_by, query=""):
    """Search people by current job titles and locations (and optional free-text query)."""
    actor_input = {"profileScraperMode": mode, "currentJobTitles": titles[:50],
                   "locations": locations, "maxItems": n}
    if query:
        actor_input["searchQuery"] = query
    return [to_row(p, found_by) for p in run_actor(token, actor_input)]


def same_company(a, b):
    """Loose company match: 'BMW' matches 'BMW Group'."""
    a, b = a.lower().strip(), b.lower().strip()
    return bool(a and b) and (a in b or b in a)


NOT_A_SOURCE = re.compile(r"freelanc|self[- ]employed|selbstständig|selbständig|university|universität|"
                          r"hochschule|school|college|student|sabbatical|career break", re.I)


def hiring_history(token, company, n=15):
    """
    Where the client's current staff worked before.
    Finds people on LinkedIn who mention the company, keeps only those whose current employer
    really is the company, then counts the previous employers in their work history.
    Universities, freelance work and career breaks are skipped: they are not companies to recruit from.
    Companies seen for at least two staff members come first; single mentions only fill up the list.
    Returns (list of company names, number of staff checked).
    """
    profiles = run_actor(token, {"profileScraperMode": "Full", "searchQuery": f'"{company}"', "maxItems": n})
    staff = [p for p in profiles if same_company(current_job(p)[1], company)]
    counts = collections.Counter()
    for p in staff:
        previous = {e.get("companyName", "") for e in p.get("experience") or []
                    if e.get("companyName") and not same_company(e["companyName"], company)
                    and not NOT_A_SOURCE.search(e["companyName"])}
        counts.update(previous)
    ranked = counts.most_common()
    repeated = [name for name, c in ranked if c >= 2]
    singles = [name for name, c in ranked if c == 1]
    return (repeated + singles)[:8] if len(repeated) < 3 else repeated[:8], len(staff)


def search_at_companies(token, mode, titles, companies, n, found_by):
    """People with the role at the given companies (checked against their current employer)."""
    query = " OR ".join(f'"{c}"' for c in companies[:5])
    rows = search(token, mode, titles, WIDE_AREA, n, found_by, query=query)
    return [r for r in rows if any(same_company(r["company"], c) for c in companies)]
