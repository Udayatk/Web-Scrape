import streamlit as st
import subprocess
import json
import sys
import os

# ── PAGE CONFIG ───────────────────────────────────────────────────────────────
st.set_page_config(page_title="Scraper", page_icon="🕵️", layout="wide")

# Path to the worker script (same directory as this file)
WORKER_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scraper_worker.py")


# ── SCRAPER LAUNCHER ──────────────────────────────────────────────────────────
def run_automation(zip_list, proxy_url, progress_ph, log_ph, status_ph):
    """
    Launches scraper_worker.py as a completely separate Python subprocess.
    Reads JSON-line messages from the worker and updates the Streamlit UI.
    """
    logs: list[str] = []

    def log(msg: str):
        logs.append(msg)
        log_ph.code("\n".join(logs[-20:]))

    payload = json.dumps({"zip_list": zip_list, "proxy_url": proxy_url or ""})

    try:
        proc = subprocess.Popen(
            [sys.executable, WORKER_SCRIPT],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        proc.stdin.write(payload)
        proc.stdin.close()

        for raw_line in proc.stdout:
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                msg = json.loads(raw_line)
            except json.JSONDecodeError:
                log(f"[worker] {raw_line}")
                continue

            kind = msg.get("type")
            if kind == "log":
                log(msg.get("msg", ""))
            elif kind == "progress":
                progress_ph.progress(float(msg.get("value", 0)))
            elif kind == "status":
                getattr(status_ph, msg.get("level", "info"))(msg.get("msg", ""))
            elif kind == "done":
                break

        proc.wait()
        stderr_out = proc.stderr.read().strip()
        if stderr_out:
            log(f"\n⚠️ Worker stderr:\n{stderr_out}")

    except Exception as e:
        status_ph.error(f"Failed to launch scraper: {e}")
        log(f"💥 Launch error: {e}")


# ── UI ────────────────────────────────────────────────────────────────────────
st.title("🕵️ Antigravity Data Scraper")
st.markdown("Scrape contractor data from **MA Contractor Hub**.")

with st.sidebar:
    st.header("⚙️ Settings")
    proxy_input = st.text_input("VPN/Proxy URL (Optional)", placeholder="http://proxy:port")
    st.info("MongoDB must be running at `localhost:27017`\nDatabase: **Data**")

col1, col2 = st.columns([1, 2])

with col1:
    st.subheader("1. ZIP Code Input")
    uploaded_file  = st.file_uploader("Upload a .txt file (one ZIP per line)", type="txt")
    zip_code_input = st.text_input("Or enter a ZIP code manually")

    zip_codes: list[str] = []
    if uploaded_file:
        zip_codes = [z.strip() for z in uploaded_file.read().decode().splitlines() if z.strip()]
        st.success(f"Loaded **{len(zip_codes)}** ZIP codes from file.")
    if zip_code_input.strip():
        zip_codes.append(zip_code_input.strip())
        st.info(f"Manual ZIP added: `{zip_code_input.strip()}`")

    start = st.button("▶️ Start Scraping", use_container_width=True,
                      disabled=not zip_codes, type="primary")

with col2:
    st.subheader("2. Live Progress & Logs")
    status_ph   = st.empty()
    progress_ph = st.progress(0)
    log_ph      = st.empty()

    if not zip_codes:
        status_ph.warning("Add at least one ZIP code to begin.")

if start and zip_codes:
    status_ph.info(f"🚀 Launching scraper for **{len(zip_codes)}** ZIP code(s)…")
    run_automation(zip_codes, proxy_input, progress_ph, log_ph, status_ph)