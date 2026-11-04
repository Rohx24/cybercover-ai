"""
Streamlit chat UI for CyberCover AI.

The frontend is deliberately "dumb": it sends messages to the FastAPI backend
and displays what comes back. It does no calculations of its own.
Run with:  streamlit run app.py
"""

import os
import uuid

import requests
import streamlit as st

BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000")
REQUEST_TIMEOUT_SECONDS = 90  # LLM calls can be slow
SCENARIO_TITLES = {
    "posture_score": "Security posture score",
    "breach_exposure": "Breach exposure & suggested cover",
    "phishing_risk": "Phishing risk",
}


# POST a chat message to the backend. Any network or parsing problem becomes
# an "error" reply, so the UI never crashes.
def send_message(session_id: str, message: str) -> dict:
    try:
        response = requests.post(
            f"{BACKEND_URL}/api/chat",
            json={"session_id": session_id, "message": message},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        return response.json()  # error responses are JSON too
    except (requests.RequestException, ValueError):
        return {"type": "error", "message": f"Could not reach the backend at {BACKEND_URL}."}


# GET the saved assessments for this session (newest first).
def fetch_history(session_id: str) -> list[dict] | None:
    try:
        response = requests.get(
            f"{BACKEND_URL}/api/history",
            params={"session_id": session_id},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError):
        return None


# Show the headline numbers for a calculator output as metric cards.
# Values are displayed exactly as the backend calculated them.
def render_summary(scenario: str, output: dict) -> None:
    left, right = st.columns(2)
    if scenario == "posture_score":
        left.metric("Security score", f"{output['score']}/100")
        right.metric("Risk band", output["band"])
        for gap in output["gaps"]:
            st.markdown(f"- **{gap['recommendation']}** (+{gap['points_lost']} points)")
    elif scenario == "breach_exposure":
        display = output["display"]
        left.metric(
            "Expected loss range",
            f"{display['expected_loss_low']} – {display['expected_loss_high']}",
        )
        right.metric("Suggested cover", display["suggested_cover"])
    elif scenario == "phishing_risk":
        left.metric("Risk level", output["risk_level"])
        right.metric("Likely clickers", output["likely_clickers"])
        st.caption(output["reason"])


# Show a full result: summary first, then the explanation, then assumptions.
# Blank or non-text assumption items are skipped so no empty bullets appear.
def render_result(result: dict) -> None:
    st.subheader(SCENARIO_TITLES.get(result["scenario"], result["scenario"]))
    render_summary(result["scenario"], result["calculator_output"])
    st.markdown(result["explanation"])
    with st.expander("Assumptions used by the calculator"):
        for assumption in result["assumptions"]:
            if isinstance(assumption, str) and assumption.strip():
                st.markdown(f"- {assumption}")


# Draw one chat bubble. Results get the rich layout, errors are shown in red.
def render_message(entry: dict) -> None:
    with st.chat_message(entry["role"]):
        if entry.get("type") == "error":
            st.error(entry["content"])
        elif entry.get("result"):
            render_result(entry["result"])
        else:
            st.markdown(entry["content"])


# Sidebar button that lists past assessments for this session.
def render_sidebar(session_id: str) -> None:
    st.sidebar.header("CyberCover AI")
    st.sidebar.caption(f"Session: `{session_id[:8]}`")
    if not st.sidebar.button("Show assessment history"):
        return
    history = fetch_history(session_id)
    if history is None:
        st.sidebar.error("Could not load history.")
    elif not history:
        st.sidebar.info("No assessments yet.")
    for item in history or []:
        title = SCENARIO_TITLES.get(item["scenario"], item["scenario"])
        with st.sidebar.expander(f"{title} · {item['created_at'][:16]}"):
            st.json(item["result"])


# Page entry point: set up per-browser-session state, then draw the chat.
def main() -> None:
    st.set_page_config(page_title="CyberCover AI", page_icon="🛡️")
    st.title("🛡️ CyberCover AI")
    st.caption("Describe your company's security setup in plain English.")

    # st.session_state survives reruns but is unique per browser tab.
    if "session_id" not in st.session_state:
        st.session_state.session_id = str(uuid.uuid4())
    if "chat" not in st.session_state:
        st.session_state.chat = []

    render_sidebar(st.session_state.session_id)
    for entry in st.session_state.chat:
        render_message(entry)

    prompt = st.chat_input("e.g. We have 25 staff, use MFA and back up daily...")
    if not prompt:
        return

    user_entry = {"role": "user", "content": prompt}
    st.session_state.chat.append(user_entry)
    render_message(user_entry)

    with st.spinner("Thinking..."):
        reply = send_message(st.session_state.session_id, prompt)
    assistant_entry = {
        "role": "assistant",
        "type": reply.get("type", "error"),
        "content": reply.get("message", "Unexpected response from the backend."),
        "result": reply.get("result"),
    }
    st.session_state.chat.append(assistant_entry)
    render_message(assistant_entry)


main()
