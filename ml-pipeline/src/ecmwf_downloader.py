"""
Standalone ECMWF Open Data Downloader & 32x32 GRIB2 Preprocessor (IFS + AIFS-Single).
Downloads total precipitation (tp) GRIB2 fields via the official `ecmwf-opendata`
client strictly for ECMWF IFS (`ifs`) and ECMWF AIFS-Single (`aifs-single`), crops to
Tamil Nadu & Puducherry (7.8N-13.8N, 76.0E-80.5E), computes true unit-scaled
mm accumulations and mm/h rain-rate grids, and exports 32x32 tensors ready for
ConvLSTM, LSTMAtU-Net, and TransAtU-Net nowcast inference.

Usage:
    python ecmwf_downloader.py --models ifs aifs --days 3
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

import numpy as np
import xarray as xr
from ecmwf.opendata import Client

UTC = timezone.utc
IST = timezone(timedelta(hours=5, minutes=30))

# Tamil Nadu & Puducherry Bounding Box & 32x32 Model Grid
TN_BBOX = dict(lat_min=7.8, lat_max=13.8, lon_min=76.0, lon_max=80.5)
GRID_H, GRID_W = 32, 32
DEFAULT_OUT_DIR = Path(__file__).resolve().parent.parent.parent / "rainnow_data" / "grib"

ECMWF_MODELS = {
    "ifs": "ifs",
    "aifs": "aifs-single",
}

TN_CITIES = {
    "CHENN": ("Chennai City / Marina", 13.0827, 80.2707, "North Coastal TN"),
    "TRVLR": ("Tiruvallur (Avadi / Ponneri)", 13.1432, 79.9083, "North Coastal TN"),
    "KANCH": ("Kanchipuram / Sriperumbudur", 12.8342, 79.7036, "North Inland TN"),
    "CHNGP": ("Chengalpattu / Mahabalipuram", 12.6841, 79.9836, "North Coastal TN"),
    "PUDUC": ("Puducherry (White Town / Lawspet)", 11.9416, 79.8083, "Central Coastal PY"),
    "AUROV": ("Auroville / Bommayapalayam", 11.9877, 79.7936, "Central Coastal TN"),
    "CUDDL": ("Cuddalore Coastal Port", 11.7480, 79.7714, "Central Coastal TN"),
    "KARAI": ("Karaikal Port", 10.9254, 79.8380, "Delta Coastal PY"),
    "NAGAP": ("Nagapattinam / Velankanni", 10.7672, 79.8449, "Delta Coastal TN"),
    "TRICH": ("Tiruchirappalli Central", 10.7905, 78.7047, "Central TN"),
    "MADUR": ("Madurai City", 9.9252, 78.1198, "South Inland TN"),
    "COIMB": ("Coimbatore / Pollachi", 11.0168, 76.9558, "Western TN"),
    "SALEM": ("Salem / Shevaroys", 11.6643, 78.1460, "Northwest TN"),
    "VELLO": ("Vellore / Katpadi", 12.9165, 79.1325, "North Inland TN"),
    "TIRUN": ("Tirunelveli / Palayamkottai", 8.7139, 77.7567, "South TN"),
    "THOOT": ("Thoothukudi Port", 8.7642, 78.1348, "South Coastal TN"),
    "KANYA": ("Kanyakumari Coastal", 8.0883, 77.5385, "Deep South TN"),
    "NILGI": ("Nilgiris (Ooty / Coonoor)", 11.4102, 76.6950, "Western Ghats TN"),
    "RAMAN": ("Ramanathapuram / Rameswaram", 9.3639, 78.8395, "Southeast Coastal TN"),
}


def find_latest_cycles(days: int = 3, now: Optional[datetime] = None) -> list[datetime]:
    """Return candidate UTC model run cycles accounting for ~6h open-data latency."""
    now = now or datetime.now(UTC)
    cycles = (0, 6, 12, 18) if days <= 3 else (0, 12)
    t = (now - timedelta(hours=6)).replace(minute=0, second=0, microsecond=0)
    candidates = []
    for back_h in range(0, 72):
        c = t - timedelta(hours=back_h)
        if c.hour in cycles and c not in candidates:
            candidates.append(c)
        if len(candidates) >= 8:
            break
    return candidates


def download_latest_model_tp(
    model_key: str,
    days: int = 3,
    out_dir: Path = DEFAULT_OUT_DIR,
    force_refresh: bool = False,
) -> Optional[Tuple[Path, datetime]]:
    """Query ECMWF Open Data Client for the latest available run of `ifs` or `aifs` and download `tp` GRIB2."""
    out_dir.mkdir(parents=True, exist_ok=True)
    model_src = ECMWF_MODELS[model_key]
    client = Client(source="ecmwf", model=model_src)
    steps = list(range(6, 24 * days + 1, 6))

    run_utc: Optional[datetime] = None
    try:
        latest_dt = client.latest(stream="oper", type="fc", step=steps[-1], param="tp")
        if latest_dt.tzinfo is None:
            latest_dt = latest_dt.replace(tzinfo=UTC)
        run_utc = latest_dt.astimezone(UTC)
    except Exception:
        run_utc = None

    candidates = ([run_utc] if run_utc else []) + find_latest_cycles(days)
    seen = set()
    for cand in candidates:
        if cand is None or cand in seen:
            continue
        seen.add(cand)
        target = out_dir / f"{model_key}_{cand:%Y%m%d%H}_tp.grib2"
        if not force_refresh and target.exists() and target.stat().st_size > 10_000:
            return target, cand
        try:
            client.retrieve(
                date=cand.strftime("%Y%m%d"),
                time=cand.hour,
                stream="oper",
                type="fc",
                step=steps,
                param="tp",
                target=str(target),
            )
            if target.exists() and target.stat().st_size > 10_000:
                return target, cand
        except Exception:
            target.unlink(missing_ok=True)

    # Fallback to most recent valid cached GRIB2 if portal unreachable
    cached = sorted(out_dir.glob(f"{model_key}_*_tp.grib2"))
    if cached:
        latest_file = cached[-1]
        stamp = latest_file.stem.split("_")[1]
        parsed_dt = datetime.strptime(stamp, "%Y%m%d%H").replace(tzinfo=UTC)
        return latest_file, parsed_dt
    return None


def _open_crop_tp(grib_path: Path, run_utc: datetime) -> Tuple[xr.DataArray, str, float]:
    """Open GRIB2 via cfgrib, crop to TN/Puducherry, and determine unit multiplier -> mm."""
    ds = xr.open_dataset(
        grib_path,
        engine="cfgrib",
        backend_kwargs={"filter_by_keys": {"shortName": "tp"}, "indexpath": ""},
    )
    try:
        da = ds["tp"].load()
    finally:
        ds.close()

    if "step" not in da.dims:
        da = da.expand_dims("step")

    da_tn = da.sortby("latitude").sel(
        latitude=slice(TN_BBOX["lat_min"] - 0.3, TN_BBOX["lat_max"] + 0.3),
        longitude=slice(TN_BBOX["lon_min"] - 0.3, TN_BBOX["lon_max"] + 0.3),
    )
    units = str(da_tn.attrs.get("units") or da_tn.attrs.get("GRIB_units") or "m").strip().lower()
    scale = 1000.0 if units == "m" else 1.0
    return da_tn * scale, units, scale


def parse_grib_tn_summary(grib_path: Path, run_utc: datetime) -> dict:
    """Summarize one ECMWF GRIB2 file on TN & Puducherry."""
    da_mm, units, scale = _open_crop_tp(grib_path, run_utc)
    steps_h = (da_mm["step"].values / np.timedelta64(1, "h")).astype(int)
    vals = np.maximum(0.0, da_mm.values)
    city_totals = {}
    for cid in ("CHENN", "PUDUC", "COIMB", "KARAI"):
        name, cla, clo, _ = TN_CITIES[cid]
        val = float(da_mm.isel(step=-1).interp(latitude=cla, longitude=clo, kwargs={"fill_value": "extrapolate"}).values)
        city_totals[name.split("/")[0].strip()] = round(max(0.0, val), 2)

    return {
        "file": str(grib_path),
        "run_utc": run_utc.isoformat(),
        "units": units,
        "scale_applied": scale,
        "shape": tuple(vals.shape),
        "steps_h": steps_h.tolist(),
        "max_domain_accum_mm": round(float(np.nanmax(vals)), 2),
        "city_accum_mm": city_totals,
    }


def _step_window_rate_and_days(
    da_mm: xr.DataArray,
    run_utc: datetime,
    grid_lats: np.ndarray,
    grid_lons: np.ndarray,
) -> Dict[str, np.ndarray]:
    """Compute time-aligned next-6h rain rate (mm/h) and Day 1..3 24h accumulations (mm) on 32x32 grid."""
    da_32 = da_mm.interp(
        latitude=grid_lats,
        longitude=grid_lons,
        method="linear",
        kwargs={"fill_value": "extrapolate"},
    )
    steps_h = (da_32["step"].values / np.timedelta64(1, "h")).astype(int)
    cum = np.maximum(0.0, np.nan_to_num(da_32.values, nan=0.0)).astype(np.float32)  # (S, 32, 32)

    now_utc = datetime.now(UTC)
    elapsed_h = max(0.0, (now_utc - run_utc).total_seconds() / 3600.0)

    def _interp_cum(target_h: float) -> np.ndarray:
        if target_h <= 0.0:
            return np.zeros((GRID_H, GRID_W), dtype=np.float32)
        if target_h >= float(steps_h[-1]):
            return cum[-1]
        if target_h <= float(steps_h[0]):
            w = target_h / max(float(steps_h[0]), 1e-6)
            return cum[0] * w
        idx = int(np.searchsorted(steps_h, target_h))
        h0, h1 = float(steps_h[idx - 1]), float(steps_h[idx])
        w = (target_h - h0) / max(h1 - h0, 1e-6)
        return cum[idx - 1] * (1.0 - w) + cum[idx] * w

    # Incremental rainfall over [now-3h..now] and [now..now+6h] converted to mm/h
    rate_prev3h = np.maximum(0.0, _interp_cum(elapsed_h) - _interp_cum(max(0.0, elapsed_h - 3.0))) / 3.0
    rate_next3h = np.maximum(0.0, _interp_cum(elapsed_h + 3.0) - _interp_cum(elapsed_h)) / 3.0
    rate_next6h = np.maximum(0.0, _interp_cum(elapsed_h + 6.0) - _interp_cum(elapsed_h)) / 6.0

    # Day 1..3 windows starting from now_utc
    days = []
    for d in range(3):
        h_a = elapsed_h + 24.0 * d
        h_b = elapsed_h + 24.0 * (d + 1)
        days.append(np.maximum(0.0, _interp_cum(h_b) - _interp_cum(h_a)))

    return {
        "rate_prev3h": rate_prev3h.astype(np.float32),
        "rate_next3h": rate_next3h.astype(np.float32),
        "rate_next6h": rate_next6h.astype(np.float32),
        "days": np.stack(days, axis=0).astype(np.float32),  # (3, 32, 32)
    }


_ECMWF_BG_LOCK = __import__("threading").Lock()


def _bg_refresh_ecmwf(out_dir: Path, days: int):
    if not _ECMWF_BG_LOCK.acquire(blocking=False):
        return
    try:
        ensure_ecmwf_tn_data(force_refresh=True, out_dir=out_dir, days=days)
    except Exception:
        pass
    finally:
        _ECMWF_BG_LOCK.release()


def ensure_ecmwf_tn_data(
    force_refresh: bool = False,
    out_dir: Path = DEFAULT_OUT_DIR,
    days: int = 3,
) -> dict:
    """
    Download latest ECMWF IFS & AIFS-Single GRIB2 files via ecmwf-opendata,
    crop to Tamil Nadu & Puducherry, export 32x32 tensor `.npz` + `.json`.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "ecmwf_tn_latest.json"
    npz_path = out_dir / "ecmwf_tn_latest.npz"

    if not force_refresh and json_path.exists() and npz_path.exists():
        age_s = datetime.now(UTC).timestamp() - json_path.stat().st_mtime
        if age_s >= 21600:  # >6h stale: refresh asynchronously without blocking HTTP request
            __import__("threading").Thread(target=_bg_refresh_ecmwf, args=(out_dir, days), daemon=True).start()
        return json.loads(json_path.read_text(encoding="utf-8"))

    grid_lats = np.linspace(TN_BBOX["lat_min"], TN_BBOX["lat_max"], GRID_H)
    grid_lons = np.linspace(TN_BBOX["lon_min"], TN_BBOX["lon_max"], GRID_W)

    downloaded: Dict[str, Tuple[Path, datetime]] = {}
    for m in ("ifs", "aifs"):
        res = download_latest_model_tp(m, days=days, out_dir=out_dir, force_refresh=force_refresh)
        if res is not None:
            downloaded[m] = res

    if not downloaded:
        raise RuntimeError("No ECMWF IFS or AIFS-Single GRIB2 files could be downloaded or loaded from cache.")

    parsed: Dict[str, Dict[str, np.ndarray]] = {}
    meta_models: Dict[str, dict] = {}
    for m, (gpath, run_utc) in downloaded.items():
        da_mm, units, scale = _open_crop_tp(gpath, run_utc)
        parsed[m] = _step_window_rate_and_days(da_mm, run_utc, grid_lats, grid_lons)
        meta_models[m] = {
            "model_id": ECMWF_MODELS[m],
            "file": gpath.name,
            "run_utc": run_utc.strftime("%Y-%m-%d %H:%M UTC"),
            "run_ist": run_utc.astimezone(IST).strftime("%d %b %Y, %H:%M IST"),
            "units": units,
            "scale_applied": scale,
            "max_next6h_mmph": round(float(parsed[m]["rate_next6h"].max()), 3),
            "max_day1_mm": round(float(parsed[m]["days"][0].max()), 2),
        }

    ifs_data = parsed.get("ifs") or parsed["aifs"]
    aifs_data = parsed.get("aifs") or parsed["ifs"]

    np.savez_compressed(
        npz_path,
        lats=grid_lats.astype(np.float32),
        lons=grid_lons.astype(np.float32),
        ifs_rate_prev3h=ifs_data["rate_prev3h"],
        ifs_rate_next3h=ifs_data["rate_next3h"],
        ifs_rate_next6h=ifs_data["rate_next6h"],
        aifs_rate_prev3h=aifs_data["rate_prev3h"],
        aifs_rate_next3h=aifs_data["rate_next3h"],
        aifs_rate_next6h=aifs_data["rate_next6h"],
        ifs_days=ifs_data["days"],
        aifs_days=aifs_data["days"],
    )

    # Compute per-district accumulations strictly for ECMWF IFS + AIFS
    districts_by_day: Dict[str, list] = {}
    for day_idx in range(3):
        rows = []
        for cid, (cname, clat, clon, cregion) in TN_CITIES.items():
            iy = int(np.clip(round((clat - TN_BBOX["lat_min"]) / (TN_BBOX["lat_max"] - TN_BBOX["lat_min"]) * (GRID_H - 1)), 0, GRID_H - 1))
            ix = int(np.clip(round((clon - TN_BBOX["lon_min"]) / (TN_BBOX["lon_max"] - TN_BBOX["lon_min"]) * (GRID_W - 1)), 0, GRID_W - 1))
            ifs_mm = round(float(ifs_data["days"][day_idx, iy, ix]), 1)
            aifs_mm = round(float(aifs_data["days"][day_idx, iy, ix]), 1)
            blend_mm = round(0.5 * ifs_mm + 0.5 * aifs_mm, 1)
            rows.append({
                "id": cid,
                "name": cname,
                "region": cregion,
                "lat": clat,
                "lon": clon,
                "ifs_mm": ifs_mm,
                "aifs_mm": aifs_mm,
                "ifs_aifs_blend_mm": blend_mm,
                "next6h_ifs_mmph": round(float(ifs_data["rate_next6h"][iy, ix]), 2),
                "next6h_aifs_mmph": round(float(aifs_data["rate_next6h"][iy, ix]), 2),
            })
        districts_by_day[str(day_idx + 1)] = rows

    summary = {
        "status": "ok",
        "generated_at_utc": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "generated_at_ist": datetime.now(IST).strftime("%d %b %Y, %H:%M IST"),
        "domain": "Tamil Nadu & Puducherry (7.8N-13.8N, 76.0E-80.5E)",
        "grid_shape": [GRID_H, GRID_W],
        "models": meta_models,
        "districts_by_day": districts_by_day,
    }
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description="Download & process ECMWF Open Data (IFS + AIFS-Single) for TN & Puducherry")
    parser.add_argument("--days", type=int, default=3)
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--force", action="store_true", help="Force re-download from ECMWF Open Data portal")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    summary = ensure_ecmwf_tn_data(force_refresh=args.force, out_dir=out_dir, days=args.days)
    print(f"\n=== ECMWF Open Data Sync Complete ({summary['generated_at_ist']}) ===")
    for m, info in summary["models"].items():
        print(
            f"  {m.upper():4s} ({info['model_id']}): run={info['run_utc']} | "
            f"units={info['units']} (x{info['scale_applied']}) | max_next6h={info['max_next6h_mmph']} mm/h | max_24h={info['max_day1_mm']} mm"
        )
    print(f"Exported 32x32 tensors to {out_dir / 'ecmwf_tn_latest.npz'} and {out_dir / 'ecmwf_tn_latest.json'}")


if __name__ == "__main__":
    main()
