"""
Ask NowCast TN & Thuni Kaaya Podalama? (Clothes-Drying Check) Engine
====================================================================
Deterministic, transparent weather query & drying advisory engine for
Tamil Nadu and Puducherry covering all 2,054 India Post pincodes.
Reads directly from:
  - Calibrated 5-radar IMD DWR mosaic (next 90 min optical-flow extrapolation)
  - Local ECMWF IFS & AIFS-Single GRIB2 32x32 fields (00Z/12Z runs)
  - Multi-model 7-day feeds (ECMWF IFS, GFS, ICON, GEM + 51-member ECMWF ENS)
"""
from __future__ import annotations

import json
import math
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import numpy as np

UTC = timezone.utc
IST = timezone(timedelta(hours=5, minutes=30))

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

# Simple short-TTL memory cache for external multi-model & ensemble API calls (3 minutes)
_API_CACHE: Dict[str, Tuple[float, Any]] = {}

# Peninsular coast / Bay of Bengal checkpoints (within ~300 km of TN/Puducherry coast)
COASTAL_CHECKPOINTS = [
    ("Off Chennai / Coromandel", 13.0, 81.8),
    ("Off Puducherry / Karaikal", 11.5, 81.2),
    ("Palk Bay / Ramanathapuram", 9.5, 80.5),
    ("Comorin / Off Kanyakumari", 8.0, 78.2),
]

WEEKDAYS = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}


def _cached_get_json(url: str, params: dict, ttl_s: int = 180) -> Any:
    key = url + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    now = time.time()
    if key in _API_CACHE and (now - _API_CACHE[key][0]) < ttl_s:
        return _API_CACHE[key][1]
    resp = httpx.get(url, params=params, timeout=18.0)
    resp.raise_for_status()
    data = resp.json()
    _API_CACHE[key] = (now, data)
    return data


def _resolve_location(
    pin: Optional[str] = None,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    question: str = "",
) -> Tuple[Optional[dict], str]:
    """Resolve India Post pincode, district name in question, or GPS coords (kept private)."""
    import rainnow
    rainnow.HOME = ROOT_DIR / "rainnow_data"

    q_low = (question or "").lower()
    m_pin = re.search(r"\b(6[0-4]\d{4})\b", q_low)
    use_pin = m_pin.group(1) if m_pin else (pin.strip() if pin else None)

    resolver = rainnow.PincodeResolver()
    if any(k in q_low for k in ("my location", "here", "current location")) and lat is not None and lon is not None:
        return {
            "lat": float(lat),
            "lon": float(lon),
            "name": "Your location",
            "district": "Tamil Nadu / Puducherry",
            "pincode": None,
        }, "gps"

    if use_pin and re.match(r"^6[0-4]\d{4}$", use_pin):
        loc = resolver.resolve(use_pin)
        if loc:
            loc["pincode"] = use_pin
            return loc, "pincode"

    # Try district or city name match inside question text
    for dname, (dla, dlo) in sorted(rainnow.DISTRICTS.items(), key=lambda x: -len(x[0])):
        if re.search(rf"\b{re.escape(dname.lower())}\b", q_low):
            return {
                "lat": float(dla),
                "lon": float(dlo),
                "name": dname,
                "district": dname,
                "pincode": None,
            }, "district"

    # Common town aliases
    aliases = {
        "pondy": ("Puducherry", 11.93, 79.83),
        "pondicherry": ("Puducherry", 11.93, 79.83),
        "auroville": ("Auroville", 11.98, 79.81),
        "trichy": ("Tiruchirappalli", 10.79, 78.70),
        "ooty": ("Nilgiris", 11.41, 76.69),
        "tuticorin": ("Thoothukudi", 8.76, 78.13),
        "velachery": ("Chennai (Velachery)", 12.98, 80.22),
    }
    for alias, (aname, ala, alo) in aliases.items():
        if re.search(rf"\b{alias}\b", q_low):
            return {"lat": ala, "lon": alo, "name": aname, "district": aname, "pincode": None}, "district"

    if lat is not None and lon is not None:
        return {
            "lat": float(lat),
            "lon": float(lon),
            "name": "Your location",
            "district": "Tamil Nadu / Puducherry",
            "pincode": None,
        }, "gps"

    if pin and re.match(r"^6[0-4]\d{4}$", pin.strip()):
        loc = resolver.resolve(pin.strip())
        if loc:
            loc["pincode"] = pin.strip()
            return loc, "pincode"

    # Clean default: Puducherry / 605001
    loc = resolver.resolve("605001") or {"lat": 11.93, "lon": 79.83, "name": "Pondicherry H.O", "district": "Puducherry"}
    loc["pincode"] = "605001"
    return loc, "default"


