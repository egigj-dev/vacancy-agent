"""
Web page for the vacancy agent. Run with: streamlit run app.py

Variables:
  app_key     - API key stored in Streamlit secrets (never shown on the page)
  api_key     - key used for the run: app_key, or one the visitor types in the sidebar
  base_url    - OpenAI-compatible endpoint (TokenRouter by default)
  model       - model name sent to the endpoint
  data_source - "sample" (generated people) or "apify" (real public LinkedIn profiles)
  apify_token - Apify token from secrets (APIFY_TOKEN) or typed in the sidebar
  apify_mode  - Apify actor mode (only "Full + email search" looks for emails)
  jina_key    - optional Jina Reader key from secrets (JINA_API_KEY)
  message     - the one starting message, e.g. "New role: <job advert link>"
  st.session_state.result - output of the last run, kept so download clicks do not rerun the agent

Design: colours come from .streamlit/config.toml; STYLE adds fonts, cards and the sidebar wave;
HERO is the header with the illustration; HOW_IT_WORKS lists the 8 steps.
"""
import io
import json
import urllib.parse
import zipfile

import streamlit as st
from openai import OpenAI

import agent


def secret(name, default=""):
    """Read a Streamlit secret, or return default when it is not set."""
    try:
        return st.secrets[name]
    except Exception:
        return default


def bundle(r):
    """All outputs of a run as one zip file."""
    buf = io.BytesIO()
    skills = r["skills"]
    skills_md = ("# Required skills\n" + "".join(f"- {s}\n" for s in skills.get("required", []))
                 + "\n# Desirable skills\n" + "".join(f"- {s}\n" for s in skills.get("desirable", [])))
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("candidates_with_email.csv", r["csv_with_email"])
        z.writestr("candidates_without_email.csv", r["csv_without_email"])
        z.writestr("skills.md", skills_md)
        z.writestr("linkedin_post.txt", r["linkedin_post"])
        z.writestr("banner_prompt.txt", r["banner_prompt"])
        if r.get("banner_png"):
            z.writestr("banner.png", r["banner_png"])
        z.writestr("role.json", json.dumps({"advert": r["url"] or "pasted text", "read_method": r["read_method"],
                                            "data_source": r["data_source"], "job": r["job"], "office": r["office"],
                                            "alternative_titles": r["alternative_titles"],
                                            "source_companies": r["source_companies"],
                                            "source_note": r["source_note"]}, indent=2, ensure_ascii=False))
        z.writestr("run_log.txt", "\n".join(r["log"]))
    return buf.getvalue()


# ---------- design ----------
# GREEN / PALE - main and light accent colours (the same as in config.toml)
GREEN, PALE = "#1F5A43", "#E3EBE1"
WAVE = ("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 400 160'>"
        "<path d='M0 70 C90 10 190 120 400 40 L400 160 L0 160Z' fill='%23E3EBE1'/>"
        "<path d='M0 115 C120 60 250 150 400 95 L400 160 L0 160Z' fill='%23D5E1D2'/></svg>")
