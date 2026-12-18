#!/usr/bin/env python3
"""
Playwright Apply Co-Pilot (Human-in-the-Loop)
=============================================
Launches a visible Chrome/Chromium session with persistent login state,
navigates to any company/ATS application URL (Workday, Greenhouse, Ashby,
Lever, or custom career portals), attaches your resume PDF, pre-fills your
profile & standard screening fields, and pauses for final review & Submit.
"""

import argparse
import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from playwright.sync_api import Frame, Page, sync_playwright

BASE_DIR = Path(__file__).resolve().parent
EXTENSION_DIR = BASE_DIR / "chrome-extension"
PROFILE_PATH = BASE_DIR / "candidate_profile.json"
APPLIED_PATH = BASE_DIR / "applied_jobs.json"
STATUS_PATH = BASE_DIR / "copilot_status.json"
BROWSER_PROFILE_DIR = Path.home() / ".apex_job_radar_browser"

DEFAULT_PROFILE = {
    "first_name": "",
    "last_name": "",
    "full_name": "",
    "email": "",
    "phone": "",
    "location": "Bengaluru, India",
    "city": "Bengaluru",
    "country": "India",
    "linkedin": "",
    "github": "",
    "portfolio": "",
    "current_company": "",
    "current_title": "Senior GenAI / Applied AI Engineer",
    "years_experience": "7",
    "current_ctc": "",
    "expected_ctc": "50 LPA+",
    "notice_period": "30 days",
    "work_authorized_india": "Yes",
    "require_sponsorship": "No",
    "pitch": (
        "7+ years of engineering experience building production GenAI systems, "
        "enterprise RAG architectures, multi-agent workflows, and scalable LLM inference pipelines."
    ),
    "resume_path": "",
}


def load_profile() -> dict:
    if PROFILE_PATH.exists():
        try:
            saved = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
            return {**DEFAULT_PROFILE, **saved}
        except Exception:
            pass
    return dict(DEFAULT_PROFILE)


def save_status(state: str, message: str, url: str = "", extra: Optional[dict] = None) -> None:
    payload = {
        "state": state,
        "message": message,
        "url": url,
        "updated_at": datetime.now().isoformat(),
    }
    if extra:
        payload.update(extra)
    try:
        STATUS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except Exception:
        pass


def record_applied(url: str, title: str = "", company: str = "", source: str = "ATS", status: str = "prefilled") -> None:
    try:
        records = json.loads(APPLIED_PATH.read_text(encoding="utf-8")) if APPLIED_PATH.exists() else {}
    except Exception:
        records = {}

    clean_url = url.split("#")[0].split("?")[0].rstrip("/")
    records[clean_url] = {
        "url": clean_url,
        "raw_url": url,
        "title": title,
        "company": company,
        "source": source,
        "status": status,
        "updated_at": datetime.now().isoformat(),
    }
    APPLIED_PATH.write_text(json.dumps(records, indent=2), encoding="utf-8")


