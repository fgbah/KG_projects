"""
CrewAI GTM Planner - Streamlit chatbot front end.
Run with: streamlit run app.py
(See the notebook for exposing this from Google Colab via localtunnel, same recipe as NewsGenie.)

This is the "CrewAI chatbot" the capstone brief asks for screenshots of: the person chats a brief
in, watches the four agents hand off in a live log, and gets back the finished GTM plan with
links to the generated Markdown/HTML/PDF (and the Google Doc, if Google credentials are configured).
"""
import os
import sys
import uuid
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).parent / "src"))
from gtm_crewai.flow import GTMFlow  # noqa: E402

st.set_page_config(page_title="GTM Planner", page_icon="\U0001F9ED", layout="centered")

if "history" not in st.session_state:
    st.session_state.history = []
if "stage" not in st.session_state:
    st.session_state.stage = "collecting"  # collecting -> ready -> running -> done
if "brief" not in st.session_state:
    st.session_state.brief = {}

QUESTIONS = [
    ("product_name", "What's the product called?"),
    ("product_description", "One-line description of what it does?"),
    ("target_market", "Who's the target market?"),
    ("competitor_domains", "Known competitor domains (comma-separated, e.g. otter.ai,fireflies.ai)?"),
]

st.title("\U0001F9ED GTM Planner")
st.caption("CrewAI multi-agent market research & GTM planning \u2014 Head Planner, Research, Analyst, Strategy agents")

with st.sidebar:
    st.subheader("Run settings")
    mcp_url = st.text_input("MCP server URL", value=os.environ.get("GTM_MCP_URL", "http://127.0.0.1:8811/mcp"))
    st.caption("Needs an OpenAI key (and ideally SerpAPI / Google service-account) set as environment "
              "variables before launching Streamlit. Missing keys degrade gracefully rather than crashing.")
    if st.button("Start over", use_container_width=True):
        st.session_state.history = []
        st.session_state.stage = "collecting"
        st.session_state.brief = {}
        st.rerun()

for turn in st.session_state.history:
    with st.chat_message(turn["role"]):
        st.markdown(turn["content"])

answered = len(st.session_state.brief)

if st.session_state.stage == "collecting" and answered < len(QUESTIONS):
    key, question = QUESTIONS[answered]
    if not st.session_state.history or st.session_state.history[-1]["content"] != question:
        st.session_state.history.append({"role": "assistant", "content": question})
        st.rerun()
    user_msg = st.chat_input("Your answer...")
    if user_msg:
        st.session_state.history.append({"role": "user", "content": user_msg})
        st.session_state.brief[key] = user_msg
        if len(st.session_state.brief) == len(QUESTIONS):
            st.session_state.stage = "ready"
        st.rerun()

elif st.session_state.stage == "ready":
    summary = "\n".join(f"- **{k}**: {v}" for k, v in st.session_state.brief.items())
    with st.chat_message("assistant"):
        st.markdown(f"Here's the brief:\n\n{summary}\n\nReady to research and draft the GTM plan?")
    if st.button("Run the crew", type="primary"):
        st.session_state.stage = "running"
        st.rerun()

elif st.session_state.stage == "running":
    with st.chat_message("assistant"):
        st.markdown("Running Head Planner \u2192 Research \u2192 Analyst \u2192 Strategy \u2192 Docs Writer...")
        progress = st.empty()
        try:
            flow = GTMFlow()
            flow.state.product_name = st.session_state.brief["product_name"]
            flow.state.product_description = st.session_state.brief["product_description"]
            flow.state.target_market = st.session_state.brief["target_market"]
            flow.state.competitor_domains = st.session_state.brief["competitor_domains"]
            flow.state.mcp_url = mcp_url
            flow.kickoff()
            progress.markdown("\n".join(f"- {line}" for line in flow.state.log))

            lines = [f"**KPI check: {'PASS' if flow.state.overall_pass else 'FAIL (see details below)'}**", ""]
            for k in flow.state.kpis:
                lines.append(f"- {k['kpi']}: `{k['value']}` (target {k['target']}) -> {k['status']}")
            files = flow.state.finalize_result.get("files", {})
            if files.get("pdf"):
                lines.append(f"\nPDF: `{files['pdf']}`")
            if flow.state.publish_result.get("ok"):
                lines.append(f"\nGoogle Doc: {flow.state.publish_result.get('url')}")
            elif flow.state.publish_result:
                lines.append(f"\nGoogle Docs not published ({flow.state.publish_result.get('error', 'not configured')}) "
                             "-- local PDF/HTML/Markdown are still available above.")
            answer = "\n".join(lines)
        except Exception as exc:  # noqa: BLE001
            answer = f"Run failed: {exc}"
        st.markdown(answer)
    st.session_state.history.append({"role": "assistant", "content": answer})
    st.session_state.stage = "done"
    st.rerun()

else:
    st.success("Run complete. Click **Start over** in the sidebar to brief another product.")