def _parse_intent_and_time(question: str, intent_override: Optional[str] = None, window_override: Optional[str] = None) -> dict:
    q = (question or "").lower()
    now_ist = datetime.now(IST)

    # 1. Determine intent
    if intent_override in ("rain", "temperature", "coastal_low", "drying"):
        intent = intent_override
    elif any(k in q for k in ("low", "cyclone", "depression", "storm near", "bay of bengal", "coast")):
        intent = "coastal_low"
    elif any(k in q for k in ("thuni", "kaaya", "cloth", "dry")):
        intent = "drying"
    elif any(k in q for k in ("temp", "hot", "heat", "warm", "cool", "cold", "degree", "min ", "max ")):
        intent = "temperature"
    else:
        intent = "rain"

    # 2. Determine timeframe
    capped_note = None
    day_index: Optional[int] = None
    if window_override in ("next3h", "today", "tomorrow", "next7d"):
        window = window_override
        if window == "today":
            day_index = 0
        elif window == "tomorrow":
            day_index = 1
    elif any(k in q for k in ("next 3 hour", "next three hour", "3 hour", "90 min", "next hour", "this hour", "right now")):
        window = "next3h"
    elif any(k in q for k in ("15 day", "10 day", "this month", "next month", "two week")):
        window = "next7d"
        capped_note = "Our forecast models look 7 days ahead; showing the 7-day outlook."
    elif any(k in q for k in ("7 day", "seven day", "this week", "next week")):
        window = "next7d"
    elif "tomorrow" in q:
        window = "day"
        day_index = 1
    elif "weekend" in q:
        # Next Saturday/Sunday within 0..6
        cur_wd = now_ist.weekday()
        sat_off = (5 - cur_wd) % 7
        window = "day"
        day_index = sat_off
    else:
        matched_wd = None
        for wname, wd_num in WEEKDAYS.items():
            if re.search(rf"\b{wname}\b", q):
                matched_wd = wd_num
                break
        if matched_wd is not None:
            off = (matched_wd - now_ist.weekday()) % 7
            window = "day"
            day_index = off
        else:
            window = "today"
            day_index = 0

    return {
        "intent": intent,
        "window": window,
        "day_index": day_index,
        "capped_note": capped_note,
        "unsupported_note": (
            "Note: This Q&A covers live radar, 7-day rain/temperature consensus, and coastal low risks. "
            "Monsoon onset dates, landfall specifics, wind maps, and historical cyclone archives are not included here."
            if any(k in q for k in ("onset", "reservoir", "lake", "past cyclone", "landfall", "wind speed map"))
            else None
        ),
    }


def _local_ecmwf_grib_totals(lat: float, lon: float) -> Tuple[Optional[dict], Optional[dict]]:
    """Sample local downloaded ECMWF IFS & AIFS GRIB2 Day 1..3 totals & next-6h rates."""
    npz_path = ROOT_DIR / "rainnow_data" / "grib" / "ecmwf_tn_latest.npz"
    json_path = ROOT_DIR / "rainnow_data" / "grib" / "ecmwf_tn_latest.json"
    if not npz_path.exists() or not json_path.exists():
        return None, None
    try:
        with np.load(npz_path) as d:
            lats = d["lats"]
            lons = d["lons"]
            iy = int(np.argmin(np.abs(lats - lat)))
            ix = int(np.argmin(np.abs(lons - lon)))
            totals = {
                "ifs_days": [round(float(d["ifs_days"][k, iy, ix]), 1) for k in range(3)],
                "aifs_days": [round(float(d["aifs_days"][k, iy, ix]), 1) for k in range(3)],
                "ifs_next3h_mm": round(float(d["ifs_rate_next3h"][iy, ix]) * 3.0, 2),
                "aifs_next3h_mm": round(float(d["aifs_rate_next3h"][iy, ix]) * 3.0, 2),
            }
        meta = json.loads(json_path.read_text(encoding="utf-8"))
        return totals, meta
    except Exception:
        return None, None


