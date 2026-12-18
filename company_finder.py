#!/usr/bin/env python3
"""
Company Career Page Finder & Custom Role Filter
================================================
Resolves any company name OR direct ATS URL (Workday, Greenhouse, Ashby, Lever,
SmartRecruiters, or corporate careers portal), finds the live careers page,
and filters roles according to the candidate's custom criteria.
"""

import argparse
import json
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

from premium_ai_job_scanner import (
    ASHBY_COMPANIES,
    GREENHOUSE_COMPANIES,
    LEVER_COMPANIES,
    WORKDAY_COMPANIES,
    JobListing,
    _html_to_text,
    extract_compensation,
    http_get,
    http_post,
    is_experience_aligned,
    search_kaiser_permanente,
)


def _match_filters(
    job: JobListing,
    keywords: str = "",
    location: str = "",
    respect_yoe: bool = True,
    extra_text: str = "",
) -> bool:
    if respect_yoe and not is_experience_aligned(job.title, extra_text or job.description_snippet):
        return False

    if location:
        loc_terms = [t.strip().lower() for t in re.split(r"[,|;]+", location) if t.strip()]
        job_loc = (job.location or "").lower()
        if loc_terms and not any(term in job_loc for term in loc_terms):
            return False

    if keywords:
        kw_terms = [t.strip().lower() for t in re.split(r"[,|;]+", keywords) if t.strip()]
        haystack = f"{job.title} {extra_text or job.description_snippet}".lower()
        if kw_terms and not any(term in haystack for term in kw_terms):
            return False

    return True


def _serialize_job(job: JobListing, idx: int) -> dict:
    return {
        "id": idx + 1,
        "title": job.title,
        "company": job.company,
        "location": job.location,
        "compensation": job.compensation,
        "source": job.source,
        "apply_link": job.apply_link,
        "posted_date": job.posted_date,
        "quality_score": job.quality_score(),
        "description_snippet": job.description_snippet,
    }


# ---------------------------------------------------------------------------
# Direct board fetchers (skipping hardcoded AI title/India filters so the user's
# custom keywords/location filters take precedence)
# ---------------------------------------------------------------------------

