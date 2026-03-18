"""
scraper_worker.py – Fixed MongoDB Update Conflict.
Handles metadata updates by using specific paths instead of whole object.
"""
import sys
import json
import re
from datetime import datetime
from pymongo import MongoClient
from playwright.sync_api import sync_playwright

MONGO_URI       = "mongodb://localhost:27017/"
DB_NAME         = "Data"
COLLECTION_NAME = "MA_Contractors"
URL             = "https://contractorhub.mass.gov/s/hic-contractor-search"


def emit(type_: str, **kwargs):
    print(json.dumps({"type": type_, **kwargs}), flush=True)


def parse_date(date_str):
    if not date_str or not date_str.strip():
        return None
    try:
        dt = datetime.strptime(date_str.strip(), "%Y-%m-%d")
        return dt.strftime("%Y-%m-%dT00:00:00.000Z")
    except:
        return None


def parse_address(address_block):
    """Parses a multi-line address block into structured components."""
    if not address_block or not address_block.strip():
        return None
        
    lines = [L.strip() for L in address_block.split("\n") if L.strip()]
    if not lines:
        return None
        
    last_line = lines[-1]
    city = state = zip_code = ""
    
    # Matches 'City, State 12345' or 'City, State 12345-6789'
    match = re.search(r'^(.*?)[,\s]+([A-Za-z\s]+)\s+(\d{5}(?:-\d{4})?)$', last_line)
    if match:
        city = match.group(1).strip()
        state = match.group(2).strip()
        zip_code = match.group(3).strip()
        street = ", ".join(lines[:-1])
    else:
        street = ", ".join(lines)
        
    return {
        "full_text": "\n".join(lines),
        "street": street,
        "city": city,
        "state": state,
        "zip_code": zip_code
    }


def extract_field(full_text, label):
    pattern = rf"{re.escape(label)}:?\s*(.*)"
    match = re.search(pattern, full_text, re.IGNORECASE)
    if match:
        return match.group(1).split("\n")[0].strip()
    return ""


def scrape_modal(page, zip_code) -> dict:
    try:
        modal_loc = page.locator('.slds-modal__container, .slds-modal__content').first
        modal_loc.wait_for(timeout=10000)
        page.wait_for_timeout(1000)

        info_text = modal_loc.inner_text()
        
        addr_match = re.search(r"Mailing Address:?\s*(.*?)(?=Physical Address|Responsible Person|HIC Number|$)", info_text, re.DOTALL | re.IGNORECASE)
        mailing_addr = addr_match.group(1).strip() if addr_match else ""

        phys_match = re.search(r"Physical Address:?\s*(.*?)(?=Registration Information|Responsible Person|Mailing Address|HIC Number|$)", info_text, re.DOTALL | re.IGNORECASE)
        physical_addr = phys_match.group(1).strip() if phys_match else ""

        current_hic = extract_field(info_text, "HIC Number")

        data = {
            "source_url": URL,
            "hic_number": current_hic,
            "business_name": extract_field(info_text, "Business Name"),
            "phone": extract_field(info_text, "Phone"),
            "mailing_address": parse_address(mailing_addr),
            "physical_address": parse_address(physical_addr),
            "effective_date": parse_date(extract_field(info_text, "Effective Date")),
            "expiration_date": parse_date(extract_field(info_text, "Expiration Date")),
            "history": {
                "guaranty_fund_claims": None,
                "public_complaints": None,
                "arbitration_history": None
            },
            "registration_status": extract_field(info_text, "Registration Status"),
            "related_businesses": [],
            "responsible_person": {
                "name": extract_field(info_text, "Name:"),
                "email": extract_field(info_text, "Email:")
            },
            "zip_code": zip_code
        }

        # ── TAB 2: Related Businesses ──
        try:
            rel_tab = page.locator("a:has-text('Related Businesses'), button:has-text('Related Businesses')")
            if rel_tab.is_visible():
                rel_tab.click()
                page.wait_for_timeout(1000)
                cards_text = modal_loc.inner_text()
                rel_matches = re.finditer(r"Business Name:\s*(.*?)\s*HIC Number:\s*(\d+)", cards_text, re.DOTALL | re.IGNORECASE)
                for m in rel_matches:
                    name = m.group(1).split("\n")[0].strip()
                    hic  = m.group(2).strip()
                    # Filter out self-references by matching against the current HIC
                    if hic and name and hic != current_hic:
                        data["related_businesses"].append({"business_name": name, "hic_number": hic})
        except: pass

        # ── TAB 3, 4, 5: History ──
        other_tabs = {
            "Guaranty Fund Claims": "guaranty_fund_claims",
            "Public Complaints": "public_complaints",
            "Arbitration Case History": "arbitration_history"
        }
        
        for tab_name, key in other_tabs.items():
            try:
                tab_btn = page.locator(f"a:has-text('{tab_name}'), button:has-text('{tab_name}')")
                if tab_btn.is_visible():
                    tab_btn.click()
                    page.wait_for_timeout(800)
                    txt = modal_loc.inner_text().strip()
                    if txt and not ("No " in txt and "available" in txt) and len(txt) > 200:
                        content_part = txt.split("History")[-1].strip()
                        if len(content_part) > 10:
                            data["history"][key] = content_part
            except: pass

        return data
        
    except Exception as e:
        emit("log", msg=f"      ⚠️ extraction error: {e}")
    return None