def _answer_next3h(loc: dict) -> dict:
    """Next 90 min via 5-radar IMD DWR mosaic + 90-180 min via ECMWF IFS/AIFS + Open-Meteo."""
    import rainnow
    rainnow.HOME = ROOT_DIR / "rainnow_data"

    nc = rainnow.run_nowcast(members=8, engine="optical_flow")

    lat, lon = loc["lat"], loc["lon"]
    place_label = f"{loc['pincode']} — {loc['name']}" if loc.get("pincode") else loc["name"]

    radar_timeline = []
    radar_state = "dry"
    radar_time_ist = datetime.now(IST).strftime("%d %b %Y, %H:%M IST")
    radar_summary = "No significant rain echoes seen on the 5-radar IMD DWR mosaic over the next 90 minutes."
    covered = any(
        math.hypot((lat - r.lat) * 110.57, (lon - r.lon) * 111.32 * math.cos(math.radians(lat))) <= r.range_km
        for r in rainnow.RADARS.values()
    )
    nearby_cells = []
    if nc is not None:
        radar_time_ist = nc.time.astimezone(IST).strftime("%d %b %Y, %H:%M IST")
        pinfo = rainnow.point_nowcast(nc, lat, lon)
        radar_timeline = [t for t in pinfo.get("timeline", []) if t["minutes"] <= 90]
        radar_state = pinfo.get("state", "dry")
        radar_summary = pinfo.get("summary", radar_summary)
        for c in nc.cells:
            dist_km = math.hypot((c["lat"] - lat) * 110.57, (c["lon"] - lon) * 111.32 * math.cos(math.radians(lat)))
            if dist_km <= 60.0:
                nearby_cells.append({**c, "distance_km": round(dist_km, 1)})

    # 90-180 min supplement from Open-Meteo hourly + local ECMWF IFS/AIFS GRIB2
    om = _cached_get_json(
        "https://api.open-meteo.com/v1/forecast",
        {
            "latitude": lat,
            "longitude": lon,
            "hourly": "precipitation,precipitation_probability,temperature_2m,relative_humidity_2m",
            "forecast_days": 1,
            "timezone": "Asia/Kolkata",
        },
    )
    ec_tot, _ = _local_ecmwf_grib_totals(lat, lon)
    ec_3h = 0.0
    if ec_tot:
        ec_3h = round(0.5 * ec_tot["ifs_next3h_mm"] + 0.5 * ec_tot["aifs_next3h_mm"], 2)

    om_next3h_mm = 0.0
    om_max_prob = 0
    now_ist = datetime.now(IST)
    hourly = om.get("hourly", {})
    for t_str, pr, pb in zip(hourly.get("time", []), hourly.get("precipitation", []), hourly.get("precipitation_probability", [])):
        try:
            dt = datetime.fromisoformat(t_str).replace(tzinfo=IST)
        except Exception:
            continue
        diff_h = (dt - now_ist).total_seconds() / 3600.0
        if 0.0 <= diff_h <= 3.5:
            om_next3h_mm += float(pr or 0.0)
            om_max_prob = max(om_max_prob, int(pb or 0))
    om_next3h_mm = round(om_next3h_mm, 2)

    if radar_state in ("raining_now", "rain_expected") or nearby_cells:
        headline = f"Rain signal detected near {place_label}"
    elif ec_3h >= 0.3 or om_next3h_mm >= 0.3:
        headline = f"Light shower possible over next 3h at {place_label}"
    else:
        headline = f"Dry conditions expected for the next 3 hours at {place_label}"

    return {
        "headline": headline,
        "answer": (
            f"First 90 min (IMD 5-radar mosaic): {radar_summary} "
            f"Beyond 90 min to 3h: ECMWF IFS/AIFS GRIB2 shows ~{ec_3h} mm and regional models show ~{om_next3h_mm} mm ({om_max_prob}% prob). "
            f"Note: Radar extrapolates current echoes and cannot foresee newly initiating or decaying cells."
        ),
        "verdict_badge": "No rain expected" if radar_state == "dry" and ec_3h < 0.3 and om_next3h_mm < 0.3 else "Rain signal",
        "metrics": {
            "covered_by_radar": covered,
            "radar_time_ist": radar_time_ist,
            "nearby_cells_count": len(nearby_cells),
            "ecmwf_3h_mm": ec_3h,
            "model_3h_mm": om_next3h_mm,
            "model_3h_prob": om_max_prob,
        },
        "timeline": radar_timeline,
        "nearby_cells": nearby_cells[:3],
    }


def _fetch_multimodel_7d(lat: float, lon: float) -> dict:
    """Fetch 7-day daily precipitation + Tmax/Tmin across ECMWF IFS, GFS, ICON, GEM + 51-member ENS."""
    om = _cached_get_json(
        "https://api.open-meteo.com/v1/forecast",
        {
            "latitude": lat,
            "longitude": lon,
            "daily": "precipitation_sum,temperature_2m_max,temperature_2m_min",
            "forecast_days": 7,
            "models": "ecmwf_ifs025,gfs_seamless,icon_global,gem_global",
            "timezone": "Asia/Kolkata",
        },
    )
    ens = _cached_get_json(
        "https://ensemble-api.open-meteo.com/v1/ensemble",
        {
            "latitude": lat,
            "longitude": lon,
            "daily": "precipitation_sum",
            "forecast_days": 7,
            "models": "ecmwf_ifs025",
            "timezone": "Asia/Kolkata",
        },
    )
    return {"om": om.get("daily", {}), "ens": ens.get("daily", {})}


def _collect_day_model_totals(multi: dict, day_idx: int, ec_tot: Optional[dict]) -> List[Tuple[str, float]]:
    """Gather available deterministic + ensemble model totals (mm) for day_idx (0..6)."""
    daily_om = multi["om"]
    daily_ens = multi["ens"]
    items: List[Tuple[str, float]] = []

    model_keys = [
        ("ECMWF IFS 0.25°", "precipitation_sum_ecmwf_ifs025"),
        ("NOAA GFS", "precipitation_sum_gfs_seamless"),
        ("DWD ICON", "precipitation_sum_icon_global"),
        ("ECCC GEM", "precipitation_sum_gem_global"),
    ]
    for label, key in model_keys:
        arr = daily_om.get(key)
        if arr and day_idx < len(arr) and arr[day_idx] is not None:
            items.append((label, round(float(arr[day_idx]), 1)))

    # Add 51-member ECMWF Ensemble mean & local downloaded GRIB2 runs (Day 1..3)
    ens_vals = []
    for k, arr in daily_ens.items():
        if k.startswith("precipitation_sum") and arr and day_idx < len(arr) and arr[day_idx] is not None:
            ens_vals.append(float(arr[day_idx]))
    if ens_vals:
        items.append(("ECMWF ENS Mean (51 mem)", round(float(np.mean(ens_vals)), 1)))

    if ec_tot and day_idx < 3:
        items.append(("Local GRIB2 IFS", ec_tot["ifs_days"][day_idx]))
        items.append(("Local GRIB2 AIFS", ec_tot["aifs_days"][day_idx]))

    return items


