"""
Offline end-to-end test: runs all 8 steps with a fake model, no internet or API key needed.
Run with: python test_agent.py

Variables:
  ADVERT  - sample advert text (no link, so the page fetch is skipped)
  REPLIES - canned model replies, picked by a phrase in each prompt
"""
import csv
import io
import json
from types import SimpleNamespace

import agent

ADVERT = ("Data Analyst (m/f/d) at Acme Mobility GmbH, Munich. Mid-level. Must have: SQL, Python, Power BI. "
          "Nice to have: dbt, German C1. " * 5)

REPLIES = {
    "Extract facts": {"title": "Data Analyst", "company": "Acme Mobility GmbH", "office_city": "München",
                      "office_country": "Germany", "office_lat": 48.1, "office_lon": 11.6,
                      "seniority": "Mid", "seniority_basis": "inferred: asks for 3+ years",
                      "must_have_skills": ["SQL", "Python", "Power BI"],
                      "required": ["SQL", "Python", "Power BI"], "desirable": ["dbt", "German C1"]},
    "alternative job titles": {"alternative_titles": ["BI Analyst", "Datenanalyst", "Data Analyst"]},
    "most likely come from": {"source_companies": ["BMW", "Siemens", "Acme Mobility GmbH"],
                              "note": "Rough estimate."},
    # A real line break inside the post text (not valid strict JSON): models sometimes reply like this
    "LinkedIn post": '{"post": "Acme Mobility GmbH is hiring a Data Analyst in Munich.\nApply now. #data", '
                     '"banner_prompt": "A clean blue banner with the words Data Analyst."}',
}


def fake_create(model, messages, **kwargs):
    """Return the canned reply whose key phrase appears in the prompt."""
    prompt = messages[-1]["content"]
    if "Extract facts" in prompt and "Data Analyst" not in prompt:  # page without a job in it
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(
            {"title": None, "company": None, "must_have_skills": []})))])
    if "Extract facts" in prompt and "Must have" not in prompt:     # a results list: title, but no requirements
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(
            {"title": "Data Analyst", "office_city": "Zurich", "must_have_skills": [], "required": []})))])
    for phrase, reply in REPLIES.items():
        if phrase in prompt:
            text = reply if isinstance(reply, str) else json.dumps(reply)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])
    raise AssertionError("No canned reply for prompt: " + prompt[:80])


client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)))
r = agent.run(ADVERT, client, "fake-model")

# All 8 steps logged, in order
assert len(r["log"]) == 8 and all(line.startswith(f"Step {i}/8") for i, line in enumerate(r["log"], 1))

# Office found from the city table despite the German spelling
assert r["office"]["city"] == "Munich" and r["office"]["source"] == "city table"

# Duplicate title and the client itself were filtered out
assert "Data Analyst" not in r["alternative_titles"]
assert "Acme Mobility GmbH" not in r["source_companies"]

# CSV split: right columns, emails only in one file, nobody lost
with_rows = list(csv.DictReader(io.StringIO(r["csv_with_email"])))
without_rows = list(csv.DictReader(io.StringIO(r["csv_without_email"])))
assert list(with_rows[0].keys()) == agent.CSV_COLUMNS
assert all(row["work_email"] for row in with_rows) and not any(row["work_email"] for row in without_rows)
assert len(with_rows) + len(without_rows) == len(r["candidates"]) == 55

# Local candidates come before the rest
flags = [p["within_commute"] for p in r["candidates"]]
assert any(flags) and flags == sorted(flags, reverse=True)

# Inferred seniority is labelled as inferred and kept out of the post's role facts
assert r["job"]["seniority_label"] == "Mid (inferred: asks for 3+ years)" and not r["job"]["seniority_stated"]
assert "Mid (inferred" in r["log"][0]

# Titles are cleaned for searching, posts lose markdown
assert agent.clean_title("Data Analyst (m/w/d)") == "Data Analyst"
assert agent.clean_title("Sales Advisor im Schmuck Bereich (40-60% Stundenlohn)") == "Sales Advisor im Schmuck Bereich"
assert agent.clean_title("Data Scientist (w/m/d) – Applied AI") == "Data Scientist – Applied AI"
assert agent.plain_text("Join as **Data Analyst** in __Munich__\n## Apply") == "Join as Data Analyst in Munich\nApply"

