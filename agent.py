"""
Vacancy agent: takes one message ("New role: <job advert link>") and runs all 8 steps by itself.

Steps, in order:
  1. Read the advert: title, location, seniority, must-have skills
  2. Find candidates: within a 40-minute commute first, then all of Germany and Switzerland
  3. Find alternative job titles and widen the search
  4. Find where the client hired from before and search those companies
  5. Write the candidate CSV, split into with / without work email
  6. List required and desirable skills
  7. Draft a LinkedIn post that does not name the client (checked after writing)
  8. Write a prompt for a banner image

Variables:
  DEFAULT_BASE_URL - OpenAI-compatible endpoint (TokenRouter)
  DEFAULT_MODEL    - model name sent to the router
  TITLE_TAGS       - gender tags and workload notes removed from job titles
  JINA_URL         - Jina Reader: renders JavaScript pages and returns their text (fallback for thin pages)
  MIN_TEXT         - fewer characters than this means the page did not really load
  RATE_LIMIT_WAITS - pauses before retrying when the model provider says 'too many requests'
  TAKEN_DOWN       - phrases that show a job page has been removed
  COOKIE_PATTERN   - id/class names of cookie banners, removed before reading the page
  BROWSER_HEADERS  - request headers for the direct download
  CSV_COLUMNS      - CSV columns, exactly as the brief lists them
  STEP_NAMES       - display name of each step, used in the run log
  IMAGE_MODEL      - default model that turns the banner prompt into a picture (an extra beyond the brief)
  BANNER_SIZE      - LinkedIn banner size in pixels (4:1); the picture is generated at 21:9 and cropped to it
"""
import base64
import csv
import io
import json
import random
import re
import time

import requests
from bs4 import BeautifulSoup
from PIL import Image

import apify_source
from candidates import CITIES, COMMUTE_LIMIT, find_city, search_people, travel_minutes

DEFAULT_BASE_URL = "https://api.tokenrouter.com/v1"
DEFAULT_MODEL = "openai/gpt-6-luna"
IMAGE_MODEL = "google/gemini-3.1-flash-image"
BANNER_SIZE = (1584, 396)
JINA_URL = "https://r.jina.ai/"
MIN_TEXT = 300
RATE_LIMIT_WAITS = [15, 30, 60]  # seconds to wait after "too many requests" (HTTP 429), then retry
TAKEN_DOWN = re.compile(r"no longer (?:available|active|online)|job not found|position has been filled|"
                        r"has been removed|nicht mehr (?:verfügbar|aktiv|online)|bereits besetzt|"
                        r"n'est plus disponible|non è più disponibile", re.I)
COOKIE_PATTERN = re.compile(r"cookie|consent|gdpr", re.I)
BROWSER_HEADERS = {  # look like a normal browser; some career sites refuse unknown clients
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en,de;q=0.8",
}
CSV_COLUMNS = ["name", "surname", "linkedin_url", "job_title", "company",
               "work_email", "country", "city", "skills", "languages"]
STEP_NAMES = ["Read the job advert", "Find matching candidates", "Find alternative job titles",
              "Find where the client hired from", "Create candidate CSV files",
              "List required and desirable skills", "Draft LinkedIn post", "Write banner image prompt"]


# ---------- model calls ----------

def ask_text(client, model, prompt):
    """
    Send one prompt, return the reply text.
    On 'too many requests' (HTTP 429) it waits 15, 30, then 60 seconds before trying again,
    because a per-minute limit does not reset with quick retries.
    No temperature setting: some models (e.g. reasoning models) only accept their default.
    """
    return create_with_retry(client, model=model, messages=[{"role": "user", "content": prompt}]
                             ).choices[0].message.content.strip()


def create_with_retry(client, **request):
    """One chat request; on HTTP 429 wait 15, 30, then 60 seconds and try again."""
    for wait in RATE_LIMIT_WAITS + [None]:
        try:
            return client.chat.completions.create(**request)
        except Exception as e:
            if getattr(e, "status_code", None) != 429 or wait is None:
                raise
            time.sleep(wait)