def _answer_daily_rain(loc: dict, window: str, day_idx: Optional[int], capped_note: Optional[str]) -> dict:
    lat, lon = loc["lat"], loc["lon"]
    place_label = f"{loc['pincode']} — {loc['name']}" if loc.get("pincode") else loc["name"]

    multi_spot = _fetch_multimodel_7d(lat, lon)
    # Sample 1 offset (~22 km inland/coastal) for 25 km nearby check
    multi_near = _fetch_multimodel_7d(round(lat + 0.16, 3), round(lon + 0.16, 3))
    ec_tot, ec_meta = _local_ecmwf_grib_totals(lat, lon)

    times = multi_spot["om"].get("time", [])
    days_to_check = list(range(len(times))) if window == "next7d" else [min(day_idx or 0, max(0, len(times) - 1))]

    daily_breakdown = []
    # Aggregate across window: max 1-day count or 7-day total per model
    if window == "next7d":
        model_totals_7d: Dict[str, float] = {}
        near_totals_7d: Dict[str, float] = {}
        for di in days_to_check:
            for lbl, val in _collect_day_model_totals(multi_spot, di, ec_tot):
                model_totals_7d[lbl] = round(model_totals_7d.get(lbl, 0.0) + val, 1)
            for lbl, val in _collect_day_model_totals(multi_near, di, None):
                near_totals_7d[lbl] = round(near_totals_7d.get(lbl, 0.0) + val, 1)
            day_items = _collect_day_model_totals(multi_spot, di, ec_tot)
            vals = [v for _, v in day_items] or [0.0]
            daily_breakdown.append({
                "date": times[di] if di < len(times) else f"Day {di+1}",
                "min_mm": min(vals),
                "max_mm": max(vals),
                "wet_models": sum(1 for v in vals if v >= 5.0),
                "total_models": len(vals),
            })
        items = list(model_totals_7d.items())
        near_items = list(near_totals_7d.items())
        time_label = "the next 7 days"
    else:
        di = days_to_check[0]
        items = _collect_day_model_totals(multi_spot, di, ec_tot)
        near_items = _collect_day_model_totals(multi_near, di, None)
        date_str = times[di] if di < len(times) else ""
        time_label = "Today" if di == 0 else ("Tomorrow" if di == 1 else date_str)
        daily_breakdown = [{"model": lbl, "mm": v} for lbl, v in items]

    vals = [v for _, v in items] or [0.0]
    n_tot = len(vals)
    n_5 = sum(1 for v in vals if v >= 5.0)
    n_15 = sum(1 for v in vals if v >= 15.0)
    near_vals = [v for _, v in near_items] or [0.0]
    n_near_5 = sum(1 for v in near_vals if v >= 5.0)

    lo_mm, hi_mm = min(vals), max(vals)

    # Exact majority-of-models consensus wording rule
    if n_15 > n_tot / 2.0:
        verdict = "Rain is likely"
        verdict_detail = f"{n_15} of {n_tot} models show 15 mm or more (range {lo_mm:.1f}–{hi_mm:.1f} mm)."
    elif n_5 > n_tot / 2.0:
        verdict = "Showers are likely"
        verdict_detail = f"{n_5} of {n_tot} models show 5 mm or more (range {lo_mm:.1f}–{hi_mm:.1f} mm)."
    elif n_near_5 > len(near_vals) / 2.0:
        verdict = "Showers are likely nearby"
        verdict_detail = f"Fewer than half show 5 mm+ at {loc['name']}, but {n_near_5} of {len(near_vals)} show 5 mm+ within ~25 km (at spot: {lo_mm:.1f}–{hi_mm:.1f} mm)."
    else:
        verdict = "No significant rain is expected"
        verdict_detail = f"{n_5} of {n_tot} models reach 5 mm+ (model range {lo_mm:.1f}–{hi_mm:.1f} mm)."

    extra = f" {capped_note}" if capped_note else ""
    return {
        "headline": f"{verdict} — {place_label} ({time_label})",
        "answer": f"Across {n_tot} forecast models for {time_label}: {verdict_detail}{extra}",
        "verdict_badge": verdict,
        "metrics": {
            "models_checked": n_tot,
            "models_ge_5mm": n_5,
            "models_ge_15mm": n_15,
            "range_min_mm": lo_mm,
            "range_max_mm": hi_mm,
            "ecmwf_grib_synced": ec_meta["generated_at_ist"] if ec_meta else None,
        },
        "models_breakdown": [{"model": lbl, "mm": v} for lbl, v in items],
        "daily_breakdown": daily_breakdown,
    }