STYLE = f"""<style>
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap');
.stApp {{ font-family: 'Plus Jakarta Sans', sans-serif; }}
.block-container {{ max-width: 1100px; padding-top: 2.5rem; }}
[data-testid="stSidebar"] {{ background: #F3F5F1 url("{WAVE}") no-repeat bottom / 100% auto;
  border-right: 1px solid #E6EAE3; }}
[data-testid="stSidebar"] [data-baseweb="input"], [data-testid="stSidebar"] [data-baseweb="select"] > div {{
  border-radius: 14px; background: #ECF0E9; }}
[data-testid="stSidebar"] [data-baseweb="input"] *, [data-testid="stSidebar"] [data-baseweb="select"] * {{
  background: transparent; }}
[data-testid="stExpander"] details {{ border: 1px solid #E6EAE3; border-radius: 18px; background: #F4F6F2; }}
[data-testid="stExpander"] summary {{ padding: 1rem 1.2rem; font-weight: 600; }}
[data-testid="stChatInput"] {{ border-radius: 18px; box-shadow: 0 4px 18px rgba(31,90,67,.08); }}
[data-testid="stChatInput"], [data-testid="stChatInput"] > div, [data-testid="stChatInput"] textarea {{ background: #FFFFFF; }}
[data-testid^="stChatMessageAvatar"] {{ background: {GREEN}; color: white; border-radius: 10px; }}
[data-testid^="stChatMessageAvatar"] * {{ color: white; }}
[data-testid="stChatInput"] button {{ background: {GREEN}; border-radius: 50%; }}
[data-testid="stChatInput"] button svg {{ fill: white; color: white; }}
.stTabs [data-baseweb="tab"] {{ font-weight: 600; }}
.side-head {{ display: flex; align-items: center; gap: .8rem; font-size: 1.35rem; font-weight: 600;
  padding-bottom: .9rem; border-bottom: 1px solid #E2E7DF; margin-bottom: .4rem; }}
.side-head .icon {{ background: {PALE}; border-radius: 12px; width: 44px; height: 44px;
  display: flex; align-items: center; justify-content: center; }}
.hero {{ display: flex; align-items: center; gap: 2.5rem; margin: .5rem 0 1.8rem; }}
.hero h1 {{ font-family: 'Plus Jakarta Sans', sans-serif; font-size: 3.1rem; font-weight: 800;
  letter-spacing: -.02em; margin: 0 0 .6rem; padding: 0; color: #18231E; }}
.hero p {{ font-size: 1.08rem; line-height: 1.65; color: #3C4A43; margin: 0; }}
@media (max-width: 760px) {{ .hero {{ flex-direction: column; align-items: flex-start; gap: 1rem; }}
  .hero svg {{ width: 200px; }} }}
</style>"""
# Header illustration: a profile card with a check badge on a soft green blob
ILLUSTRATION = f"""<svg width="300" height="230" viewBox="0 0 300 230" xmlns="http://www.w3.org/2000/svg">
<path d="M40 60 C80 5 200 0 245 55 C290 110 260 205 165 212 C70 219 -5 160 40 60Z" fill="{PALE}"/>
<rect x="58" y="62" width="170" height="118" rx="12" fill="#FBFCFA" stroke="#8FA898" stroke-width="3"/>
<circle cx="105" cy="105" r="15" fill="none" stroke="{GREEN}" stroke-width="4"/>
<path d="M78 150 C78 128 132 128 132 150 Z" fill="#9DB6A5" stroke="{GREEN}" stroke-width="4" stroke-linejoin="round"/>
<rect x="150" y="98" width="55" height="7" rx="3.5" fill="#C9D6CC"/>
<rect x="150" y="116" width="55" height="7" rx="3.5" fill="#C9D6CC"/>
<rect x="150" y="134" width="35" height="7" rx="3.5" fill="#C9D6CC"/>
<circle cx="230" cy="64" r="9" fill="#D3DDD4"/>
<path d="M238 22 l5 16 M258 26 l-7 14 M276 44 l-15 7 M280 64 l-16 -1" stroke="{GREEN}" stroke-width="4" stroke-linecap="round"/>
<circle cx="228" cy="176" r="30" fill="{GREEN}"/>
<path d="M214 176 l9 9 l18 -19" fill="none" stroke="white" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>
</svg>"""
HERO = f"""<div class="hero">{ILLUSTRATION}<div><h1>Vacancy agent</h1>
<p>Send one message, for example <b>New role: [job advert link]</b><br>
The agent runs all 8 steps by itself. Choose the candidate source in the sidebar:
sample data (generated people) or Apify (real LinkedIn profiles).</p></div></div>"""
GEAR = (f'<svg width="22" height="22" viewBox="0 0 24 24" fill="{GREEN}"><path d="M19.4 13a7.6 7.6 0 0 0 0-2l2.1-1.6'
        '-2-3.5-2.5 1a7.4 7.4 0 0 0-1.7-1L15 3h-4l-.4 2.7a7.4 7.4 0 0 0-1.7 1l-2.5-1-2 3.5L6.6 11a7.6 7.6 0 0 0 0 2'
        'l-2.1 1.6 2 3.5 2.5-1a7.4 7.4 0 0 0 1.7 1L11 21h4l.4-2.7a7.4 7.4 0 0 0 1.7-1l2.5 1 2-3.5zM13 15.5'
        'a3.5 3.5 0 1 1 0-7 3.5 3.5 0 0 1 0 7z" transform="translate(-1 0)"/></svg>')
HOW_IT_WORKS = """The agent reads the advert, then runs these steps without any further input:

1. **Read the advert:** title, office location, seniority and must-have skills
2. **Find candidates:** within 40 minutes of the office first, then across Germany and Switzerland
3. **Alternative job titles:** widen the search with titles people use for the same work
4. **Where the client hired from:** companies its staff came from, then search people there
5. **CSV files:** candidates with and without a work email
6. **Skills:** required and desirable
7. **LinkedIn post:** without naming the client
8. **Banner prompt:** for an image generator

All results then arrive together, with one zip download."""

# ---------- page ----------
st.set_page_config(page_title="Vacancy agent", page_icon="✅", layout="wide")
st.markdown(STYLE, unsafe_allow_html=True)
st.markdown(HERO, unsafe_allow_html=True)