# Step 7 check replaced the client's name
assert "acme" not in r["linkedin_post"].lower() and r["linkedin_post"].startswith("Our client")

# Same message gives the same sample candidates
assert agent.run(ADVERT, client, "fake-model")["csv_with_email"] == r["csv_with_email"]
print("Sample mode:\n" + "\n".join(r["log"]))


# ---------- JavaScript page: plain download is empty, Jina Reader gets the text ----------

def fake_get(url, **kwargs):
    """Plain download returns an empty JS shell; the Jina Reader URL returns the rendered text."""
    if url.startswith(agent.JINA_URL):
        return SimpleNamespace(text=ADVERT, raise_for_status=lambda: None)
    return SimpleNamespace(text="<html><body><div id='app'></div><script>load()</script></body></html>",
                           raise_for_status=lambda: None)


agent.requests.get = fake_get
r2 = agent.run("New role: https://jobs.example/123", client, "fake-model")
assert r2["read_method"].startswith("Jina Reader") and len(r2["log"]) == 8


def blocked_get(url, **kwargs):
    """Site answers 403, Jina answers 401: the error must name both reasons."""
    code = 401 if url.startswith(agent.JINA_URL) else 403

    def fail():
        raise agent.requests.HTTPError(response=SimpleNamespace(status_code=code))
    return SimpleNamespace(text="", raise_for_status=fail)


def menu_only_get(url, **kwargs):
    """Long page with a cookie banner and menus but no job (loaded by JavaScript); Jina has the advert."""
    if url.startswith(agent.JINA_URL):
        return SimpleNamespace(text=ADVERT, raise_for_status=lambda: None)
    html = ("<html><body><div class='cookie-banner'>We use cookies " + "x " * 200 + "</div>"
            "<main>" + "Jobs Career Students Graduates Professionals Stories " * 20 + "</main></body></html>")
    return SimpleNamespace(text=html, raise_for_status=lambda: None)


agent.requests.get = menu_only_get
r4 = agent.run("New role: https://careers.example/job/1", client, "fake-model")
assert r4["read_method"].startswith("Jina Reader (the direct download had no job details)") and r4["job"]["title"]
text, problem = agent.fetch_direct("https://careers.example/job/1")
assert "cookies" not in text and not problem    # banner removed, menus long enough to pass the length check

# ---------- search-results links and pages with a title but no requirements ----------
assert agent.advert_page("https://www.jobup.ch/en/jobs/?location=z%C3%BCrich&term=&jobid=f30032a6-9156") == \
    "https://www.jobup.ch/en/jobs/detail/f30032a6-9156/"
assert agent.advert_page("https://www.jobs.ch/de/stellenangebote/?jobid=84d26494-9b6d&term=") == \
    "https://www.jobs.ch/de/vacancies/detail/84d26494-9b6d/"
assert agent.advert_page("https://careers.example/job/1?jobid=5") == "https://careers.example/job/1?jobid=5"

requested = []


def results_list_get(url, **kwargs):
    """The direct page is a results list (title only); Jina renders the full advert."""
    requested.append(url)
    if url.startswith(agent.JINA_URL):
        return SimpleNamespace(text=ADVERT, raise_for_status=lambda: None)
    page = "<html><body><main>" + "Data Analyst · Zurich · 80-100% · 2 days ago " * 15 + "</main></body></html>"
    return SimpleNamespace(text=page, raise_for_status=lambda: None)


agent.requests.get = results_list_get
r6 = agent.run("New role: https://www.jobup.ch/en/jobs/?location=zurich&jobid=abc-123", client, "fake-model")
assert requested[0] == "https://www.jobup.ch/en/jobs/detail/abc-123/"           # link rewritten to the advert page
assert r6["read_method"].startswith("Jina Reader (the direct download had no job details)")
assert r6["skills"]["required"] and "no requirements" not in r6["log"][5]

def removed_get(url, **kwargs):
    """A job board page saying the listing was removed."""
    page = "<html><body><main>" + "Jobs Videos Magazine Events " * 20 + \
           "<h1>Job Not Found</h1><p>This job listing has been removed or is no longer available.</p></main></body></html>"
    return SimpleNamespace(text=page, raise_for_status=lambda: None)


agent.requests.get = removed_get
try:
    agent.run("New role: https://jobs.example/old", client, "fake-model")
    raise AssertionError("should fail")