def _answer_temperature(loc: dict, window: str, day_idx: Optional[int], capped_note: Optional[str]) -> dict:
    lat, lon = loc["lat"], loc["lon"]
    place_label = f"{loc['pincode']} — {loc['name']}" if loc.get("pincode") else loc["name"]
    multi = _fetch_multimodel_7d(lat, lon)["om"]
    times = multi.get("time", [])

    def _day_temps(di: int) -> dict:
        tmax_list, tmin_list = [], []
        for mk in ("ecmwf_ifs025", "gfs_seamless", "icon_global", "gem_global"):
            ax = multi.get(f"temperature_2m_max_{mk}")
            an = multi.get(f"temperature_2m_min_{mk}")
            if ax and di < len(ax) and ax[di] is not None:
                tmax_list.append(float(ax[di]))
            if an and di < len(an) and an[di] is not None:
                tmin_list.append(float(an[di]))
        return {
            "date": times[di] if di < len(times) else f"Day {di+1}",
            "tmax_avg": round(float(np.mean(tmax_list)), 1) if tmax_list else None,
            "tmax_max": round(float(max(tmax_list)), 1) if tmax_list else None,
            "tmin_avg": round(float(np.mean(tmin_list)), 1) if tmin_list else None,
            "tmin_min": round(float(min(tmin_list)), 1) if tmin_list else None,
            "models_used": len(tmax_list),
        }

    if window == "next7d":
        rows = [_day_temps(i) for i in range(len(times))]
        hi = max((r["tmax_max"] for r in rows if r["tmax_max"] is not None), default=None)
        lo = min((r["tmin_min"] for r in rows if r["tmin_min"] is not None), default=None)
        extra = f" {capped_note}" if capped_note else ""
        return {
            "headline": f"7-Day Temperature Outlook — {place_label}",
            "answer": f"Daytime highs range up to {hi}°C and night lows dip to {lo}°C across up to 4 global models over the next 7 days.{extra}",
            "verdict_badge": f"{lo}°C – {hi}°C",
            "metrics": {"tmax_peak_c": hi, "tmin_low_c": lo},
            "daily_breakdown": rows,
        }

    di = min(day_idx or 0, max(0, len(times) - 1))
    r = _day_temps(di)
    label = "Today" if di == 0 else ("Tomorrow" if di == 1 else r["date"])
    return {
        "headline": f"Temperature ({label}) — {place_label}",
        "answer": f"{label} expects a daytime high around {r['tmax_avg']}°C (model peak {r['tmax_max']}°C) and a night minimum near {r['tmin_avg']}°C (low {r['tmin_min']}°C) across {r['models_used']} models.",
        "verdict_badge": f"High {r['tmax_avg']}°C / Low {r['tmin_avg']}°C",
        "metrics": r,
        "daily_breakdown": [r],
    }


def _answer_coastal_low() -> dict:
    """Count how many of 51 ECMWF ENS members drop MSLP <= 1005 hPa within ~300 km of the coast over 7 days."""
    lats = ",".join(str(p[1]) for p in COASTAL_CHECKPOINTS)
    lons = ",".join(str(p[2]) for p in COASTAL_CHECKPOINTS)
    data = _cached_get_json(
        "https://ensemble-api.open-meteo.com/v1/ensemble",
        {
            "latitude": lats,
            "longitude": lons,
            "daily": "pressure_msl_min",
            "forecast_days": 7,
            "models": "ecmwf_ifs025",
            "timezone": "GMT",
        },
    )
    if isinstance(data, dict):
        data = [data]

    member_keys = [k for k in data[0].get("daily", {}).keys() if k.startswith("pressure_msl_min")]
    low_members = set()
    min_pressure_seen = 1020.0
    checkpoint_summary = []

    for (cp_name, c_lat, c_lon), pt in zip(COASTAL_CHECKPOINTS, data):
        daily = pt.get("daily", {})
        cp_lows = 0
        cp_min_p = 1020.0
        for mk in member_keys:
            vals = [float(v) for v in (daily.get(mk) or []) if v is not None]
            if not vals:
                continue
            m_min = min(vals)
            cp_min_p = min(cp_min_p, m_min)
            min_pressure_seen = min(min_pressure_seen, m_min)
            if m_min <= 1005.0:
                cp_lows += 1
                low_members.add(mk)
        checkpoint_summary.append({
            "zone": cp_name,
            "lat": c_lat,
            "lon": c_lon,
            "members_with_low": cp_lows,
            "lowest_mslp_hpa": round(cp_min_p, 1),
        })

    n_mem = max(1, len(member_keys))
    cnt = len(low_members)
    if cnt == 0:
        verdict = "Not expected"
    elif cnt <= n_mem / 8.0:
        verdict = "Unlikely"
    elif cnt <= n_mem / 2.0:
        verdict = "Possible"
    elif cnt <= (3.0 * n_mem) / 4.0:
        verdict = "Likely"
    else:
        verdict = "Very likely"

    return {
        "headline": f"Coastal Low-Pressure Check: {verdict}",
        "answer": (
            f"Checked {n_mem} ECMWF IFS ensemble members across 4 coastal zones within 300 km of Tamil Nadu & Puducherry "
            f"for the next 7 days: {cnt} of {n_mem} members show mean sea-level pressure dropping to ≤1005 hPa "
            f"(lowest simulated MSLP: {min_pressure_seen:.1f} hPa). Coastal low formation is rated '{verdict}'."
        ),
        "verdict_badge": f"{verdict} ({cnt}/{n_mem} runs)",
        "metrics": {
            "ensemble_members": n_mem,
            "members_with_low": cnt,
            "lowest_mslp_hpa": round(min_pressure_seen, 1),
        },
        "checkpoints": checkpoint_summary,
    }