def _fetch_workday_board(
    company_name: str,
    tenant: str,
    wd_cluster: str,
    site: str,
    applied_facets: Optional[dict] = None,
    keywords: str = "",
    location: str = "",
    respect_yoe: bool = True,
    max_jobs: int = 80,
) -> tuple[str, int, list[dict]]:
    base = f"https://{tenant}.{wd_cluster}.myworkdayjobs.com"
    careers_url = f"{base}/{site}"
    api_url = f"{base}/wday/cxs/{tenant}/{site}/jobs"

    postings: list[dict] = []
    total = 0
    offset = 0
    limit = 20

    kw_terms = [t.strip().lower() for t in re.split(r"[,|;]+", keywords) if t.strip()]
    loc_terms = [t.strip().lower() for t in re.split(r"[,|;]+", location) if t.strip()]
    # Use Workday's server-side searchText when browsing unfiltered boards (e.g. NVIDIA's 2000 jobs)
    server_search = ""
    if not applied_facets:
        parts = []
        if kw_terms:
            parts.append(kw_terms[0])
        if loc_terms:
            parts.append(loc_terms[0])
        server_search = " ".join(parts).strip()

    while offset < max_jobs:
        payload = {
            "appliedFacets": applied_facets or {},
            "limit": limit,
            "offset": offset,
            "searchText": server_search,
        }
        data = http_post(api_url, payload, timeout=10)
        if not data or not isinstance(data, dict):
            break
        if offset == 0:
            total = int(data.get("total") or 0)
        batch = data.get("jobPostings", [])
        if not batch:
            break
        postings.extend(batch)
        offset += limit
        if len(postings) >= total:
            break
        time.sleep(0.35)

    matched: list[dict] = []

    for p in postings:
        title = p.get("title", "")
        loc_text = p.get("locationsText", "")
        ext_path = p.get("externalPath", "")
        if not ext_path:
            continue

        # Pre-filter YOE from title before fetching details
        if respect_yoe and not is_experience_aligned(title, ""):
            continue

        # Pre-filter keywords from title when keywords provided
        if kw_terms and not any(t in title.lower() for t in kw_terms):
            continue

        # Pre-filter location from locationsText / externalPath
        if loc_terms and loc_text and not re.search(r"\d+\s+locations?", loc_text, re.I):
            if not any(t in loc_text.lower() for t in loc_terms):
                continue

        # Fetch full details ONLY when location is ambiguous ("N Locations") to avoid Workday 429 limits
        desc = ""
        full_loc = loc_text
        apply_url = f"{base}/{site}{ext_path}"
        posted = p.get("postedOn", "")
        needs_detail = bool(loc_text and re.search(r"\d+\s+locations?", loc_text, re.I))
        if needs_detail and len(matched) < 10:
            time.sleep(0.6)
            detail = http_get(f"{base}/wday/cxs/{tenant}/{site}{ext_path}", timeout=6)
            info = detail.get("jobPostingInfo", {}) if isinstance(detail, dict) else {}
            if info:
                loc_parts = [info.get("location") or loc_text]
                loc_parts.extend(info.get("additionalLocations") or [])
                full_loc = ", ".join(dict.fromkeys(x for x in loc_parts if x))
                desc = _html_to_text(info.get("jobDescription") or "")
                apply_url = info.get("externalUrl") or apply_url
                posted = (info.get("startDate") or "")[:10]

        listing = JobListing(
            title=title,
            company=company_name,
            location=full_loc or "Unspecified",
            apply_link=apply_url,
            compensation=extract_compensation(desc),
            source="Workday",
            posted_date=posted,
            description_snippet=desc[:220],
        )
        if _match_filters(listing, keywords, location, respect_yoe, desc):
            matched.append(_serialize_job(listing, len(matched)))

    return careers_url, total, matched


def _fetch_greenhouse_board(
    company_name: str,
    slug: str,
    keywords: str = "",
    location: str = "",
    respect_yoe: bool = True,
) -> tuple[str, int, list[dict]]:
    careers_url = f"https://boards.greenhouse.io/{slug}"
    data = http_get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", timeout=10)
    if not data or not isinstance(data, dict):
        return careers_url, 0, []

    jobs = data.get("jobs", [])
    matched: list[dict] = []
    for j in jobs:
        title = j.get("title", "")
        loc = j.get("location", {}).get("name", "")
        desc = _html_to_text(j.get("content", ""))
        apply_url = j.get("absolute_url") or f"{careers_url}/jobs/{j.get('id', '')}"
        listing = JobListing(
            title=title,
            company=company_name,
            location=loc,
            apply_link=apply_url,
            compensation=extract_compensation(desc),
            source="Greenhouse",
            posted_date=(j.get("updated_at") or "")[:10],
            description_snippet=desc[:220],
        )
        if _match_filters(listing, keywords, location, respect_yoe, desc):
            matched.append(_serialize_job(listing, len(matched)))
    return careers_url, len(jobs), matched