with st.sidebar:
    st.markdown(f'<div class="side-head"><div class="icon">{GEAR}</div>Settings</div>', unsafe_allow_html=True)
    app_key = secret("LLM_API_KEY")
    base_url = secret("LLM_BASE_URL", agent.DEFAULT_BASE_URL)
    model = secret("LLM_MODEL", agent.DEFAULT_MODEL)
    if app_key:
        # The app's own key: endpoint and model are fixed, so a visitor cannot send the key to another server
        api_key = app_key
    else:
        # No key in secrets (e.g. running locally): the visitor brings their own key and may pick endpoint and model
        api_key = st.text_input("API key", type="password")
        base_url = st.text_input("API base URL", base_url)
        model = st.selectbox("Model", [model], accept_new_options=True,
                             help="Type another model name to use a different one.")
        st.divider()

    st.subheader("Candidate source")
    choice = st.radio("Source", ["Sample data (demo)", "Apify (real LinkedIn profiles)"], label_visibility="collapsed")
    data_source = "apify" if choice.startswith("Apify") else "sample"
    apify_token, apify_mode = secret("APIFY_TOKEN"), agent.apify_source.MODES[0]
    if data_source == "apify":
        apify_token = apify_token or st.text_input("Apify token", type="password")
        apify_mode = st.selectbox("Apify mode", agent.apify_source.MODES,
                                  help="Only 'Full + email search' looks for work emails. It costs the most.")
        st.caption("Real people's data: keep the files private and delete them after the review.")
    jina_key = secret("JINA_API_KEY")
    st.subheader("Banner")
    # make_image - also turn the banner prompt into a picture (one extra model call, a few cents)
    make_image = st.toggle("Generate the banner image", value=True,
                           help="Uses one extra model call. If it fails, you still get the prompt.")
    image_model = secret("IMAGE_MODEL", agent.IMAGE_MODEL) if make_image else ""

st.expander("**How it works**   The 8 steps the agent runs by itself", icon=":material/info:").markdown(HOW_IT_WORKS)
message = st.container().chat_input("New role: <job advert link>")
if message:
    if not api_key:
        st.error("Add an API key in the sidebar first.")
    else:
        st.chat_message("user", avatar=":material/person:").write(message)
        with st.chat_message("assistant", avatar=":material/smart_toy:"):
            with st.status("Running all 8 steps…", expanded=True) as status:
                try:
                    # max_retries: on 'too many requests' (429) or a brief outage, wait and retry, with longer waits each time
                    client = OpenAI(api_key=api_key, base_url=base_url, max_retries=6)
                    st.session_state.result = agent.run(message, client, model,
                                                        log=lambda step, line: st.warning(line.strip()) if line.strip().startswith("Warning:") else st.write("✅ " + line),
                                                        data_source=data_source, apify_token=apify_token,
                                                        apify_mode=apify_mode, jina_key=jina_key,
                                                        image_model=image_model)
                    status.update(label="Done: all 8 steps completed", state="complete")
                except Exception as e:
                    status.update(label="Stopped", state="error")
                    st.error(f"The run stopped: {e}")

r = st.session_state.get("result")
if r:
    st.divider()
    st.subheader(f"Results: {r['job']['title']} ({r['office']['city']})")
    st.download_button("Download all results (zip)", bundle(r), "vacancy_results.zip", "application/zip",
                       type="primary", icon=":material/download:")

    tabs = st.tabs(["Role", "Candidates", "Skills", "LinkedIn post", "Banner prompt",
                    "Hiring sources", "Run log"])
    with tabs[0]:
        st.json({"advert": r["url"], **r["job"], "office": r["office"],
                 "alternative_titles": r["alternative_titles"]})
    with tabs[1]:
        kind = "real candidates (Apify)" if r["data_source"] == "apify" else "sample candidates"
        st.write(f"{len(r['candidates'])} {kind}. Within {agent.COMMUTE_LIMIT} min of the office "
                 "first, then the rest of Germany & Switzerland, best skill match first.")
        st.dataframe(r["candidates"], width="stretch")
        c1, c2 = st.columns(2)
        c1.download_button("candidates_with_email.csv", r["csv_with_email"],
                           "candidates_with_email.csv", "text/csv")
        c2.download_button("candidates_without_email.csv", r["csv_without_email"],
                           "candidates_without_email.csv", "text/csv")
    with tabs[2]:
        st.markdown("**Required**\n" + "".join(f"\n- {s}" for s in r["skills"].get("required", [])))
        st.markdown("**Desirable**\n" + "".join(f"\n- {s}" for s in r["skills"].get("desirable", [])))
    with tabs[3]:
        # A person reviews and posts it: the agent never posts by itself.
        # share_url opens LinkedIn's post box; the text= part is not an official LinkedIn feature,
        # so if LinkedIn ignores it, paste the post with the copy icon (top right of the box).
        st.caption("Review the post, then copy it (icon at the top right) or open LinkedIn. Nothing is posted automatically.")
        st.code(r["linkedin_post"], language=None, wrap_lines=True)
        share_url = "https://www.linkedin.com/feed/?shareActive=true&text=" + urllib.parse.quote(r["linkedin_post"])
        st.link_button("Post on LinkedIn", share_url, type="primary", icon=":material/open_in_new:")
    with tabs[4]:
        if r.get("banner_png"):
            st.image(r["banner_png"], caption="LinkedIn banner, 1584 x 396")
            st.download_button("Download banner (PNG)", r["banner_png"], "banner.png", "image/png",
                               icon=":material/image:")
        st.text_area("Banner image prompt", r["banner_prompt"], height=200)
    with tabs[5]:
        st.write(", ".join(r["source_companies"]) or "None")
        st.caption(r["source_note"])
    with tabs[6]:
        st.code("\n".join(r["log"]), language=None)