def answer_ask_question(
    question: str = "",
    pin: Optional[str] = None,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    intent_override: Optional[str] = None,
    window_override: Optional[str] = None,
) -> dict:
    """Unified Ask NowCast TN dispatcher."""
    loc, source = _resolve_location(pin=pin, lat=lat, lon=lon, question=question)
    parsed = _parse_intent_and_time(question, intent_override=intent_override, window_override=window_override)
    intent = parsed["intent"]
    window = parsed["window"]

    if intent == "coastal_low":
        core = _answer_coastal_low()
    elif intent == "drying":
        dry = evaluate_clothes_drying(pin=loc.get("pincode"), lat=loc["lat"], lon=loc["lon"])
        core = {
            "headline": f"{dry['verdict_ta']} — {dry['verdict_en']}",
            "answer": dry["summary"],
            "verdict_badge": dry["status"].upper(),
            "metrics": dry["metrics"],
            "drying": dry,
        }
    elif intent == "temperature":
        core = _answer_temperature(loc, window, parsed["day_index"], parsed["capped_note"])
    elif window == "next3h":
        core = _answer_next3h(loc)
    else:
        core = _answer_daily_rain(loc, window, parsed["day_index"], parsed["capped_note"])

    _, ec_meta = _local_ecmwf_grib_totals(loc["lat"], loc["lon"])

    return {
        "status": "ok",
        "question": question,
        "intent": intent,
        "window": window,
        "location": {
            "name": loc["name"],
            "district": loc.get("district", ""),
            "pincode": loc.get("pincode"),
            "lat": round(loc["lat"], 4),
            "lon": round(loc["lon"], 4),
            "resolved_via": source,
        },
        "prepared_at_ist": ec_meta["generated_at_ist"] if ec_meta else datetime.now(IST).strftime("%d %b %Y, %H:%M IST"),
        "unsupported_note": parsed["unsupported_note"],
        **core,
    }


def evaluate_clothes_drying(
    pin: Optional[str] = None,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
) -> dict:
    """
    Physical clothes-drying advisory ('Thuni Kaaya Podalama?' / துணி காய போடலாமா?)
    combining next-90m live 5-radar IMD DWR mosaic, ECMWF IFS/AIFS GRIB2 rates,
    and hourly Vapor Pressure Deficit (VPD) + wind + solar radiation.
    """
    import rainnow
    rainnow.HOME = ROOT_DIR / "rainnow_data"

    loc, source = _resolve_location(pin=pin, lat=lat, lon=lon, question="")
    la, lo = loc["lat"], loc["lon"]
    place_label = f"{loc['pincode']} — {loc['name']}" if loc.get("pincode") else loc["name"]

    # 1. Check live radar next 90 min
    nc = rainnow.run_nowcast(members=8, engine="optical_flow")
    radar_rain_risk = False
    radar_note = "No approaching rain echoes on IMD 5-radar mosaic."
    if nc is not None:
        rinfo = rainnow.point_nowcast(nc, la, lo)
        if rinfo.get("state") in ("raining_now", "rain_expected"):
            radar_rain_risk = True
            radar_note = rinfo.get("summary", radar_note)

    # 2. Check hourly weather & solar/VPD for next 12 hours
    om = _cached_get_json(
        "https://api.open-meteo.com/v1/forecast",
        {
            "latitude": la,
            "longitude": lo,
            "hourly": "temperature_2m,relative_humidity_2m,wind_speed_10m,precipitation,precipitation_probability,cloud_cover,shortwave_radiation",
            "forecast_days": 2,
            "timezone": "Asia/Kolkata",
        },
    )
    ec_tot, _ = _local_ecmwf_grib_totals(la, lo)
    ec_3h = round(0.5 * ec_tot["ifs_next3h_mm"] + 0.5 * ec_tot["aifs_next3h_mm"], 2) if ec_tot else 0.0

    now_ist = datetime.now(IST)
    hourly = om.get("hourly", {})
    windows = []
    for t_s, t_c, rh, wsp, pr, pb, cld, rad in zip(
        hourly.get("time", []),
        hourly.get("temperature_2m", []),
        hourly.get("relative_humidity_2m", []),
        hourly.get("wind_speed_10m", []),
        hourly.get("precipitation", []),
        hourly.get("precipitation_probability", []),
        hourly.get("cloud_cover", []),
        hourly.get("shortwave_radiation", []),
    ):
        try:
            dt = datetime.fromisoformat(t_s).replace(tzinfo=IST)
        except Exception:
            continue
        if dt < now_ist - timedelta(minutes=30) or dt > now_ist + timedelta(hours=12):
            continue

        temp = float(t_c if t_c is not None else 28.0)
        rel_h = float(rh if rh is not None else 75.0)
        wind = float(wsp if wsp is not None else 8.0)
        precip = float(pr if pr is not None else 0.0)
        prob = int(pb if pb is not None else 0)
        solar = float(rad if rad is not None else 0.0)

        # Saturation Vapor Pressure Deficit (kPa) via Magnus formula
        es = 0.6108 * math.exp((17.27 * temp) / (temp + 237.3))
        vpd = max(0.0, es * (1.0 - rel_h / 100.0))

        # Physical drying score (0..100): high VPD + breeze + solar, penalized by rain/high RH
        score = min(100.0, vpd * 42.0 + wind * 1.4 + min(25.0, solar / 25.0))
        if precip >= 0.2 or prob >= 50:
            score = max(0.0, score - 65.0)
        elif rel_h >= 86.0:
            score = max(0.0, score - 25.0)

        windows.append({
            "time_ist": dt.strftime("%I %p"),
            "temp_c": round(temp, 1),
            "rh_pct": round(rel_h),
            "wind_kmh": round(wind, 1),
            "precip_mm": round(precip, 2),
            "rain_prob_pct": prob,
            "vpd_kpa": round(vpd, 2),
            "drying_score": round(score),
            "safe_to_dry": precip < 0.2 and prob < 40 and rel_h < 88,
        })

    # Overall verdict logic
    next6 = windows[:6] if windows else []
    any_rain_now = radar_rain_risk or ec_3h >= 0.5 or any(w["precip_mm"] >= 0.2 or w["rain_prob_pct"] >= 55 for w in next6[:3])
    later_rain = next((w for w in next6[3:] if w["precip_mm"] >= 0.2 or w["rain_prob_pct"] >= 45), None)
    avg_score = float(np.mean([w["drying_score"] for w in next6[:4]])) if next6 else 50.0
    avg_rh = float(np.mean([w["rh_pct"] for w in next6[:4]])) if next6 else 75.0
    is_night = now_ist.hour >= 18 or now_ist.hour < 6

    if any_rain_now:
        status = "no"
        verdict_ta = "மழை வாய்ப்பு — உள்ளே உலர்த்தவும்!"
        verdict_en = "Rain active or likely soon — keep laundry indoors"
        summary = f"For {place_label}, rain is active or forecast shortly ({radar_note}; ECMWF next 3h ~{ec_3h} mm). Avoid hanging outdoors."
        est_hours = "4–6+ hrs (Indoors)"
    elif later_rain:
        status = "caution"
        verdict_ta = "கவனம்! மாலையில் மழை வரலாம் — சீக்கிரம் எடுக்கவும்"
        verdict_en = f"Dry early — collect laundry before {later_rain['time_ist']} IST"
        summary = f"Clear window now at {place_label}, but rain risk climbs around {later_rain['time_ist']} IST ({later_rain['rain_prob_pct']}%)."
        est_hours = "2.5–3.5 hrs"
    elif avg_score >= 48 and not is_night:
        status = "yes"
        verdict_ta = "நல்ல வெயில் & காற்று! தாராளமாக உலர்த்தலாம்"
        verdict_en = "Optimal Sun & Breeze — Great Outdoor Drying Window"
        summary = f"Strong evaporation and clear radar at {place_label} (avg RH {avg_rh:.0f}%, ECMWF next 3h {ec_3h} mm)."
        est_hours = "1.5–2.5 hrs"
    elif avg_rh < 85:
        status = "yes" if not is_night else "caution"
        verdict_ta = "மிதமான காற்று — வெளியில் உலர்த்தலாம்" if not is_night else "மாலை/இரவு ஈரப்பதம் — மெதுவாக உலரும்"
        verdict_en = "Steady breeze drying with zero rain expected" if not is_night else "Dry skies (zero rain), though night humidity slows evaporation"
        summary = f"No rain expected over the next 6h at {place_label} (RH ~{avg_rh:.0f}%, radar clear). {'Morning sun will complete drying quickly.' if is_night else 'Good cross-ventilation outdoors.'}"
        est_hours = "2.5–4.0 hrs"
    else:
        status = "no"
        verdict_ta = "அதிக ஈரப்பதம் (>85%) — மெதுவாக உலரும்"
        verdict_en = "High ambient moisture (>85% RH) — indoor ventilation recommended"
        summary = f"No heavy rain echoes near {place_label}, but relative humidity stays high around ~{avg_rh:.0f}%."
        est_hours = "5+ hrs"

    return {
        "status": status,
        "verdict_ta": verdict_ta,
        "verdict_en": verdict_en,
        "summary": summary,
        "est_drying_hours": est_hours,
        "location": {
            "name": loc["name"],
            "district": loc.get("district", ""),
            "pincode": loc.get("pincode"),
            "lat": round(la, 4),
            "lon": round(lo, 4),
            "resolved_via": source,
        },
        "metrics": {
            "radar_note": radar_note,
            "ecmwf_3h_mm": ec_3h,
            "avg_score": round(avg_score),
            "avg_rh_pct": round(avg_rh),
        },
        "hourly_windows": windows[:10],
    }