# JS snippet executed inside each frame to detect labels and safely set React/HTML inputs
_FRAME_AUTOFILL_JS = r"""
(profile) => {
  const first = profile.first_name || (profile.full_name ? profile.full_name.trim().split(/\s+/)[0] : '');
  const last = profile.last_name || (profile.full_name && profile.full_name.includes(' ')
    ? profile.full_name.trim().split(/\s+/).slice(1).join(' ') : '');
  const full = profile.full_name || `${first} ${last}`.trim();

  function setNativeValue(el, val) {
    if (val === undefined || val === null || val === '') return false;
    const tag = el.tagName;
    const proto = tag === 'TEXTAREA'
      ? HTMLTextAreaElement.prototype
      : tag === 'SELECT'
        ? HTMLSelectElement.prototype
        : HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, 'value');
    if (desc && desc.set) desc.set.call(el, val);
    else el.value = val;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    el.dispatchEvent(new Event('blur', { bubbles: true }));
    return true;
  }

  function isVisible(el) {
    if (!el || el.disabled || el.type === 'hidden') return false;
    const s = window.getComputedStyle(el);
    return s.display !== 'none' && s.visibility !== 'hidden';
  }

  function getDescriptor(el) {
    const parts = [];
    if (el.id) {
      try {
        const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (l) parts.push(l.innerText);
      } catch {}
    }
    const parentLabel = el.closest('label');
    if (parentLabel) parts.push(parentLabel.innerText);
    const box = el.closest(
      '.field, .application-question, .ashby-application-form-field-entry, [data-automation-id*="formField"], [data-field], [class*="field"], [class*="Question"], .form-group'
    );
    if (box) {
      const l = box.querySelector('label, legend, [class*="label"]');
      if (l) parts.push(l.innerText);
    }
    parts.push(el.getAttribute('data-automation-id') || '');
    parts.push(el.getAttribute('aria-label') || '');
    parts.push(el.getAttribute('placeholder') || '');
    parts.push(el.getAttribute('name') || '');
    parts.push(el.id || '');
    return parts.join(' ').replace(/\s+/g, ' ').trim().toLowerCase();
  }

  function resolveValue(desc, el) {
    const t = (el.type || '').toLowerCase();
    if (['search', 'submit', 'button', 'hidden', 'file', 'password'].includes(t)) return null;

    if (/first[\s_-]*name|given[\s_-]*name|legalnamesection_firstname|fname/.test(desc)) return first;
    if (/last[\s_-]*name|family[\s_-]*name|legalnamesection_lastname|surname|lname/.test(desc)) return last;
    if (/full[\s_-]*name|^name$|your name|candidate name|applicant name/.test(desc)) return full;
    if (/e-?mail/.test(desc) || t === 'email') return profile.email;
    if (/phone|mobile|cell|telephone|phone-number/.test(desc) || t === 'tel') return profile.phone;
    if (/linkedin/.test(desc)) return profile.linkedin;
    if (/github|git hub/.test(desc)) return profile.github;
    if (/portfolio|personal website|website|urls?\[portfolio\]/.test(desc)) return profile.portfolio || profile.github || profile.linkedin;
    if (/current company|current employer|organization/.test(desc)) return profile.current_company;
    if (/current title|current role|job title/.test(desc)) return profile.current_title;
    if (/addresssection_city|\bcity\b|location|where are you based|reside/.test(desc) && !/relocate/.test(desc)) {
      return profile.location || profile.city;
    }
    if (/\bcountry\b/.test(desc)) return profile.country || 'India';
    if (/years? of.*experience|total experience|how many years|yoe/.test(desc)) return profile.years_experience || '7';
    if (/current.*(ctc|salary|compensation|pay)|present.*ctc/.test(desc)) return profile.current_ctc;
    if (/expected.*(ctc|salary|compensation|pay)|desired.*salary/.test(desc)) return profile.expected_ctc;
    if (/notice period|when can you start|availability/.test(desc)) return profile.notice_period;
    if (/sponsor|visa/.test(desc)) return profile.require_sponsorship;
    if (/authorized.*work|legally authorized|right to work/.test(desc)) return profile.work_authorized_india;
    if (el.tagName === 'TEXTAREA' && /cover letter|summary|tell us|why|additional information|about yourself/.test(desc)) {
      return profile.pitch;
    }
    return null;
  }

  let filled = 0;
  for (const el of document.querySelectorAll('input, textarea, select')) {
    if (!isVisible(el)) continue;
    if (el.tagName !== 'SELECT' && el.value && el.value.trim().length > 0) continue;
    const desc = getDescriptor(el);
    const val = resolveValue(desc, el);
    if (!val) continue;

    if (el.tagName === 'SELECT') {
      const needle = String(val).toLowerCase().trim();
      const opts = Array.from(el.options || []);
      const m = opts.find(o => o.text.trim().toLowerCase() === needle)
        || opts.find(o => o.text.trim().toLowerCase().includes(needle) || o.value.trim().toLowerCase() === needle);
      if (m && setNativeValue(el, m.value)) {
        el.style.outline = '2px solid #10b981';
        filled++;
      }
    } else if (el.type !== 'checkbox' && el.type !== 'radio') {
      if (setNativeValue(el, val)) {
        el.style.outline = '2px solid #10b981';
        filled++;
      }
    }
  }
  return filled;
}
"""


def _upload_resume_in_frame(frame: Frame, resume_path: Path) -> bool:
    if not resume_path.exists():
        return False
    try:
        file_inputs = frame.locator('input[type="file"]')
        count = file_inputs.count()
        for i in range(count):
            inp = file_inputs.nth(i)
            meta = " ".join(
                filter(
                    None,
                    [
                        inp.get_attribute("id"),
                        inp.get_attribute("name"),
                        inp.get_attribute("data-automation-id"),
                        inp.get_attribute("aria-label"),
                    ],
                )
            ).lower()
            if "cover" in meta and "resume" not in meta:
                continue
            inp.set_input_files(str(resume_path))
            return True
    except Exception:
        pass
    return False