def _fetch_ashby_board(
    company_name: str,
    slug: str,
    keywords: str = "",
    location: str = "",
    respect_yoe: bool = True,
) -> tuple[str, int, list[dict]]:
    careers_url = f"https://jobs.ashbyhq.com/{slug}"
    data = http_get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true", timeout=10)
    if not data or not isinstance(data, dict):
        return careers_url, 0, []

    jobs = data.get("jobs", [])
    matched: list[dict] = []
    for j in jobs:
        if j.get("isListed") is False:
            continue
        primary_loc = j.get("location") or ""
        secondary = [s.get("location", "") for s in (j.get("secondaryLocations") or []) if isinstance(s, dict)]
        loc_parts = [p for p in [primary_loc, *secondary] if p]
        if j.get("isRemote") and "remote" not in " ".join(loc_parts).lower():
            loc_parts.append("Remote")
        loc_str = ", ".join(dict.fromkeys(loc_parts)) or "Remote"

        desc = j.get("descriptionPlain") or _html_to_text(j.get("descriptionHtml") or "")
        comp_obj = j.get("compensation") or {}
        comp = (
            comp_obj.get("compensationTierSummary")
            or comp_obj.get("scrapeableCompensationSalarySummary")
            or extract_compensation(desc)
        )
        listing = JobListing(
            title=j.get("title", ""),
            company=company_name,
            location=loc_str,
            apply_link=j.get("applyUrl") or j.get("jobUrl") or "",
            compensation=comp,
            source="Ashby",
            posted_date=(j.get("publishedAt") or "")[:10],
            description_snippet=desc[:220],
        )
        if _match_filters(listing, keywords, location, respect_yoe, desc):
            matched.append(_serialize_job(listing, len(matched)))
    return careers_url, len(jobs), matched


def _fetch_lever_board(
    company_name: str,
    slug: str,
    keywords: str = "",
    location: str = "",
    respect_yoe: bool = True,
) -> tuple[str, int, list[dict]]:
    careers_url = f"https://jobs.lever.co/{slug}"
    data = http_get(f"https://api.lever.co/v0/postings/{slug}?mode=json", timeout=10)
    if not data or not isinstance(data, list):
        return careers_url, 0, []

    matched: list[dict] = []
    for p in data:
        title = p.get("text", "")
        loc = p.get("categories", {}).get("location", "")
        desc = f"{p.get('descriptionPlain', '')} {p.get('additionalPlain', '')}"
        listing = JobListing(
            title=title,
            company=company_name,
            location=loc,
            apply_link=p.get("applyUrl") or p.get("hostedUrl") or "",
            compensation=extract_compensation(desc),
            source="Lever",
            posted_date="",
            description_snippet=desc[:220],
        )
        if _match_filters(listing, keywords, location, respect_yoe, desc):
            matched.append(_serialize_job(listing, len(matched)))
    return careers_url, len(data), matched


def _fetch_ibm_careers(
    raw_url: Optional[str] = None,
    keywords: str = "",
    location: str = "",
    respect_yoe: bool = True,
) -> tuple[str, int, list[dict]]:
    careers_url = raw_url or "https://www.ibm.com/in-en/careers/search"
    must_filters: list[dict] = []
    search_q = ""

    if raw_url:
        parsed = urllib.parse.urlparse(raw_url)
        qs = urllib.parse.parse_qs(parsed.query)
        if qs.get("q"):
            search_q = qs["q"][0]
        for k, vals in qs.items():
            m = re.match(r"^(field_keyword_\d+)", k)
            if m and vals:
                field_name = m.group(1)
                if len(vals) == 1:
                    must_filters.append({"term": {field_name: vals[0]}})
                else:
                    must_filters.append({"terms": {field_name: vals}})

    if not search_q and keywords:
        search_q = keywords.split(",")[0].strip()
    if location and not any("field_keyword_05" in str(f) for f in must_filters):
        if "india" in location.lower():
            must_filters.append({"term": {"field_keyword_05": "India"}})

    payload: dict = {
        "appId": "careers",
        "scopes": ["careers2"],
        "_source": [
            "title", "url", "description",
            "field_keyword_05", "field_keyword_08", "field_keyword_18", "field_keyword_19",
        ],
        "size": 40,
        "from": 0,
    }
    if search_q:
        payload["query"] = {
            "bool": {
                "must": [{
                    "simple_query_string": {
                        "query": search_q,
                        "fields": [
                            "keywords^1", "body^1", "url^2", "description^2",
                            "h1s_content^2", "title^3", "field_text_01",
                        ],
                    }
                }]
            }
        }
    if must_filters:
        payload["post_filter"] = {"bool": {"must": must_filters}}

    data = http_post("https://www-api.ibm.com/search/api/v2", payload, timeout=12)
    if not data or not isinstance(data, dict):
        return careers_url, 0, []

    hits_obj = data.get("hits") or {}
    total = int((hits_obj.get("total") or {}).get("value") or 0)
    matched: list[dict] = []

    for h in hits_obj.get("hits", []):
        src = h.get("_source") or {}
        title = src.get("title") or ""
        desc = src.get("description") or ""
        loc = src.get("field_keyword_19") or src.get("field_keyword_05") or "Unspecified"
        job_url = src.get("url") or careers_url
        listing = JobListing(
            title=title,
            company="IBM",
            location=loc,
            apply_link=job_url,
            compensation=extract_compensation(desc),
            source="IBM Careers",
            posted_date="",
            description_snippet=desc[:220],
        )
        if _match_filters(listing, keywords, location, respect_yoe, desc):
            matched.append(_serialize_job(listing, len(matched)))

    return careers_url, total, matched