TEMP_DISTRICTS = [
    ("CHENN", "Chennai", 13.0827, 80.2707, "North Coastal TN"),
    ("TRVLR", "Tiruvallur", 13.1432, 79.9083, "North Coastal TN"),
    ("KANCH", "Kanchipuram", 12.8342, 79.7036, "North Inland TN"),
    ("CHNGP", "Chengalpattu", 12.6841, 79.9836, "North Coastal TN"),
    ("PUDUC", "Puducherry", 11.9416, 79.8083, "Puducherry Coast"),
    ("CUDDL", "Cuddalore", 11.7480, 79.7714, "Central Coastal TN"),
    ("KARAI", "Karaikal", 10.9254, 79.8380, "Delta Coast"),
    ("NAGAP", "Nagapattinam", 10.7672, 79.8449, "Delta Coast"),
    ("THNJV", "Thanjavur", 10.7870, 79.1378, "Cauvery Delta"),
    ("TRICH", "Tiruchirappalli", 10.7905, 78.7047, "Central TN"),
    ("SALEM", "Salem", 11.6643, 78.1460, "Northwest TN"),
    ("VELLO", "Vellore", 12.9165, 79.1325, "North Inland TN"),
    ("COIMB", "Coimbatore", 11.0168, 76.9558, "Western TN"),
    ("ERODE", "Erode", 11.3410, 77.7172, "Western TN"),
    ("NILGI", "Nilgiris (Ooty)", 11.4102, 76.6950, "Western Ghats"),
    ("MADUR", "Madurai", 9.9252, 78.1198, "South Inland TN"),
    ("RAMAN", "Ramanathapuram", 9.3639, 78.8395, "Southeast Coast"),
    ("TIRUN", "Tirunelveli", 8.7139, 77.7567, "South TN"),
    ("KANYA", "Kanyakumari", 8.0883, 77.5385, "Deep South Coast"),
]