def _fill_all_frames(page: Page, profile: dict) -> tuple[int, bool]:
    total_filled = 0
    resume_attached = False
    resume_str = (profile.get("resume_path") or "").strip()
    resume_path = Path(resume_str) if resume_str else None

    for frame in page.frames:
        try:
            count = frame.evaluate(_FRAME_AUTOFILL_JS, profile)
            total_filled += int(count or 0)
            if resume_path and not resume_attached:
                resume_attached = _upload_resume_in_frame(frame, resume_path)
        except Exception:
            continue
    return total_filled, resume_attached


def _handle_workday_entry(page: Page, profile: dict) -> None:
    """Click Apply and choose Use My Last Application / Autofill with Resume when present."""
    try:
        apply_btn = page.locator('[data-automation-id="adventureButton"], a:has-text("Apply")').first
        if apply_btn.is_visible(timeout=4000):
            apply_btn.click()
            page.wait_for_timeout(1200)
    except Exception:
        pass

    for selector in (
        '[data-automation-id="useMyLastApplication"]',
        '[data-automation-id="autofillWithResume"]',
        '[data-automation-id="applyManually"]',
    ):
        try:
            btn = page.locator(selector).first
            if btn.is_visible(timeout=2500):
                btn.click()
                page.wait_for_timeout(1500)
                break
        except Exception:
            continue

    # If Autofill with Resume modal opens, attach PDF immediately
    resume_str = (profile.get("resume_path") or "").strip()
    if resume_str and Path(resume_str).exists():
        _upload_resume_in_frame(page.main_frame, Path(resume_str))


def _cdp_is_available(port: int = 9222) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1.5) as r:
            return r.status == 200
    except Exception:
        return False


def _handle_ibm_entry(page: Page) -> None:
    """On an IBM JobDetail page, click Apply to reach the application form."""
    for selector in (
        'a[href*="ApplicationMethods"]',
        'a:has-text("Apply now")',
        'button:has-text("Apply now")',
        'a:has-text("Apply")',
        'button:has-text("Apply")',
    ):
        try:
            btn = page.locator(selector).first
            if btn.is_visible(timeout=2500):
                btn.click()
                page.wait_for_timeout(1500)
                return
        except Exception:
            continue


def _is_search_listing_url(url: str) -> bool:
    u = url.lower()
    return any(tok in u for tok in ("/careers/search", "/search-jobs"))


def _show_copilot_banner(page: Page, text: str) -> None:
    try:
        page.evaluate(
            """(msg) => {
              let el = document.getElementById('apex-copilot-banner');
              if (!el && document.body) {
                el = document.createElement('div');
                el.id = 'apex-copilot-banner';
                el.style.cssText = 'position:fixed;top:14px;right:14px;z-index:2147483647;background:rgba(15,23,42,0.95);color:#e2e8f0;border:1px solid #6366f1;border-radius:10px;padding:9px 14px;font:600 12px/1.35 system-ui,-apple-system,sans-serif;box-shadow:0 8px 24px rgba(0,0,0,0.35);max-width:360px;';
                document.body.appendChild(el);
              }
              if (el) el.textContent = '🤖 Apex Co-Pilot: ' + msg;
            }""",
            text,
        )
    except Exception:
        pass