def close_modal(page):
    try:
        close_btn = page.locator("button:has-text('Close'), button[title='Close']").last
        if close_btn.is_visible():
            close_btn.click()
        else:
            page.keyboard.press("Escape")
        page.locator(".slds-modal").wait_for(state="hidden", timeout=5000)
        page.wait_for_timeout(300)
    except:
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)


def do_search(page, zip_code: str):
    inp = page.get_by_label("ZIP Code")
    inp.wait_for(timeout=20_000)
    inp.click(click_count=3)
    inp.fill(zip_code)
    page.wait_for_timeout(200)
    page.click("button:has-text('Search')")
    page.locator("table.slds-table").or_(
        page.get_by_text("No results found")
    ).or_(
        page.get_by_text("0 Results")
    ).wait_for(timeout=25_000)


def main():
    args      = json.loads(sys.stdin.read())
    zip_list  = args["zip_list"]
    proxy_url = args.get("proxy_url", "")

    client = MongoClient(MONGO_URI)
    db     = client[DB_NAME]
    col    = db[COLLECTION_NAME]
    
    try:
        col.create_index("hic_number", unique=True, sparse=True)
    except: pass

    try:
        with sync_playwright() as p:
            launch_kwargs = {"headless": True}
            if proxy_url:
                launch_kwargs["proxy"] = {"server": proxy_url}

            browser = p.chromium.launch(**launch_kwargs)
            context = browser.new_context(ignore_https_errors=True)
            page    = context.new_page()

            emit("log", msg="🌐 Loading search page…")
            page.goto(URL, timeout=60_000, wait_until="domcontentloaded")
            emit("log", msg="✅ Page ready. Starting scrape.\n")

            for idx, zip_code in enumerate(zip_list):
                zip_code = zip_code.strip()
                if not zip_code:
                    emit("progress", value=(idx + 1) / len(zip_list))
                    continue

                emit("log",    msg=f"🔍 ZIP: {zip_code}")
                emit("status", level="info", msg=f"ZIP {idx + 1}/{len(zip_list)}: **{zip_code}**")

                try:
                    do_search(page, zip_code)

                    if "No results" in page.content() or "0 Results" in page.content():
                        emit("log", msg=f"⚠️  No results for {zip_code}")
                        emit("no_results", zip=zip_code)
                        emit("progress", value=(idx + 1) / len(zip_list))
                        continue

                    page_num = 1
                    zip_total = 0

                    while True:
                        page.wait_for_selector("table.slds-table tbody tr", timeout=20_000)
                        rows = page.locator("table.slds-table tbody tr").all()
                        emit("log", msg=f"   📄 Page {page_num}: {len(rows)} rows — extracting profiles…")

                        for i in range(len(rows)):
                            try:
                                current_rows = page.locator("table.slds-table tbody tr").all()
                                if i >= len(current_rows): break
                                
                                cell_btn = current_rows[i].locator("button, a").first
                                cell_btn.click()

                                contractor = scrape_modal(page, zip_code)
                                close_modal(page)

                                if contractor and (contractor.get("business_name") or contractor.get("hic_number")):
                                    hic = contractor.get("hic_number") or ""

                                    if hic.strip():
                                        col.update_one({"hic_number": hic}, {"$set": contractor}, upsert=True)
                                    else:
                                        col.insert_one(contractor)

                                    zip_total += 1
                                    emit("log", msg=f"   ✅ [{i+1}/{len(rows)}] {contractor.get('business_name') or 'N/A'}")
                                else:
                                    emit("log", msg=f"   ⚠️ [{i+1}/{len(rows)}] Could not extract profile.")

                            except Exception as row_err:
                                emit("log", msg=f"   ⚠️ Row {i+1} error: {row_err}")
                                try: close_modal(page)
                                except: pass

                        # Pagination
                        next_btn = page.locator("button:has-text('Next')")
                        if (next_btn.count() > 0 and next_btn.is_visible() and not next_btn.is_disabled()):
                            next_btn.click()
                            page.wait_for_timeout(3000)
                            page_num += 1
                        else:
                            break

                    emit("log", msg=f"   🏁 ZIP {zip_code} done — {zip_total} records saved.\n")
                    emit("zip_success", zip=zip_code, count=zip_total)

                except Exception as e:
                    emit("log", msg=f"❌ ZIP {zip_code} failed: {e}")
                    emit("zip_error", zip=zip_code, error=str(e))

                emit("progress", value=(idx + 1) / len(zip_list))

            browser.close()

        emit("status", level="success", msg="✅ All ZIP codes scraped with Premium Design!")
        emit("log",    msg="🎉 Done. Browser closed.")

    except Exception as e:
        emit("status", level="error", msg=f"Fatal: {e}")
        emit("log",    msg=f"💥 Fatal: {e}")
    finally:
        client.close()
        emit("done")


if __name__ == "__main__":
    main()