def _fetch_smartrecruiters_board(
    company_name: str,
    slug: str,
    keywords: str = "",
    location: str = "",
    respect_yoe: bool = True,
) -> tuple[str, int, list[dict]]:
    careers_url = f"https://careers.smartrecruiters.com/{slug}"
    data = http_get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100", timeout=10)
    if not data or not isinstance(data, dict):
        return careers_url, 0, []

    content = data.get("content", [])
    total = int(data.get("totalFound") or len(content))
    matched: list[dict] = []
    for p in content:
        title = p.get("name", "")
        loc_obj = p.get("location") or {}
        loc = ", ".join(x for x in [loc_obj.get("city"), loc_obj.get("country")] if x)
        if loc_obj.get("remote"):
            loc = f"{loc}, Remote" if loc else "Remote"
        jid = p.get("id", "")
        listing = JobListing(
            title=title,
            company=company_name,
            location=loc,
            apply_link=f"https://jobs.smartrecruiters.com/{slug}/{jid}" if jid else careers_url,
            compensation="Not disclosed",
            source="SmartRecruiters",
            posted_date=(p.get("releasedDate") or "")[:10],
            description_snippet="",
        )
        if _match_filters(listing, keywords, location, respect_yoe, ""):
            matched.append(_serialize_job(listing, len(matched)))
    return careers_url, total, matched


# ---------------------------------------------------------------------------
# URL & Company Resolver
# ---------------------------------------------------------------------------

def _parse_direct_ats_url(raw_url: str) -> Optional[dict]:
    parsed = urllib.parse.urlparse(raw_url.strip())
    host = parsed.netloc.lower()
    path_parts = [p for p in parsed.path.split("/") if p]
    qs = urllib.parse.parse_qs(parsed.query)

    # Workday URL e.g. https://visa.wd5.myworkdayjobs.com/Visa?locations=...&jobFamily=...
    wd_m = re.match(r"^([^.]+)\.(wd\d+)\.myworkdayjobs\.com$", host)
    if wd_m:
        tenant, wd_cluster = wd_m.group(1), wd_m.group(2)
        site = path_parts[0] if path_parts and not re.match(r"^[a-z]{2}-[A-Z]{2}$", path_parts[0]) else (
            path_parts[1] if len(path_parts) > 1 else tenant
        )
        applied_facets = {}
        for k, vals in qs.items():
            if vals:
                applied_facets[k] = vals
        return {
            "ats": "Workday",
            "company": tenant.capitalize(),
            "tenant": tenant,
            "wd_cluster": wd_cluster,
            "site": site,
            "applied_facets": applied_facets,
        }

    # Greenhouse URL
    if "greenhouse.io" in host and path_parts:
        slug = path_parts[0]
        return {"ats": "Greenhouse", "company": slug.capitalize(), "slug": slug}

    # Ashby URL
    if "ashbyhq.com" in host and path_parts:
        slug = path_parts[0]
        return {"ats": "Ashby", "company": slug.capitalize(), "slug": slug}

    # Lever URL
    if "lever.co" in host and path_parts:
        slug = path_parts[0]
        return {"ats": "Lever", "company": slug.capitalize(), "slug": slug}

    # SmartRecruiters URL
    if "smartrecruiters.com" in host and path_parts:
        slug = path_parts[0]
        return {"ats": "SmartRecruiters", "company": slug, "slug": slug}

    return None