def generate_banner(client, image_model, prompt):
    """
    Turn the banner prompt into a picture (an extra: the brief only asks for the prompt).
    Image models answer through the same chat endpoint, with the picture as a base64 data URL.
    It is generated wide (21:9) and its middle is cropped to LinkedIn's 1584 x 396.
    Returns (PNG bytes, "") or (None, reason): a failed picture never stops the run.
    """
    prompt += (" Wide composition: keep the job title and the main subject in the middle third, top to bottom, "
               "with calm background above and below, because the image is cropped to a 4:1 strip.")
    try:
        reply = create_with_retry(client, model=image_model, messages=[{"role": "user", "content": prompt}],
                                  extra_body={"modalities": ["image", "text"],
                                              "image_config": {"aspect_ratio": "21:9"}})
        message = reply.choices[0].message
        found = re.search(r"data:image/[\w.+-]+;base64,([A-Za-z0-9+/=]+)",
                          json.dumps(message.model_dump() if hasattr(message, "model_dump") else vars(message)))
        if not found:
            return None, "the image model replied without a picture"
        img = Image.open(io.BytesIO(base64.b64decode(found.group(1)))).convert("RGB")
    except Exception as e:
        return None, str(e)[:150] or type(e).__name__
    width, height = img.size
    target = BANNER_SIZE[0] / BANNER_SIZE[1]
    if width / height > target:   # wider than 4:1: cut the sides
        cut = (width - round(height * target)) // 2
        img = img.crop((cut, 0, width - cut, height))
    else:                         # taller than 4:1: cut top and bottom
        cut = (height - round(width / target)) // 2
        img = img.crop((0, cut, width, height - cut))
    out = io.BytesIO()
    img.resize(BANNER_SIZE, Image.LANCZOS).save(out, "PNG")
    return out.getvalue(), ""


def ask_json(client, model, prompt):
    """Send one prompt that must return a JSON object. Retry once if the reply is not valid JSON."""
    for _ in range(2):
        text = ask_text(client, model, prompt + "\n\nReply with one JSON object only, no other text.")
        match = re.search(r"\{.*\}", text, re.S)
        if match:
            try:
                return json.loads(match.group(0), strict=False)  # allow real line breaks inside text values
            except json.JSONDecodeError:
                pass
    raise ValueError("The model did not return valid JSON twice in a row.")


# ---------- step helpers ----------

def why(error):
    """Short reason for a failed request, e.g. 'HTTP 403' or 'timeout'."""
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return f"HTTP {error.response.status_code}"
    return type(error).__name__