except ValueError as e:
    assert "taken down" in str(e) and "Job Not Found" in str(e), e

agent.requests.get = blocked_get
try:
    agent.run("New role: https://jobs.example/123", client, "fake-model")
    raise AssertionError("should fail")
except ValueError as e:
    assert "Direct download: HTTP 403" in str(e) and "Jina Reader: HTTP 401 (check JINA_API_KEY)" in str(e), e
agent.requests.get = fake_get


# ---------- Apify mode with fake actor responses ----------

def profile(first, city, company, email=None, past=(), skills=("SQL", "Python (Programming Language)")):
    """A profile shaped like the actor's documented output."""
    p = {"linkedinUrl": f"https://www.linkedin.com/in/{first.lower()}-test", "firstName": first, "lastName": "Test",
         "headline": "Analyst", "location": {"parsed": {"city": city, "countryFull": "Germany"}},
         "experience": [{"position": "Data Analyst", "companyName": company, "endDate": {"text": "Present"}}]
         + [{"position": "Analyst", "companyName": c, "endDate": {"text": "2022"}} for c in past],
         "skills": [{"name": s} for s in skills], "languages": [{"name": "German"}, {"name": "English"}]}
    if email:   # shaped like the actor's real output (checked on a live run)
        p["emails"] = [{"email": email, "free": False, "status": "valid", "qualityScore": 90}]
    return p


calls = []


def fake_post(url, json=None, **kwargs):
    """Answer like the actor would, based on the search input."""
    calls.append(json)
    q, locs = json.get("searchQuery", ""), json.get("locations", [])
    if q == '"Acme Mobility GmbH"':      # hiring history: 2 real staff, 1 person who only mentions Acme
        items = [profile("Ana", "Munich", "Acme Mobility GmbH", past=("BMW", "Siemens", "TU Munich University")),
                 profile("Ben", "Munich", "Acme Mobility GmbH", past=("BMW", "Freelance (Consulting)")),
                 profile("Cleo", "Berlin", "Other AG", past=("Acme Mobility GmbH",))]
    elif q:                               # search at source companies: one real match, one to filter out
        items = [profile("Dora", "Zurich", "BMW Group", email="dora@bmw.example"),
                 profile("Emil", "Hamburg", "Random GmbH")]
    elif locs == ["Munich"]:              # local search
        items = [profile("Fynn", "München", "Isar AG", email="fynn@isar.example"),
                 profile("Gia", "Freising", "Isar AG")]
    else:                                 # wider search: one duplicate, one city missing from the table
        items = [profile("Fynn", "München", "Isar AG", email="fynn@isar.example"),
                 profile("Hugo", "Kiel", "Nord AG", skills=("Excel",))]
    return SimpleNamespace(json=lambda: items, raise_for_status=lambda: None)


agent.apify_source.requests.post = fake_post
r3 = agent.run(ADVERT, client, "fake-model", data_source="apify", apify_token="test-token")
people = {p["name"]: p for p in r3["candidates"]}

assert r3["source_companies"] == ["BMW", "Siemens"]                     # real history, counted, non-staff dropped
assert "from 2 staff profiles" in r3["log"][3]
assert len(people) == len(r3["candidates"])                             # Fynn found twice, kept once
assert "Emil" not in people and people["Dora"]["from_source_company"]   # company check applied
assert people["Fynn"]["city"] == "Munich" and people["Fynn"]["within_commute"]
assert people["Hugo"]["commute_minutes"] is None and not people["Hugo"]["within_commute"]
assert people["Fynn"]["skill_match"] == 0.67                            # SQL + 'Python (Programming Language)'
flags = [p["within_commute"] for p in r3["candidates"]]
assert flags == sorted(flags, reverse=True)
assert "(2 verified, 0 unverified)" in r3["log"][4]

# Email choice: personal (free) addresses are never work emails; verified beats risky
pe = agent.apify_source.pick_email
assert pe({"emails": [{"email": "a@gmail.com", "free": True, "status": "valid", "qualityScore": 99}]}) == ("", "")
assert pe({"emails": [{"email": "x@co.example", "free": False, "status": "risky", "qualityScore": 60},
                      {"email": "y@co.example", "free": False, "status": "valid", "qualityScore": 90}]}) == ("y@co.example", "verified")