def run_copilot(urls: list[str], title: str = "", company: str = "", source: str = "ATS") -> None:
    if not urls:
        save_status("error", "No job URLs provided.")
        return

    profile = load_profile()
    BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    save_status("starting", f"Launching browser Co-Pilot for {len(urls)} job(s)...", urls[0])

    with sync_playwright() as p:
        attached_cdp = False
        if _cdp_is_available(9222):
            try:
                browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
                context = browser.contexts[0] if browser.contexts else browser.new_context()
                page = context.new_page()
                attached_cdp = True
                save_status("starting", "Attached to your running Chrome session (extensions & logins active)...", urls[0])
            except Exception:
                attached_cdp = False

        if not attached_cdp:
            args = ["--start-maximized"]
            if EXTENSION_DIR.exists():
                ext_path = str(EXTENSION_DIR)
                args.extend([
                    f"--disable-extensions-except={ext_path}",
                    f"--load-extension={ext_path}",
                ])
            launch_kwargs = dict(
                user_data_dir=str(BROWSER_PROFILE_DIR),
                headless=False,
                args=args,
                no_viewport=True,
            )
            # Playwright Chromium supports --load-extension; fall back to channel="chrome" if Chromium isn't installed
            try:
                context = p.chromium.launch_persistent_context(**launch_kwargs)
            except Exception:
                context = p.chromium.launch_persistent_context(
                    user_data_dir=str(BROWSER_PROFILE_DIR),
                    headless=False,
                    channel="chrome",
                    args=["--start-maximized"],
                    no_viewport=True,
                )
            page = context.pages[0] if context.pages else context.new_page()

        for idx, url in enumerate(urls, 1):
            save_status("navigating", f"[{idx}/{len(urls)}] Opening {url}", url)
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
            except Exception as exc:
                save_status("error", f"Failed to load {url}: {exc}", url)
                continue

            page.wait_for_timeout(2000)

            if "myworkdayjobs.com" in url.lower():
                save_status("workday_entry", f"[{idx}/{len(urls)}] Preparing Workday application...", url)
                _handle_workday_entry(page, profile)
            elif "careers.ibm.com" in url.lower():
                save_status("ibm_entry", f"[{idx}/{len(urls)}] Opening IBM application form...", url)
                _handle_ibm_entry(page)

            if _is_search_listing_url(url):
                msg = "This is a careers search page — click into any job & press Apply. Co-Pilot is watching all tabs and will auto-fill the form!"
                save_status("waiting_for_job", msg, url)
                _show_copilot_banner(page, msg)
            else:
                save_status(
                    "prefilling",
                    f"[{idx}/{len(urls)}] Auto-filling fields. Review & click Submit (close window when done).",
                    url,
                )
            record_applied(url, title=title, company=company, source=source, status="opened_prefilled")

            seen_states: dict[int, tuple[str, str]] = {}
            while len(context.pages) > 0 and any(not pg.is_closed() for pg in context.pages):
                for pg in list(context.pages):
                    if pg.is_closed():
                        continue
                    try:
                        cur_url = pg.url
                        step_sig = pg.evaluate(
                            "() => (document.querySelector('[data-automation-id=\"pageHeaderTitle\"], h1, h2')?.innerText || '') + '|' + document.querySelectorAll('input,textarea,select').length"
                        )
                        pg_key = id(pg)
                        if seen_states.get(pg_key) != (cur_url, step_sig):
                            seen_states[pg_key] = (cur_url, step_sig)
                            if _is_search_listing_url(cur_url):
                                _show_copilot_banner(pg, "Search page opened — click a job & Apply; Co-Pilot will auto-fill the opened tab!")
                            else:
                                filled, resume_ok = _fill_all_frames(pg, profile)
                                if filled > 0 or resume_ok:
                                    msg = f"Pre-filled {filled} field(s){' + Resume PDF' if resume_ok else ''}. Review & click Submit!"
                                    save_status(
                                        "ready_for_review",
                                        msg,
                                        cur_url,
                                        {"filled": filled, "resume_attached": resume_ok},
                                    )
                                    _show_copilot_banner(pg, msg)
                                else:
                                    _show_copilot_banner(pg, "Watching form — click Apply on this role if form isn't open yet.")
                    except Exception:
                        continue
                time.sleep(1.5)

            # Open a fresh tab for the next URL if more remain in queue
            if idx < len(urls):
                try:
                    page = context.new_page()
                except Exception:
                    break

        if not attached_cdp:
            try:
                context.close()
            except Exception:
                pass

    save_status("idle", "Co-Pilot session completed.", urls[-1])


def main():
    parser = argparse.ArgumentParser(description="Playwright Apply Co-Pilot")
    parser.add_argument("--url", action="append", default=[], help="Job application URL (repeatable)")
    parser.add_argument("--title", default="", help="Job title")
    parser.add_argument("--company", default="", help="Company name")
    parser.add_argument("--source", default="ATS", help="ATS source")
    args = parser.parse_args()

    run_copilot(args.url, title=args.title, company=args.company, source=args.source)


if __name__ == "__main__":
    main()