def fetch_direct(url):
    """Download the page and strip it to text. Returns (text, problem); problem is '' when it worked."""
    try:
        page = requests.get(url, timeout=20, headers=BROWSER_HEADERS)
        page.raise_for_status()
    except requests.RequestException as e:
        return "", why(e)
    soup = BeautifulSoup(page.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()
    for tag in soup.find_all(attrs={"id": COOKIE_PATTERN}) + soup.find_all(attrs={"class": COOKIE_PATTERN}):
        tag.decompose()  # cookie banners push the real content down and confuse the model
    text = soup.get_text(" ", strip=True)
    return text, "" if len(text) >= MIN_TEXT else f"only {len(text)} characters of text"


def fetch_rendered(url, jina_key=""):
    """Let Jina Reader open the page like a browser (runs its JavaScript). Returns (text, problem)."""
    headers = {"X-Return-Format": "text"}
    if jina_key:
        headers["Authorization"] = f"Bearer {jina_key}"
    try:
        page = requests.get(JINA_URL + url, timeout=60, headers=headers)
        page.raise_for_status()
    except requests.RequestException as e:
        return "", why(e) + (" (check JINA_API_KEY)" if "401" in why(e) or "403" in why(e) else "")
    text = page.text.strip()
    return text, "" if len(text) >= MIN_TEXT else f"only {len(text)} characters of text"


def advert_page(url):
    """
    jobs.ch and jobup.ch search-result links (…?jobid=<id>) show the advert in a side panel loaded by JavaScript.
    Return the advert's own page instead; any other link is returned unchanged.
    """
    found = re.match(r"https?://(?:www\.)?(jobs|jobup)\.ch/(\w{2})/[^?#]*\?(?:[^#]*&)?jobid=([\w-]+)", url)
    if not found:
        return url
    site, lang, job_id = found.groups()
    section = "vacancies" if site == "jobs" else "jobs"
    return f"https://www.{site}.ch/{lang}/{section}/detail/{job_id}/"


def read_advert(message, jina_key=""):
    """
    Return (url, advert text, how it was read).
    Tries a plain download first; if that gives almost no text, retries through Jina Reader.
    A message without a link is treated as the advert text itself.
    """
    found = re.search(r"https?://\S+", message)
    if not found:
        return None, message, "pasted text"
    url = advert_page(found.group(0).rstrip(").,"))
    text, direct_problem = fetch_direct(url)
    if not direct_problem:
        return url, text[:15000], "direct download"
    if direct_problem in ("HTTP 404", "HTTP 410"):  # a renderer would only read the 'page not found' page
        raise ValueError(f"The advert page does not exist any more ({direct_problem}). "
                         "The job was probably taken down: try a current advert.")
    text, jina_problem = fetch_rendered(url, jina_key)
    if not jina_problem:
        return url, text[:15000], f"Jina Reader (direct download failed: {direct_problem})"
    raise ValueError(f"Could not read the advert. Direct download: {direct_problem}. Jina Reader: {jina_problem}. "
                     "Paste the advert text instead of the link.")


TITLE_TAGS = re.compile(
    r"\s*\((?:[mwdfxa]\s*[/|,]\s*)+[mwdfxa]\)"     # (m/w/d), (w/m/d), (f/m/x)...
    r"|\s*\(all genders?\)|\s*\(gn\)"              # (all genders), (gn)
    r"|\s*\([^)]*\d+\s*%[^)]*\)", re.I)              # (40-60%), (80-100% Stundenlohn)


def clean_title(title):
    """Remove gender tags and workload notes from a job title, so it works as a search term."""
    return re.sub(r"\s{2,}", " ", TITLE_TAGS.sub("", title or "")).strip(" -–|")


def plain_text(text):
    """Remove markdown that LinkedIn would show literally (**bold**, __bold__, # headings)."""
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)
    return re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", text)


def normalise_job(job):
    """
    Accept common variations in the model's reply: the facts wrapped in an outer object
    ({"job": {...}}) or other field names (job_title, city, skills...).
    """
    if "title" not in job and len(job) == 1 and isinstance(next(iter(job.values())), dict):
        job = next(iter(job.values()))
    aliases = {"title": ["job_title", "position", "role"], "company": ["company_name", "employer"],
               "office_city": ["city", "location"], "must_have_skills": ["must_haves", "skills", "required_skills"]}
    for key, others in aliases.items():
        if not job.get(key):
            job[key] = next((job[o] for o in others if job.get(o)), job.get(key))
    if job.get("title"):
        job["title"] = clean_title(job["title"])
    return job


def locate_office(job):
    """Office coordinates: from the city table when known, otherwise the model's estimate."""
    key = find_city(job.get("office_city"))
    if key:
        country, lat, lon, _ = CITIES[key]
        return {"city": key, "country": country, "lat": lat, "lon": lon, "source": "city table"}
    if job.get("office_lat") is None or job.get("office_lon") is None:
        raise ValueError("Could not work out the office location from the advert.")
    return {"city": job.get("office_city"), "country": job.get("office_country"),
            "lat": float(job["office_lat"]), "lon": float(job["office_lon"]), "source": "model estimate"}