def build_temperature_map(day: int = 1, model: str = "blend") -> dict:
    """
    7-day Tamil Nadu & Puducherry Temperature & Convective Instability map
    powered by ECMWF IFS (ecmwf_ifs025) & DWD ICON (icon_global):
    Daily Max, Daily Min, Apparent Heat Stress (C), Dew-Point Spread (T - Td),
    and 6-hourly diurnal temperature progression.
    """
    day_idx = max(0, min(6, day - 1))
    lats = ",".join(str(d[2]) for d in TEMP_DISTRICTS)
    lons = ",".join(str(d[3]) for d in TEMP_DISTRICTS)

    daily_data = _cached_get_json(
        "https://api.open-meteo.com/v1/forecast",
        {
            "latitude": lats,
            "longitude": lons,
            "daily": "temperature_2m_max,temperature_2m_min,apparent_temperature_max",
            "hourly": "temperature_2m,dew_point_2m,relative_humidity_2m",
            "forecast_days": 7,
            "models": "ecmwf_ifs025,icon_global",
            "timezone": "Asia/Kolkata",
        },
        ttl_s=600,
    )
    if isinstance(daily_data, dict):
        daily_data = [daily_data]

    districts_out = []
    date_label = ""
    for (did, dname, dlat, dlon, dreg), res in zip(TEMP_DISTRICTS, daily_data):
        dy = res.get("daily", {})
        hr = res.get("hourly", {})
        times_d = dy.get("time", [])
        if not date_label and day_idx < len(times_d):
            date_label = times_d[day_idx]

        def _val(arr_key: str, idx: int, default: float = 28.0) -> Optional[float]:
            arr = dy.get(arr_key)
            if arr and idx < len(arr) and arr[idx] is not None:
                return float(arr[idx])
            return None

        tmax_ec = _val("temperature_2m_max_ecmwf_ifs025", day_idx)
        tmax_ic = _val("temperature_2m_max_icon_global", day_idx)
        tmin_ec = _val("temperature_2m_min_ecmwf_ifs025", day_idx)
        tmin_ic = _val("temperature_2m_min_icon_global", day_idx)
        app_ec = _val("apparent_temperature_max_ecmwf_ifs025", day_idx)
        app_ic = _val("apparent_temperature_max_icon_global", day_idx)

        def _pick(ec: Optional[float], ic: Optional[float], fallback: float) -> float:
            if model == "ecmwf" and ec is not None:
                return round(ec, 1)
            if model == "icon" and ic is not None:
                return round(ic, 1)
            vals = [v for v in (ec, ic) if v is not None]
            return round(float(np.mean(vals)), 1) if vals else fallback

        tmax = _pick(tmax_ec, tmax_ic, 30.0)
        tmin = _pick(tmin_ec, tmin_ic, 22.0)
        apparent_max = _pick(app_ec, app_ic, tmax + 2.0)

        # Compute 6-hourly diurnal curve & dew-point spread (convective instability cue) for chosen day
        h_times = hr.get("time", [])
        t_key = "temperature_2m_icon_global" if model == "icon" else "temperature_2m_ecmwf_ifs025"
        td_key = "dew_point_2m_icon_global" if model == "icon" else "dew_point_2m_ecmwf_ifs025"
        h_temp = hr.get(t_key) or hr.get("temperature_2m_ecmwf_ifs025") or []
        h_td = hr.get(td_key) or hr.get("dew_point_2m_ecmwf_ifs025") or []

        diurnal = []
        spreads = []
        target_date = times_d[day_idx] if day_idx < len(times_d) else ""
        for idx_h, ts_h in enumerate(h_times):
            if target_date and not ts_h.startswith(target_date):
                continue
            hh = ts_h.split("T")[1][:5]
            tv = float(h_temp[idx_h]) if idx_h < len(h_temp) and h_temp[idx_h] is not None else None
            tdv = float(h_td[idx_h]) if idx_h < len(h_td) and h_td[idx_h] is not None else None
            if tv is not None and tdv is not None:
                spreads.append(max(0.0, tv - tdv))
            if hh in ("00:00", "06:00", "12:00", "18:00") and tv is not None:
                diurnal.append({"time_ist": hh, "temp_c": round(tv, 1), "spread_c": round(max(0.0, tv - tdv), 1) if tdv is not None else None})

        avg_spread = round(float(np.mean(spreads)), 1) if spreads else 4.5
        districts_out.append({
            "id": did,
            "name": dname,
            "region": dreg,
            "lat": dlat,
            "lon": dlon,
            "tmax_c": tmax,
            "tmin_c": tmin,
            "apparent_max_c": apparent_max,
            "dew_point_spread_c": avg_spread,
            "ecmwf_tmax_c": round(tmax_ec, 1) if tmax_ec is not None else None,
            "icon_tmax_c": round(tmax_ic, 1) if tmax_ic is not None else None,
            "diurnal_6h": diurnal,
        })

    return {
        "status": "ok",
        "day": day_idx + 1,
        "date": date_label,
        "model": model,
        "generated_at_ist": datetime.now(IST).strftime("%d %b %Y, %H:%M IST"),
        "districts": districts_out,
    }