def _discover_career_url_fallback(company: str) -> str:
    """Find the company's public careers URL via DuckDuckGo HTML or domain check."""
    clean = re.sub(r"[^a-z0-9]", "", company.lower())
    ddg_q = urllib.parse.quote_plus(f"{company} careers jobs")
    html = http_get(f"https://html.duckduckgo.com/html/?q={ddg_q}", timeout=8)
    if isinstance(html, str):
        urls = re.findall(r'uddg=([^"&]+)', html)
        for u in urls[:8]:
            decoded = urllib.parse.unquote(u)
            if any(tok in decoded.lower() for tok in ("career", "jobs", "workday", "greenhouse", "lever", "ashby")):
                return decoded
    return f"https://www.google.com/search?q={urllib.parse.quote_plus(company + ' careers official')}" if not clean else f"https://careers.{clean}.com"


def _probe_ats_for_company(company_name: str) -> Optional[dict]:
    clean = re.sub(r"[^a-z0-9]", "", company_name.lower())
    dashed = re.sub(r"[^a-z0-9]+", "-", company_name.lower()).strip("-")
    slugs = list(dict.fromkeys([clean, dashed, f"{clean}-ai", f"{clean}ai", f"{clean}work", f"{clean}hq"]))

    # Probe Ashby / Greenhouse / Lever / SmartRecruiters quickly in parallel
    checks = []
    with ThreadPoolExecutor(max_workers=10) as pool:
        for s in slugs:
            checks.append(("Ashby", s, pool.submit(http_get, f"https://api.ashbyhq.com/posting-api/job-board/{s}", 4)))
            checks.append(("Greenhouse", s, pool.submit(http_get, f"https://boards-api.greenhouse.io/v1/boards/{s}/jobs", 4)))
            checks.append(("Lever", s, pool.submit(http_get, f"https://api.lever.co/v0/postings/{s}?mode=json", 4)))
        sr_slug = re.sub(r"\s+", "", company_name.title())
        checks.append(("SmartRecruiters", sr_slug, pool.submit(http_get, f"https://api.smartrecruiters.com/v1/companies/{sr_slug}/postings?limit=5", 4)))

        for ats, slug, fut in checks:
            try:
                res = fut.result()
                if ats in ("Ashby", "Greenhouse") and isinstance(res, dict) and len(res.get("jobs", [])) > 0:
                    return {"ats": ats, "slug": slug}
                if ats == "Lever" and isinstance(res, list) and len(res) > 0:
                    return {"ats": ats, "slug": slug}
                if ats == "SmartRecruiters" and isinstance(res, dict) and int(res.get("totalFound") or 0) > 0:
                    return {"ats": ats, "slug": slug}
            except Exception:
                pass

    # Probe common Workday clusters
    for wd in ("wd5", "wd1", "wd12"):
        for site in (company_name.title().replace(" ", ""), clean, "External", "External_Career_Site", "jobs"):
            res = http_post(
                f"https://{clean}.{wd}.myworkdayjobs.com/wday/cxs/{clean}/{site}/jobs",
                {"limit": 1, "offset": 0, "searchText": ""},
                timeout=4,
            )
            if isinstance(res, dict) and "jobPostings" in res:
                return {"ats": "Workday", "tenant": clean, "wd_cluster": wd, "site": site}

    return None


