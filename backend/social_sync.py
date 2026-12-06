"""
Automated Blog Bulletin & Social Feed Sync Service.

Supports strictly sanctioned, documented paths:
  1. Official X API v2 (when X_BEARER_TOKEN is configured for @BharathB2006)
  2. Official Facebook Graph API v20.0 (when FB_PAGE_ACCESS_TOKEN is configured)
  3. Any RSS/Atom feed URL (when SOCIAL_RSS_URL is configured, e.g. RSS.app / Zapier / IFTTT)
  4. Automated Daily ECMWF IFS + AIFS GRIB2 Synoptic Dispatch (always active)
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import get_settings
from models import BlogPost, WeatherReading

logger = logging.getLogger(__name__)
IST = timezone(timedelta(hours=5, minutes=30))
ROOT_DIR = Path(__file__).resolve().parent.parent


def _strip_html(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", raw or "")
    return html.unescape(re.sub(r"\s+", " ", txt)).strip()


def _extract_img_url(raw_html: str) -> str:
    m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', raw_html or "", re.I)
    return html.unescape(m.group(1)).strip() if m else ""


def _parse_pub_date(raw: Optional[str]) -> datetime:
    if not raw:
        return datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        dt = parsedate_to_datetime(raw.strip())
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    except Exception:
        pass
    try:
        iso = raw.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except Exception:
        return datetime.now(timezone.utc).replace(tzinfo=None)


async def _upsert_post(
    db: AsyncSession,
    *,
    slug: str,
    title: str,
    content: str,
    source: str,
    published_at: datetime,
) -> bool:
    existing_q = await db.execute(select(BlogPost).where(BlogPost.slug == slug))
    existing = existing_q.scalar_one_or_none()
    if existing is not None:
        if source == "ecmwf_auto":
            existing.title = title
            existing.content = content
            existing.published_at = published_at
            return False
        return False

    db.add(
        BlogPost(
            slug=slug[:500],
            title=title[:500],
            content=content,
            source=source[:32],
            published_at=published_at,
        )
    )
    return True


def build_live_ecmwf_synopsis() -> Dict[str, Any]:
    """Build real-time regional rainfall breakdown from latest processed ECMWF IFS+AIFS GRIB2 data."""
    now_ist = datetime.now(IST)
    json_path = ROOT_DIR / "rainnow_data" / "grib" / "ecmwf_tn_latest.json"
    default_regions = [
        {"zone": "Chennai, Tiruvallur & Chengalpattu", "range_mm": "0.0–0.1 mm", "summary": "Generally dry boundary layer; weak onshore breeze."},
        {"zone": "Puducherry, Auroville & Cuddalore", "range_mm": "0.0–0.1 mm", "summary": "No significant rain expected over the next 24 hours."},
        {"zone": "Cauvery Delta (Nagapattinam, Karaikal)", "range_mm": "0.0–0.2 mm", "summary": "Dry offshore profile across the coastal delta belt."},
        {"zone": "Western & Southern TN (Coimbatore, Madurai)", "range_mm": "0.0–0.1 mm", "summary": "Mostly clear skies with isolated coastal mist."},
    ]

    if not json_path.exists():
        return {
            "date_label": now_ist.strftime("%d %b %Y"),
            "run_label": "Awaiting GRIB2 cycle",
            "headline": f"Tamil Nadu & Puducherry Weather Outlook — {now_ist.strftime('%d %b %Y')}",
            "synopsis": "Live ECMWF IFS and AIFS-Single fields are initializing on the scheduler.",
            "regions": default_regions,
        }

    try:
        meta = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception:
        return {
            "date_label": now_ist.strftime("%d %b %Y"),
            "run_label": "Unavailable",
            "headline": f"Tamil Nadu & Puducherry Weather Outlook — {now_ist.strftime('%d %b %Y')}",
            "synopsis": "Live ECMWF summary unavailable right now.",
            "regions": default_regions,
        }

    day1_rows = meta.get("districts_by_day", {}).get("1", [])
    models_meta = meta.get("models", {})
    ifs_run = models_meta.get("ifs", {}).get("run_utc", "Latest cycle")
    aifs_run = models_meta.get("aifs", {}).get("run_utc", "Latest cycle")

    by_id = {r["id"]: r for r in day1_rows}

    def _zone_stats(ids: List[str]) -> tuple[float, float]:
        vals = [0.5 * (float(by_id[i]["ifs_mm"]) + float(by_id[i]["aifs_mm"])) for i in ids if i in by_id]
        if not vals:
            return 0.0, 0.0
        return round(min(vals), 1), round(max(vals), 1)

    def _desc(hi: float) -> str:
        if hi >= 64.5:
            return "Heavy convergence expected; track radar cells closely for localized downpours."
        if hi >= 15.6:
            return "Moderate rainfall spells indicated in multi-model IFS + AIFS consensus."
        if hi >= 2.5:
            return "Light passing showers possible under coastal moisture convergence."
        return "Predominantly dry conditions with near-zero synoptic forcing in both IFS & AIFS."

    zones = [
        ("Chennai, Tiruvallur & Chengalpattu", ["CHENN", "TRVLR", "KANCH", "CHNGP"]),
        ("Puducherry, Auroville & Cuddalore", ["PUDUC", "AUROV", "CUDDL"]),
        ("Cauvery Delta (Nagapattinam, Karaikal)", ["NAGAP", "KARAI"]),
        ("Western & Southern TN (Coimbatore, Madurai)", ["COIMB", "MADUR", "TRICH", "TIRUN"]),
    ]

    regions_out = []
    overall_max = 0.0
    wettest_name = "Tamil Nadu"
    for row in day1_rows:
        avg_v = 0.5 * (float(row.get("ifs_mm", 0.0)) + float(row.get("aifs_mm", 0.0)))
        if avg_v > overall_max:
            overall_max = avg_v
            wettest_name = row.get("name", "Tamil Nadu")

    for label, ids in zones:
        lo, hi = _zone_stats(ids)
        regions_out.append({
            "zone": label,
            "range_mm": f"{lo:.1f}–{hi:.1f} mm" if hi > lo else f"{hi:.1f} mm",
            "summary": _desc(hi),
        })

    if overall_max >= 35.5:
        headline = f"Active Rain Convergence Over {wettest_name} — {now_ist.strftime('%d %b %Y')}"
        synopsis = f"ECMWF IFS ({ifs_run}) & AIFS-Single ({aifs_run}) indicate enhanced 24-hour moisture convergence peaking up to {overall_max:.1f} mm around {wettest_name}."
    elif overall_max >= 5.0:
        headline = f"Isolated Coastal & Interior Showers Expected — {now_ist.strftime('%d %b %Y')}"
        synopsis = f"ECMWF IFS ({ifs_run}) & AIFS-Single ({aifs_run}) signal scattered light-to-moderate showers (peak {overall_max:.1f} mm near {wettest_name}) across TN & Puducherry."
    else:
        headline = f"Dry & Fair Weather Across Tamil Nadu & Puducherry — {now_ist.strftime('%d %b %Y')}"
        synopsis = f"Latest ECMWF IFS ({ifs_run}) & AIFS-Single ({aifs_run}) GRIB2 runs show stable dry-season boundary conditions across TN & PY (24h domain peak {overall_max:.1f} mm)."

    return {
        "date_label": now_ist.strftime("%d %b %Y"),
        "run_label": f"IFS {ifs_run} · AIFS {aifs_run}",
        "headline": headline,
        "synopsis": synopsis,
        "regions": regions_out,
    }


async def sync_social_posts(db: AsyncSession) -> Dict[str, Any]:
    """
    Synchronize posts from configured official X API v2, Facebook Graph API, or RSS URL,
    and update today's live automated ECMWF GRIB2 weather bulletin.
    """
    settings = get_settings()
    inserted = 0
    errors: List[str] = []

    # 1. Automated Daily ECMWF GRIB2 Bulletin (always runs live)
    syn = build_live_ecmwf_synopsis()
    today_tag = datetime.now(IST).strftime("%Y%m%d")
    bullet_lines = [syn["synopsis"], ""] + [f"• {r['zone']}: {r['range_mm']} — {r['summary']}" for r in syn["regions"]]
    added_auto = await _upsert_post(
        db,
        slug=f"ecmwf-bulletin-{today_tag}",
        title=syn["headline"],
        content="\n".join(bullet_lines),
        source="ecmwf_auto",
        published_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    if added_auto:
        inserted += 1

    # 2. RSS / Atom Feed Polling (works with X / Facebook RSS bridges when SOCIAL_RSS_URL is set)
    rss_url = (settings.SOCIAL_RSS_URL or "").strip()
    if rss_url:
        try:
            async with httpx.AsyncClient(timeout=15.0, headers={"User-Agent": "NowCast-TN/1.0"}) as client:
                resp = await client.get(rss_url)
                resp.raise_for_status()
            root = ET.fromstring(resp.text)
            items = root.findall(".//item")
            if items:
                for it in items[:12]:
                    raw_desc = it.findtext("description") or ""
                    title = _strip_html(it.findtext("title") or "Pondicherry Weatherman Update")
                    desc_txt = _strip_html(raw_desc)
                    img_url = _extract_img_url(raw_desc)
                    link = (it.findtext("link") or "").strip()
                    guid = (it.findtext("guid") or link or title).strip()
                    pub = _parse_pub_date(it.findtext("pubDate"))
                    src = "x" if ("x.com" in link or "twitter.com" in link or "x.com" in rss_url) else ("facebook" if "facebook.com" in link else "rss")
                    slug = f"{src}-{hashlib.sha1(guid.encode('utf-8')).hexdigest()[:16]}"
                    parts = [desc_txt or title]
                    if img_url:
                        parts.append(f"Image: {img_url}")
                    if link:
                        parts.append(f"Source: {link}")
                    body = "\n\n".join(parts)
                    if await _upsert_post(db, slug=slug, title=title, content=body, source=src, published_at=pub):
                        inserted += 1
            else:
                ns = {"a": "http://www.w3.org/2005/Atom"}
                for entry in root.findall(".//a:entry", ns)[:12]:
                    title = _strip_html(entry.findtext("a:title", default="Social Update", namespaces=ns))
                    summary = _strip_html(entry.findtext("a:content", default="", namespaces=ns) or entry.findtext("a:summary", default="", namespaces=ns))
                    link_el = entry.find("a:link", ns)
                    link = link_el.attrib.get("href", "") if link_el is not None else ""
                    eid = entry.findtext("a:id", default=link or title, namespaces=ns)
                    pub = _parse_pub_date(entry.findtext("a:updated", default="", namespaces=ns))
                    slug = f"rss-{hashlib.sha1(eid.encode('utf-8')).hexdigest()[:16]}"
                    body = f"{summary}\n\nSource: {link}" if link else (summary or title)
                    if await _upsert_post(db, slug=slug, title=title, content=body, source="rss", published_at=pub):
                        inserted += 1
        except Exception as exc:
            errors.append(f"RSS sync: {exc}")

    # 3. Official X API v2 (when X_BEARER_TOKEN is configured)
    if (settings.X_BEARER_TOKEN or "").strip():
        try:
            headers = {"Authorization": f"Bearer {settings.X_BEARER_TOKEN.strip()}"}
            uname = (settings.X_USERNAME or "BharathB2006").lstrip("@")
            async with httpx.AsyncClient(timeout=15.0, headers=headers) as client:
                u_resp = await client.get(f"https://api.x.com/2/users/by/username/{uname}")
                u_resp.raise_for_status()
                uid = u_resp.json()["data"]["id"]
                t_resp = await client.get(
                    f"https://api.x.com/2/users/{uid}/tweets",
                    params={"max_results": 10, "tweet.fields": "created_at", "exclude": "replies"},
                )
                t_resp.raise_for_status()
                for tw in t_resp.json().get("data", []):
                    tid = tw["id"]
                    txt = tw["text"]
                    pub = _parse_pub_date(tw.get("created_at"))
                    title = txt.splitlines()[0][:90] + ("…" if len(txt) > 90 else "")
                    link = f"https://x.com/{uname}/status/{tid}"
                    if await _upsert_post(
                        db,
                        slug=f"x-{tid}",
                        title=title,
                        content=f"{txt}\n\nSource: {link}",
                        source="x",
                        published_at=pub,
                    ):
                        inserted += 1
        except Exception as exc:
            errors.append(f"X API v2 sync: {exc}")

    # 4. Official Facebook Graph API (when FB_PAGE_ACCESS_TOKEN is configured)
    if (settings.FB_PAGE_ACCESS_TOKEN or "").strip():
        try:
            pid = (settings.FB_PAGE_ID or "balabharath2006").strip()
            async with httpx.AsyncClient(timeout=15.0) as client:
                fb_resp = await client.get(
                    f"https://graph.facebook.com/v20.0/{pid}/posts",
                    params={
                        "fields": "id,message,created_time,permalink_url",
                        "limit": 10,
                        "access_token": settings.FB_PAGE_ACCESS_TOKEN.strip(),
                    },
                )
                fb_resp.raise_for_status()
                for fp in fb_resp.json().get("data", []):
                    msg = (fp.get("message") or "").strip()
                    if not msg:
                        continue
                    fid = fp["id"]
                    pub = _parse_pub_date(fp.get("created_time"))
                    title = msg.splitlines()[0][:90] + ("…" if len(msg) > 90 else "")
                    link = fp.get("permalink_url") or f"https://www.facebook.com/{pid}"
                    if await _upsert_post(
                        db,
                        slug=f"fb-{fid}",
                        title=title,
                        content=f"{msg}\n\nSource: {link}",
                        source="facebook",
                        published_at=pub,
                    ):
                        inserted += 1
        except Exception as exc:
            errors.append(f"Facebook Graph API sync: {exc}")

    await db.commit()

    return {
        "inserted": inserted,
        "errors": errors,
        "connectors": {
            "ecmwf_auto": True,
            "rss_configured": bool(rss_url),
            "x_api_configured": bool((settings.X_BEARER_TOKEN or "").strip()),
            "fb_api_configured": bool((settings.FB_PAGE_ACCESS_TOKEN or "").strip()),
        },
    }