def rank(people, must_haves, office, source_companies):
    """
    Add commute and match score, then order: within commute limit first, best match first.
    People in a city missing from the city table get no commute estimate and count as 'wider'.
    A skill matches loosely, so 'Python' matches 'Python (Programming Language)'.
    """
    wanted = [s.lower() for s in must_haves]
    for p in people:
        if p["city"] in CITIES:
            _, lat, lon, _ = CITIES[p["city"]]
            p["commute_minutes"] = travel_minutes(office["lat"], office["lon"], lat, lon)
        else:
            p["commute_minutes"] = None
        p["within_commute"] = p["commute_minutes"] is not None and p["commute_minutes"] <= COMMUTE_LIMIT
        have = [s.strip().lower() for s in p["skills"].split(";") if s.strip()]
        hits = sum(any(w in h or h in w for h in have) for w in wanted)
        p["skill_match"] = round(hits / len(wanted), 2) if wanted else 0
        p["from_source_company"] = any(apify_source.same_company(p["company"], c) for c in source_companies)
    return sorted(people, key=lambda p: (not p["within_commute"], -p["skill_match"],
                                         not p["from_source_company"], p["commute_minutes"] or 999))


def dedupe(people):
    """Drop repeated people (same LinkedIn URL), keeping the first."""
    seen, out = set(), []
    for p in people:
        if p["linkedin_url"] not in seen:
            seen.add(p["linkedin_url"])
            out.append(p)
    return out


def to_csv(people):
    """CSV text with exactly the brief's columns."""
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(people)
    return out.getvalue()


# ---------- the agent ----------