assert pe({"emails": [{"email": "z@co.example", "free": False, "status": "risky", "qualityScore": 60}]}) == ("z@co.example", "unverified")
with_rows = list(csv.DictReader(io.StringIO(r3["csv_with_email"])))
assert {row["name"] for row in with_rows} == {"Fynn", "Dora"}
assert all(c.get("profileScraperMode") for c in calls) and calls[0]["locations"] == ["Munich"]
try:
    agent.run(ADVERT, client, "fake-model", data_source="apify")
    raise AssertionError("should need a token")
except ValueError:
    pass
print("\nApify mode:\n" + "\n".join(r3["log"]))


# ---------- rate limit: two 429s, then success; waits are skipped in the test ----------
class Limited(Exception):
    status_code = 429


attempts = {"n": 0}


def flaky_create(model, messages, **kwargs):
    attempts["n"] += 1
    if attempts["n"] <= 2:
        raise Limited("Too many requests")
    return fake_create(model, messages)


agent.time.sleep = lambda s: None
agent.requests.get = fake_get
flaky = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=flaky_create)))
r5 = agent.run(ADVERT, flaky, "fake-model")
assert len(r5["log"]) == 8 and attempts["n"] >= 3
calls = {"n": 0}


def counting_create(model, messages, **kwargs):
    calls["n"] += 1
    return fake_create(model, messages)


agent.run(ADVERT, SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=counting_create))), "m")
assert calls["n"] == 4, calls   # extract, alternative titles, hiring sources, post + banner

# ---------- Apify limit reached: empty searches are explained in the log ----------
agent.apify_source.requests.post = lambda url, json=None, **kw: SimpleNamespace(json=lambda: [], raise_for_status=lambda: None)
r5 = agent.run(ADVERT, client, "fake-model", data_source="apify", apify_token="test-token")
notes = [l for l in r5["log"] if l.strip().startswith("Warning:")]
assert notes and all("Apify limit" in n for n in notes), notes
assert r5["log"][1].startswith("Step 2/8") and r5["log"][2].strip().startswith("Warning:")   # shown under its step
assert "most likely blocked" not in agent.apify_source.empty_search_note("x", 60)            # slow + empty = no matches
assert not agent.apify_source.warnings                                                       # all written to the log
agent.apify_source.requests.post = fake_post
print("\nApify limit run:\n" + "\n".join(r5["log"][:4]))

# ---------- banner image (extra beyond the brief) ----------
import base64 as _b64
from PIL import Image as _Image


def png_data_url(width, height):
    """A plain test picture as a base64 data URL, the way image models return it."""
    buf = io.BytesIO(); _Image.new("RGB", (width, height), (31, 90, 67)).save(buf, "PNG")
    return "data:image/png;base64," + _b64.b64encode(buf.getvalue()).decode()


def image_client(reply_message=None, error=None):
    """Fake client: text calls go to fake_create, calls to the image model return reply_message (or raise)."""
    def create(model, messages, **kwargs):
        if model != "image-model":
            return fake_create(model, messages, **kwargs)
        assert kwargs["extra_body"]["modalities"] == ["image", "text"]
        if error:
            raise error
        return SimpleNamespace(choices=[SimpleNamespace(message=reply_message)])
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


ok = image_client(SimpleNamespace(content="Here it is", images=[{"type": "image_url",
                                                                 "image_url": {"url": png_data_url(2100, 900)}}]))
r7 = agent.run(ADVERT, ok, "fake-model", image_model="image-model")
assert _Image.open(io.BytesIO(r7["banner_png"])).size == (1584, 396)               # 21:9 cropped to LinkedIn's 4:1
assert "banner image created" in r7["log"][-1]
r8 = agent.run(ADVERT, image_client(SimpleNamespace(content="Sorry, text only")), "fake-model", image_model="image-model")
assert r8["banner_png"] is None and "no image" in r8["log"][-1] and r8["banner_prompt"]   # run still finishes
r9 = agent.run(ADVERT, image_client(error=RuntimeError("model not found")), "fake-model", image_model="image-model")
assert r9["banner_png"] is None and "model not found" in r9["log"][-1]
assert agent.run(ADVERT, client, "fake-model")["banner_png"] is None                 # no image model: prompt only
print("\nBanner: " + r7["log"][-1] + " | " + r9["log"][-1])

print("\nAll checks passed.")
