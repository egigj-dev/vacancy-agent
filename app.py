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
"""
import io
import json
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
        z.writestr("role.json", json.dumps({"advert": r["url"] or "pasted text", "read_method": r["read_method"],
                                            "data_source": r["data_source"], "job": r["job"], "office": r["office"],
                                            "alternative_titles": r["alternative_titles"],
                                            "source_companies": r["source_companies"],
                                            "source_note": r["source_note"]}, indent=2, ensure_ascii=False))
        z.writestr("run_log.txt", "\n".join(r["log"]))
    return buf.getvalue()


st.set_page_config(page_title="Vacancy agent", layout="wide")
st.title("Vacancy agent")
st.caption("Send one message, for example **New role: https://…job-advert…**. The agent runs all 8 steps "
           "by itself. Choose the candidate source in the sidebar: sample data (not real people) or Apify.")

with st.sidebar:
    st.header("Settings")
    app_key = secret("LLM_API_KEY")
    if app_key:
        st.write("Using the app's API key.")
        api_key = app_key
    else:
        api_key = st.text_input("API key", type="password")
    base_url = st.text_input("API base URL", secret("LLM_BASE_URL", agent.DEFAULT_BASE_URL))
    model = st.text_input("Model", secret("LLM_MODEL", agent.DEFAULT_MODEL))

    st.subheader("Candidate source")
    choice = st.radio("Source", ["Sample data (free)", "Apify (real LinkedIn profiles)"], label_visibility="collapsed")
    data_source = "apify" if choice.startswith("Apify") else "sample"
    apify_token, apify_mode = secret("APIFY_TOKEN"), agent.apify_source.MODES[0]
    if data_source == "apify":
        if apify_token:
            st.write("Using the app's Apify token.")
        else:
            apify_token = st.text_input("Apify token", type="password")
        apify_mode = st.selectbox("Apify mode", agent.apify_source.MODES,
                                  help="Only 'Full + email search' looks for work emails. It costs the most.")
        st.caption("Real people's data: keep the files private and delete them after the review.")
    jina_key = secret("JINA_API_KEY")

message = st.chat_input("New role: <job advert link>")
if message:
    if not api_key:
        st.error("Add an API key in the sidebar first.")
    else:
        st.chat_message("user").write(message)
        with st.chat_message("assistant"):
            with st.status("Running all 8 steps…", expanded=True) as status:
                try:
                    # max_retries: on 'too many requests' (429) or a brief outage, wait and retry, with longer waits each time
                    client = OpenAI(api_key=api_key, base_url=base_url, max_retries=6)
                    st.session_state.result = agent.run(message, client, model,
                                                        log=lambda step, line: st.warning(line.strip()) if line.strip().startswith("Warning:") else st.write("✅ " + line),
                                                        data_source=data_source, apify_token=apify_token,
                                                        apify_mode=apify_mode, jina_key=jina_key)
                    status.update(label="Done: all 8 steps completed", state="complete")
                except Exception as e:
                    status.update(label="Stopped", state="error")
                    st.error(f"The run stopped: {e}")

r = st.session_state.get("result")
if r:
    st.divider()
    st.subheader(f"Results: {r['job']['title']} ({r['office']['city']})")
    st.download_button("Download all results (zip)", bundle(r), "vacancy_results.zip", "application/zip")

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
        st.text_area("LinkedIn post", r["linkedin_post"], height=320)
    with tabs[4]:
        st.text_area("Banner image prompt", r["banner_prompt"], height=200)
    with tabs[5]:
        st.write(", ".join(r["source_companies"]) or "None")
        st.caption(r["source_note"])
    with tabs[6]:
        st.code("\n".join(r["log"]), language=None)