def find_company_careers(
    query: str,
    keywords: str = "",
    location: str = "",
    respect_yoe: bool = True,
) -> dict:
    """
    Resolve a company name or ATS URL, locate its careers page, and filter postings.
    """
    q = (query or "").strip()
    if not q:
        return {"ok": False, "error": "Please enter a company name or careers URL."}

    # 1. Direct URL input
    if q.startswith("http://") or q.startswith("https://"):
        if "ibm.com" in q.lower() and "career" in q.lower():
            c_url, total, jobs = _fetch_ibm_careers(q, keywords, location, respect_yoe)
            return {
                "ok": True,
                "company": "IBM",
                "careers_url": c_url,
                "ats_type": "IBM Careers API",
                "total_on_board": total,
                "filtered_count": len(jobs),
                "jobs": jobs,
            }

        parsed = _parse_direct_ats_url(q)
        if not parsed:
            return {
                "ok": True,
                "company": urllib.parse.urlparse(q).netloc,
                "careers_url": q,
                "ats_type": "Custom Portal",
                "total_on_board": 0,
                "filtered_count": 0,
                "jobs": [],
                "note": "Custom career portal URL detected. Paste any direct job application link below to pre-fill with Playwright Co-Pilot.",
            }
        ats = parsed["ats"]
        if ats == "Workday":
            careers_url, total, jobs = _fetch_workday_board(
                parsed["company"], parsed["tenant"], parsed["wd_cluster"], parsed["site"],
                parsed.get("applied_facets"), keywords, location, respect_yoe,
            )
            return {
                "ok": True, "company": parsed["company"], "careers_url": q, "ats_type": "Workday",
                "total_on_board": total, "filtered_count": len(jobs), "jobs": jobs,
            }
        if ats == "Greenhouse":
            c_url, total, jobs = _fetch_greenhouse_board(parsed["company"], parsed["slug"], keywords, location, respect_yoe)
            return {"ok": True, "company": parsed["company"], "careers_url": c_url, "ats_type": "Greenhouse", "total_on_board": total, "filtered_count": len(jobs), "jobs": jobs}
        if ats == "Ashby":
            c_url, total, jobs = _fetch_ashby_board(parsed["company"], parsed["slug"], keywords, location, respect_yoe)
            return {"ok": True, "company": parsed["company"], "careers_url": c_url, "ats_type": "Ashby", "total_on_board": total, "filtered_count": len(jobs), "jobs": jobs}
        if ats == "Lever":
            c_url, total, jobs = _fetch_lever_board(parsed["company"], parsed["slug"], keywords, location, respect_yoe)
            return {"ok": True, "company": parsed["company"], "careers_url": c_url, "ats_type": "Lever", "total_on_board": total, "filtered_count": len(jobs), "jobs": jobs}
        if ats == "SmartRecruiters":
            c_url, total, jobs = _fetch_smartrecruiters_board(parsed["company"], parsed["slug"], keywords, location, respect_yoe)
            return {"ok": True, "company": parsed["company"], "careers_url": c_url, "ats_type": "SmartRecruiters", "total_on_board": total, "filtered_count": len(jobs), "jobs": jobs}

    # 2. Known company lookup (case-insensitive)
    ql = q.lower()
    if ql == "ibm" or "ibm " in ql:
        c_url, total, jobs = _fetch_ibm_careers(None, keywords, location, respect_yoe)
        return {
            "ok": True,
            "company": "IBM",
            "careers_url": c_url,
            "ats_type": "IBM Careers API",
            "total_on_board": total,
            "filtered_count": len(jobs),
            "jobs": jobs,
        }

    if "kaiser" in ql:
        kw_query = (keywords.split(",")[0].strip() if keywords else "") or "AI"
        raw_kp = search_kaiser_permanente(kw_query, respect_location=False, apply_quality_gate=False)
        matched_kp = []
        for job in raw_kp:
            if _match_filters(job, keywords, location, respect_yoe):
                matched_kp.append(_serialize_job(job, len(matched_kp)))
        return {
            "ok": True,
            "company": "Kaiser Permanente",
            "careers_url": "https://www.kaiserpermanentejobs.org/search-jobs",
            "ats_type": "Kaiser Career Portal",
            "total_on_board": len(raw_kp),
            "filtered_count": len(matched_kp),
            "jobs": matched_kp,
        }

    for name, (tenant, wd, site) in WORKDAY_COMPANIES.items():
        if ql == name.lower() or ql in name.lower():
            c_url, total, jobs = _fetch_workday_board(name, tenant, wd, site, None, keywords, location, respect_yoe)
            return {"ok": True, "company": name, "careers_url": c_url, "ats_type": "Workday", "total_on_board": total, "filtered_count": len(jobs), "jobs": jobs}

    for name, slug in ASHBY_COMPANIES.items():
        if ql == name.lower() or ql in name.lower():
            c_url, total, jobs = _fetch_ashby_board(name, slug, keywords, location, respect_yoe)
            return {"ok": True, "company": name, "careers_url": c_url, "ats_type": "Ashby", "total_on_board": total, "filtered_count": len(jobs), "jobs": jobs}

    for name, slug in GREENHOUSE_COMPANIES.items():
        if ql == name.lower() or ql in name.lower():
            c_url, total, jobs = _fetch_greenhouse_board(name, slug, keywords, location, respect_yoe)
            return {"ok": True, "company": name, "careers_url": c_url, "ats_type": "Greenhouse", "total_on_board": total, "filtered_count": len(jobs), "jobs": jobs}

    for name, slug in LEVER_COMPANIES.items():
        if ql == name.lower() or ql in name.lower():
            c_url, total, jobs = _fetch_lever_board(name, slug, keywords, location, respect_yoe)
            return {"ok": True, "company": name, "careers_url": c_url, "ats_type": "Lever", "total_on_board": total, "filtered_count": len(jobs), "jobs": jobs}

    # 3. Dynamic discovery across ATS providers
    discovered = _probe_ats_for_company(q)
    if discovered:
        ats = discovered["ats"]
        if ats == "Ashby":
            c_url, total, jobs = _fetch_ashby_board(q.title(), discovered["slug"], keywords, location, respect_yoe)
        elif ats == "Greenhouse":
            c_url, total, jobs = _fetch_greenhouse_board(q.title(), discovered["slug"], keywords, location, respect_yoe)
        elif ats == "Lever":
            c_url, total, jobs = _fetch_lever_board(q.title(), discovered["slug"], keywords, location, respect_yoe)
        elif ats == "SmartRecruiters":
            c_url, total, jobs = _fetch_smartrecruiters_board(q.title(), discovered["slug"], keywords, location, respect_yoe)
        else:
            c_url, total, jobs = _fetch_workday_board(
                q.title(), discovered["tenant"], discovered["wd_cluster"], discovered["site"],
                None, keywords, location, respect_yoe,
            )
        return {
            "ok": True,
            "company": q.title(),
            "careers_url": c_url,
            "ats_type": ats,
            "total_on_board": total,
            "filtered_count": len(jobs),
            "jobs": jobs,
        }

    # 4. Web fallback to locate official careers page URL
    fallback_url = _discover_career_url_fallback(q)
    return {
        "ok": True,
        "company": q.title(),
        "careers_url": fallback_url,
        "ats_type": "External Career Site",
        "total_on_board": 0,
        "filtered_count": 0,
        "jobs": [],
        "note": (
            f"Found careers link for {q.title()}, which uses a custom portal rather than a public ATS JSON API. "
            "Open the careers link, pick any job URL, and paste it into the Playwright Co-Pilot bar to pre-fill!"
        ),
    }


def main():
    parser = argparse.ArgumentParser(description="Find company careers page and filter jobs.")
    parser.add_argument("query", help="Company name or direct careers/ATS URL")
    parser.add_argument("--keywords", default="", help="Comma-separated title/skill keywords")
    parser.add_argument("--location", default="", help="Location filter (e.g. Bengaluru, India, Remote)")
    parser.add_argument("--all-yoe", action="store_true", help="Disable 7-9 YOE filter")
    args = parser.parse_args()

    res = find_company_careers(
        args.query,
        keywords=args.keywords,
        location=args.location,
        respect_yoe=not args.all_yoe,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