def run(message, client, model, log=lambda step, text: None,
        data_source="sample", apify_token="", apify_mode="Full + email search", jina_key="", image_model=""):
    """
    Run all 8 steps for one message. log(step_number, text) is called after each step.

    Settings:
      data_source - "sample" (generated people, free) or "apify" (real public LinkedIn profiles)
      apify_token - Apify API token, needed when data_source is "apify"
      apify_mode  - Apify actor mode; "Full + email search" also looks for work emails
      jina_key    - optional Jina Reader key (higher rate limit); works without one
      image_model - model that also turns the banner prompt into a picture; '' = prompt only

    Variables:
      rng     - seeded random generator, so the same message gives the same sample candidates
      real    - True when candidates come from Apify
      job     - facts read from the advert (step 1)
      office  - office location used for the commute check
      people  - candidates found so far, across all searches
      result  - everything the run produced, returned at the end
    """
    real = data_source == "apify"
    if real and not apify_token:
        raise ValueError("Apify was selected but no Apify token is set.")
    rng = random.Random(message)
    apify_source.warnings.clear()
    result = {"message": message, "log": [], "data_source": data_source}

    def done(step, text):
        line = f"Step {step}/8 {STEP_NAMES[step - 1]}: {text}"
        result["log"].append(line)
        log(step, line)
        while apify_source.warnings:  # empty Apify searches during this step
            note = "   Warning: " + apify_source.warnings.pop(0)
            result["log"].append(note)
            log(step, note)

    def find(titles, n, found_by, companies=None):
        """One candidate search, from whichever data source is selected."""
        if not real:
            return search_people(titles, job["must_have_skills"], office, n, rng,
                                 companies=companies, found_by=found_by)
        if companies:
            return apify_source.search_at_companies(apify_token, apify_mode, titles, companies, n, found_by)
        return (apify_source.search(apify_token, apify_mode, titles, [office["city"]], n // 2, found_by + ", local")
                + apify_source.search(apify_token, apify_mode, titles, apify_source.WIDE_AREA, n - n // 2, found_by))

    # 1. Read the advert
    url, advert, read_method = read_advert(message, jina_key)

    def extract(text):
        return normalise_job(ask_json(client, model, (
            "Extract facts from this job advert. JSON keys: title (the job title as people would write it on "
            "their profile: no gender tags like (m/w/d), no workload, salary or contract notes), "
            "company (the hiring company), "
            "office_city, office_country, office_lat, office_lon (approximate coordinates of the office city), "
            "seniority (Intern, Junior, Mid, Senior, Lead or Head), seniority_basis ('stated' if the advert names "
            "the level, otherwise 'inferred: ' plus the evidence in at most 8 words, e.g. 'inferred: asks for 3+ "
            "years experience'; null if there is no evidence at all), "
            "must_have_skills (up to 8 concrete, searchable skills: tools, technologies or methods a recruiter "
            "could search a profile for, 1-4 words each, e.g. 'Cisco VPN', 'PKI', 'SQL'; no soft skills, "
            "no languages, no phrases), "
            "required (every requirement for the candidate, as a short entry of at most 8 words: everything listed in "
            "the profile or requirements section, e.g. 'Your profile', 'Ihr Profil', 'What you bring', 'Requirements', "
            "unless the advert marks it as optional) and "
            "desirable (only items the advert marks as optional, e.g. 'nice to have', 'a plus', 'an advantage', "
            "'ideally', 'von Vorteil', 'wünschenswert', 'idealerweise'; same length rule). "
            "required and desirable list skills, experience, qualifications and languages only: no application "
            "documents (CV, photo, references, cover letter), no start dates, working hours or availability. "
            "Use only what the advert says. Use null when something is missing.\n\nADVERT:\n" + text)))

    def no_details(j):
        """No title, or a title without any requirement (e.g. only a line in a search-results list)."""
        return not j.get("title") or not (j.get("must_have_skills") or j.get("required"))

    job = extract(advert)
    if no_details(job) and read_method == "direct download":
        # The page had text, but no job details in it: the advert is probably loaded by JavaScript. Try the renderer.
        rendered, problem = fetch_rendered(url, jina_key)
        if not problem:
            retry = extract(rendered[:15000])
            if retry.get("title") and (not job.get("title") or not no_details(retry)):  # keep whichever read is better
                advert, read_method, job = rendered[:15000], "Jina Reader (the direct download had no job details)", retry
    if not job.get("title"):
        gone = TAKEN_DOWN.search(advert)
        if gone:
            raise ValueError(f"The advert seems to have been taken down: the page says '{gone.group(0)}'. "
                             "Try a current advert.")
        raise ValueError(f"Could not find a job title in the advert (read via {read_method}). "
                         f"The model returned: {json.dumps(job, ensure_ascii=False)[:300]} | "
                         f"The advert text began with: {advert[:200]}")
    job["must_have_skills"] = job.get("must_have_skills") or []
    # Seniority: keep the model's level, but say whether the advert stated it or the model inferred it
    basis = str(job.get("seniority_basis") or "").strip()
    stated = basis.lower() == "stated"
    if not job.get("seniority") or not basis:
        job["seniority"], job["seniority_label"], stated = None, "not stated", False
    else:
        job["seniority_label"] = f"{job['seniority']} ({basis})"
    job["seniority_stated"] = stated
    office = locate_office(job)
    result.update(url=url, job=job, office=office, read_method=read_method)
    done(1, f"{job.get('title')} | {office['city']}, {office['country']} | {job['seniority_label']} | "
            f"must-haves: {', '.join(job['must_have_skills'])} | read via {read_method}")

    # 2. Search by the advert's own title
    people = dedupe(find([job["title"]], 20, "advert title"))
    people = rank(people, job["must_have_skills"], office, [])
    local = sum(p["within_commute"] for p in people)
    done(2, f"{len(people)} found ({'real profiles via Apify' if real else 'sample data'}): {local} within "
            f"{COMMUTE_LIMIT} min of {office['city']}, {len(people) - local} elsewhere in Germany & Switzerland")

    # 3. Alternative titles widen the search
    alt = ask_json(client, model, (
        f"List 6 alternative job titles that people doing the same work as '{job['title']}' "
        f"({job['seniority'] or 'level not stated'}) use on LinkedIn in Germany and Switzerland. Include German titles "
        'where common. JSON: {"alternative_titles": [...]}'))
    alt_titles = [t for t in alt.get("alternative_titles", []) if t.lower() != job["title"].lower()]
    people = dedupe(people + find(alt_titles or [job["title"]], 20, "alternative title"))
    result["alternative_titles"] = alt_titles
    done(3, f"{' | '.join(alt_titles)} -> {len(people)} candidates in total")

    # 4. Companies the client hired from, then search people there.
    #    With Apify: real work history of the client's current staff. Otherwise (or if none found): model estimate.
    sources, note, basis = [], "No hiring company named in the advert, so this step was skipped.", ""
    if job.get("company"):
        if real:
            sources, staff = apify_source.hiring_history(apify_token, job["company"])
            note, basis = (f"From the work history of {staff} current {job['company']} employees found on LinkedIn.",
                           f"from {staff} staff profiles")
        if not sources:
            hist = ask_json(client, model, (
                f"Which companies have current employees of {job['company']} most likely come from, for roles "
                f"like '{job['title']}' in {office['city']}? Use public knowledge of the company, its industry "
                'and competitors. JSON: {"source_companies": [up to 8 names], '
                '"note": "one sentence on how reliable this is"}'))
            sources = [c for c in hist.get("source_companies", []) if c.lower() != job["company"].lower()]
            note, basis = hist.get("note", ""), "estimate"
        if sources:
            people = dedupe(people + find([job["title"]] + alt_titles, 15,
                                          "previous employer of client staff", companies=sources))
    people = rank(people, job["must_have_skills"], office, sources)
    result.update(source_companies=sources, source_note=note, candidates=people)
    done(4, (f"{', '.join(sources)} ({basis}) -> {len(people)} candidates in total"
             if sources else note))

    # 5. CSV files
    with_email = [p for p in people if p["work_email"]]
    without_email = [p for p in people if not p["work_email"]]
    result.update(csv_with_email=to_csv(with_email), csv_without_email=to_csv(without_email))
    statuses = [p.get("email_status") for p in with_email if p.get("email_status")]
    quality = (f" ({statuses.count('verified')} verified, {len(statuses) - statuses.count('verified')} unverified)"
               if statuses else "")
    done(5, f"{len(with_email)} with work email{quality}, {len(without_email)} without")

    # 6. Skills (read together with step 1, from the same advert, to save a model call)
    skills = {"required": job.get("required") or job["must_have_skills"], "desirable": job.get("desirable") or []}
    result["skills"] = skills
    hint = "" if skills["required"] else " (the advert text had no requirements: use the advert's own page or paste its text)"
    done(6, f"{len(skills['required'])} required, {len(skills['desirable'])} desirable{hint}")

    # 7 + 8. LinkedIn post and banner prompt, written in one call, then checked
    role = {k: job.get(k) for k in ("title", "must_have_skills")}
    if job["seniority_stated"]:  # only advertise a level the advert actually states
        role["seniority"] = job["seniority"]
    role["location"] = f"{office['city']}, {office['country']}"
    texts = ask_json(client, model, (
        "Write two texts for a recruitment firm advertising this role. JSON keys:\n"
        "post: a LinkedIn post of 120-180 words. Do not name the hiring company: call it 'our client' and "
        "describe it only by industry. Include the title, location and 3-5 key requirements, and ask people "
        "to send a message to apply. At most 3 hashtags. No emojis. Plain text only, no markdown such as "
        "**bold** or # headings (LinkedIn shows it literally); bullet points with • are fine.\n"
        "banner_prompt: one prompt for an image generator to create a LinkedIn banner (1584 x 396 px). "
        "No company names or logos. The only text in the image is the job title. Describe subject, style "
        "and colours.\n\nROLE:\n" + json.dumps(role)))
    post, banner = plain_text(str(texts.get("post", ""))).strip(), str(texts.get("banner_prompt", "")).strip()
    if not post or not banner:
        raise ValueError("The model did not return both the LinkedIn post and the banner prompt.")

    def hide_client(text):
        """Replace the client's name: 'Our client' at a sentence or line start, 'our client' elsewhere."""
        return re.sub(re.escape(job["company"]),
                      lambda m: "Our client" if re.search(r"(^|[.!?\n]\s*)$", text[:m.start()]) else "our client",
                      text, flags=re.I)

    check = "client not named"
    if job.get("company") and job["company"].lower() in post.lower():
        post, check = hide_client(post), "client name found and replaced with 'our client'"
    result["linkedin_post"] = post
    done(7, f"{len(post.split())} words, {check}")

    if job.get("company") and job["company"].lower() in banner.lower():
        banner = hide_client(banner)
    result["banner_prompt"] = banner
    result["banner_png"], note = None, ""
    if image_model:
        result["banner_png"], problem = generate_banner(client, image_model, banner)
        note = f", banner image created ({image_model})" if result["banner_png"] else f" (no image: {problem})"
    done(8, "banner prompt ready" + note)

    return result
