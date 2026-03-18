import streamlit as st
import subprocess
import threading
import json
import sys
import os

# ── PAGE CONFIG ───────────────────────────────────────────────────────────────
st.set_page_config(page_title="Scraper", page_icon="🚀", layout="wide")

# Path to the worker script (same directory as app.py)
WORKER_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scraper_worker.py")


# ── SCRAPER LAUNCHER ──────────────────────────────────────────────────────────
def run_automation(zip_list, proxy_url, progress_ph, log_ph, status_ph, results_ph):
    """
    Launches scraper_worker.py as a completely separate Python subprocess.

    WHY A SUBPROCESS?
    -----------------
    On Windows, Streamlit uses Tornado which sets WindowsSelectorEventLoopPolicy
    globally. Playwright internally calls asyncio.create_subprocess_exec(), which
    requires ProactorEventLoop. Threads inherit the broken SelectorEventLoop.
    A subprocess gets its own Python process and main thread — where
    WindowsProactorEventLoopPolicy (Python 3.8+ default) is fully intact.
    """
    logs: list[str] = []
    
    stats = {
        "success": [],
        "no_results": [],
        "errors": []
    }

    def render_stats():
        results_ph.empty()
        with results_ph.container():
            st.markdown("### 📊 Live Summary")
            c1, c2, c3 = st.columns(3)
            c1.metric("✅ Completed", len(stats["success"]))
            c2.metric("⚠️ No Results", len(stats["no_results"]))
            c3.metric("❌ Errors", len(stats["errors"]))
            
            if stats["no_results"]:
                with st.expander("Show ZIPs with No Results"):
                    st.write(", ".join(stats["no_results"]))
            if stats["errors"]:
                with st.expander("Show ZIPs with Errors"):
                    for err in stats["errors"]:
                        st.markdown(f"- **{err['zip']}**: {err['error']}")
            if stats["success"]:
                with st.expander("Show Successful ZIPs"):
                    for s in stats["success"]:
                        st.markdown(f"- **{s['zip']}** ({s['count']} records)")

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
        # Send config to worker via stdin
        proc.stdin.write(payload)
        proc.stdin.close()

        # Stream JSON-line messages from worker stdout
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
                level = msg.get("level", "info")
                getattr(status_ph, level)(msg.get("msg", ""))
            elif kind == "no_results":
                stats["no_results"].append(msg.get("zip"))
                render_stats()
            elif kind == "zip_error":
                stats["errors"].append({"zip": msg.get("zip"), "error": msg.get("error")})
                render_stats()
            elif kind == "zip_success":
                stats["success"].append({"zip": msg.get("zip"), "count": msg.get("count")})
                render_stats()
            elif kind == "done":
                break

        proc.wait()

        # Capture any stderr from the worker for debugging
        stderr_output = proc.stderr.read().strip()
        if stderr_output:
            log(f"\n⚠️ Worker stderr:\n{stderr_output}")

    except Exception as e:
        status_ph.error(f"Failed to launch scraper: {e}")
        log(f"💥 Launch error: {e}")


# ── UI ────────────────────────────────────────────────────────────────────────
st.title("🚀 Antigravity: Enterprise Scraper")
st.markdown("Automated data extraction for **MA Contractor Hub**.")

with st.sidebar:
    st.header("⚙️ Settings")
    proxy_input = st.text_input("VPN/Proxy URL (Optional)", placeholder="http://proxy:port")
    st.info("MongoDB must be running at `localhost:27017`")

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

    start = st.button("▶️ Start Scraping", use_container_width=True, disabled=not zip_codes)

with col2:
    st.subheader("2. Live Progress & Logs")
    status_ph   = st.empty()
    progress_ph = st.progress(0)
    log_ph      = st.empty()
    
    st.divider()
    results_ph  = st.empty()

    if not zip_codes:
        status_ph.warning("Add at least one ZIP code to begin.")

if start and zip_codes:
    status_ph.info(f"🚀 Launching scraper for **{len(zip_codes)}** ZIP code(s)…")
    run_automation(zip_codes, proxy_input, progress_ph, log_ph, status_ph, results_ph)
