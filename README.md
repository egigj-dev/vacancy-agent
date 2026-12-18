# Vacancy agent

One message in, a full vacancy set-up out. Send `New role: <job advert link>` and the agent runs 8 steps by itself:

1. Read the advert: title, location, seniority, must-have skills
2. Find candidates: within a 40-minute commute of the office first, then all of Germany and Switzerland
3. Find alternative job titles and widen the search with them
4. Find which companies the client hired from, and search people there
5. Write the candidate CSV, split into `candidates_with_email.csv` and `candidates_without_email.csv`
6. List required and desirable skills
7. Draft a LinkedIn post that does not name the client (the agent checks this after writing it)
8. Write a prompt for a LinkedIn banner image

All results appear on one page, with a single zip download.

The brief lists 8 steps but numbers 7. Here the CSV step and the banner prompt are counted as steps of their own.

## Reading the advert

The agent first downloads the page directly. If that gives almost no text (pages that build the advert with JavaScript, such as Workday career sites), it retries through **Jina Reader**, which opens the page like a browser. If both fail, for example on pages behind a login or bot protection, it asks for the advert text instead. Jina works without a key; a free key (`JINA_API_KEY`) raises its rate limit. The advert's text passes through Jina's servers, which is fine for a public job advert.

**Banner image (extra):** step 8 writes the banner prompt, as the brief asks. With the sidebar switch on, the agent also sends that prompt to an image model (default `google/gemini-3.1-flash-image`, through the same TokenRouter key), generates the picture at 21:9 and crops the middle to LinkedIn's 1584 x 396. If the image fails, the run still finishes with the prompt and the reason in the log.

**Posting:** the agent never posts by itself. The LinkedIn post tab has a copy button and a "Post on LinkedIn" button that opens LinkedIn's post box, so a person reviews every post before it goes out.

## Candidate source: choose in the sidebar

| | Sample data (default) | Apify (real profiles) |
| --- | --- | --- |
| Who | Generated people, clearly fake (`sample-` URLs, `.example` emails) | Public LinkedIn profiles, via the Apify actor `harvestapi/linkedin-profile-search` (no LinkedIn login) |
| Step 4 | Model's estimate of where the client hires from | Real: previous employers of the client's current staff, counted (falls back to the estimate if none are found) |
| Cost | Free | About $12 per 1,000 profiles in "Full + email search" mode; a run uses roughly 60–70 profiles |
| Same link, same result | Yes (seeded) | No (live data) |

**Why sample data is the default:** scraping LinkedIn is against its terms, and real names and emails are personal data under GDPR. With Apify, keep the files private, blur emails in any recording, and delete the files after the review.

**How the Apify searches work:** step 2 searches the advert's title in the office city, then in Germany and Switzerland. Step 3 searches the alternative titles. Step 4 finds people who mention the client, keeps only those whose current employer really is the client, and counts their previous employers. It then searches those companies. The actor's company filter needs LinkedIn company URLs, so company searches use free text, and the code checks each result's current employer.

**Work emails:** the actor returns each email with quality data (`free`, `status`, `qualityScore`). Addresses from free mail services (`free: true`, e.g. Gmail) are personal, so they are never used as work emails. Of the rest, a verified address wins, then the highest score. Step 5 reports how many work emails are verified and how many unverified (usually catch-all company domains), and the app's candidate table shows each email's status. The CSV keeps exactly the brief's columns.

## Other assumptions

- **Commute** is estimated from straight-line distance × 1.3 at 70 km/h. People in a city missing from the city table get no estimate and are listed with the wider group. A routing API would give exact times.
- **Skill match** is loose: "Python" matches "Python (Programming Language)".

## Files

| File | What it does |
| --- | --- |
| `app.py` | The web page: one chat input, candidate source switch, live step log, results in tabs, downloads |
| `.streamlit/config.toml` | Colours of the app (no keys; safe to put on GitHub) |
| `agent.py` | The 8 steps, run in order without any manual step; advert reading with the Jina fallback |
| `candidates.py` | Sample people-search source, city table, commute estimate |
| `apify_source.py` | Real people search through Apify, plus the hiring-history check |
| `test_agent.py` | Offline end-to-end tests with fake model, fake Jina and fake Apify responses |

## Run locally

```
pip install -r requirements.txt
python test_agent.py        # offline checks, no keys needed
streamlit run app.py        # then add your API key in the sidebar
```

## Put it online (free)

1. Create a GitHub repository and upload these files.
2. Go to share.streamlit.io, choose **New app**, pick the repository and `app.py`.
3. Under **Advanced settings → Secrets**, add:
   ```
   LLM_API_KEY = "your TokenRouter key"
   LLM_BASE_URL = "https://api.tokenrouter.com/v1"
   LLM_MODEL = "auto"
   APIFY_TOKEN = "your Apify token"      # optional, only for real profiles
   JINA_API_KEY = "your Jina key"        # optional, higher rate limit
   IMAGE_MODEL = "google/gemini-3.1-flash-image"   # optional: model for the banner picture
   ```
   Change `LLM_MODEL` to a specific model name from your TokenRouter dashboard if `auto` is not available.
4. Set spending limits in TokenRouter and Apify. Every test run by a reviewer uses your credits. If you do not want reviewers to run real-data searches, leave `APIFY_TOKEN` out: they can then only use Apify by typing their own token.

The keys stay in the secrets. The page never shows them.

## Before recording

- Use a real public advert for a job in Germany or Switzerland. Company career pages work best. LinkedIn job posts are behind a login and will not work; paste their text instead.
- Do one full test run first, in the mode you will record.
- Recording (3–5 minutes, one take): open the page, choose the candidate source, send `New role: <link>`, let the 8 steps tick by, then open each tab and click **Download all results (zip)**.
