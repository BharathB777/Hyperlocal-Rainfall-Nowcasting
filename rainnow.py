#!/usr/bin/env python3
"""
rainnow.py - Tamil Nadu + Puducherry Multi-Source Rainfall Intelligence
=======================================================================
Part A  daily    : 24 h rainfall from ECMWF GRIB (IFS + AIFS), optionally blended with
                   NOAA GFS, DWD ICON, ECCC GEM and Google DeepMind GraphCast.
Part B  nowcast  : 0-3 h radar nowcast from IMD Chennai (Pallikaranai + Sriharikota),
                   Karaikal, Kochi, and Thiruvananthapuram DWR imagery
                   (optical-flow motion + ensemble extrapolation + TransAtU-Net / LSTMAtU-Net).
Part C  pincode  : type a TN / Puducherry pincode -> plain-language rain outlook.
Part D  evaluate : hindcast CSI / POD / FAR / HSS verification against persistence.
Extras  radar-collect (archive radar frames), serve (FastAPI), selftest (offline demo).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import math
import os
import re
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from PIL import ImageFile

ImageFile.LOAD_TRUNCATED_IMAGES = True

log = logging.getLogger("rainnow")
UTC = timezone.utc
IST = timezone(timedelta(hours=5, minutes=30))

# =============================================================================
# 0. CONFIGURATION  (override any of it with --config rainnow_config.json)
# =============================================================================
HOME = Path(os.environ.get("RAINNOW_HOME", "./rainnow_data"))
BBOX = dict(lat0=7.8, lat1=13.8, lon0=76.0, lon1=80.5)       # Tamil Nadu + Puducherry (+ margin)
NWP_STEP = 0.1                                                # deg, common grid for NWP blend
RADAR_STEP = 0.02                                             # deg (~2.2 km), radar composite grid
USER_AGENT = "hyperlocal-nowcast-fyp/1.0 (balabharth7@gmail.com)"

IMD_BINS = [0.1, 2.5, 15.6, 64.5, 115.6, 204.5]               # mm/24h IMD categories
IMD_NAMES = ["No rain", "Very light", "Light", "Moderate", "Heavy", "Very heavy", "Extremely heavy"]
WET_MM = 2.5                                                  # "rainy day" threshold for agreement

MODELS = {
    "ifs":       dict(kind="ecmwf", src="ifs",              label="ECMWF IFS"),
    "aifs":      dict(kind="ecmwf", src="aifs-single",      label="ECMWF AIFS (AI)"),
    "gfs":       dict(kind="om",    src="gfs_seamless",     label="NOAA GFS"),
    "icon":      dict(kind="om",    src="icon_global",      label="DWD ICON"),
    "gem":       dict(kind="om",    src="gem_global",       label="ECCC GEM"),
    "graphcast": dict(kind="om",    src="gfs_graphcast025", label="DeepMind GraphCast"),
}
DEFAULT_WEIGHTS = dict(ifs=0.30, aifs=0.30, gfs=0.10, icon=0.10, gem=0.10, graphcast=0.10)

OM_URL = "https://api.open-meteo.com/v1/forecast"

# Calibrated IMD Color Palettes (extracted directly from live IMD MAXZ/MAX(Z) GIF colorbars)
# Avoids pure white (255,255,255) and terrain greens so map borders/land never create false echoes.
PAL_IMD_MAXZ = [
    (20, (25, 10, 160)),     # deep indigo/violet
    (25, (0, 50, 220)),      # deep blue
    (30, (0, 125, 240)),     # royal blue
    (35, (40, 195, 252)),    # sky cyan
    (40, (255, 238, 130)),   # pale yellow (40 dBZ band)
    (45, (255, 195, 0)),     # gold yellow
    (50, (254, 135, 0)),     # orange
    (55, (254, 45, 0)),      # bright red
    (60, (205, 0, 20)),      # dark crimson
]

PAL_IMD_TVM = [
    (12, (0, 120, 254)),
    (16, (25, 162, 254)),
    (20, (82, 208, 254)),
    (24, (134, 240, 254)),
    (34, (254, 247, 192)),
    (38, (254, 229, 0)),
    (42, (254, 188, 0)),
    (46, (254, 114, 0)),
    (50, (254, 62, 0)),
    (54, (199, 0, 0)),
    (58, (199, 0, 78)),
]


@dataclass
class Radar:
    id: str
    name: str
    lat: float
    lon: float
    range_km: float = 250.0
    url: str = ""
    cx: float | None = None
    cy: float | None = None
    radius_px: float | None = None
    palette: list = field(default_factory=lambda: PAL_IMD_MAXZ)
    palette_tol: int = 4
    mask_within_km: float = 0.0
    min_lon: float = -180.0
    eff_range_km: float | None = None
    plot_bbox: tuple[int, int, int, int] | None = None  # x0, y0, x1, y1
    despeckle_min_px: int = 4
    strong_core_k: int = 2


MAX_PLAUSIBLE_SPEED_KMH = 60.0


# Verified live IMD radar endpoints & calibrated geometry across TN, Puducherry, Kerala & Bay of Bengal
RADARS = {
    "kkl": Radar(
        "kkl", "Karaikal S-band DWR", 10.92, 79.83, range_km=250.0, eff_range_km=245.0,
        url="https://mausam.imd.gov.in/Radar/caz_kkl.gif",
        cx=260.0, cy=460.0, radius_px=260.0, palette=PAL_IMD_MAXZ, palette_tol=4,
        despeckle_min_px=4, strong_core_k=2,
    ),
    "kkl_ext": Radar(
        "kkl_ext", "Karaikal Extended 500km S-DWR", 10.92, 79.83, range_km=500.0, eff_range_km=495.0,
        url="https://mausam.imd.gov.in/Radar/ppz_kkl.gif",
        cx=360.0, cy=360.0, radius_px=359.5, palette=PAL_IMD_MAXZ, palette_tol=4,
        mask_within_km=250.0, min_lon=77.5, despeckle_min_px=4, strong_core_k=2,
    ),
    "shr": Radar(
        "shr", "Sriharikota S-band DWR (North TN / Chennai)", 13.6645, 80.2274, range_km=240.0, eff_range_km=238.0,
        url="https://mausam.imd.gov.in/Radar/caz_shr.gif",
        cx=956.0, cy=1528.0, radius_px=900.0, palette=PAL_IMD_MAXZ, palette_tol=4,
        despeckle_min_px=4, strong_core_k=2,
    ),
    "plk": Radar(
        "plk", "Chennai Pallikaranai X-DWR", 12.9451, 80.2115, range_km=85.0, eff_range_km=84.0,
        url="https://mausam.imd.gov.in/Radar/caz_plk.gif",
        cx=930.0, cy=1529.0, radius_px=900.0, palette=PAL_IMD_MAXZ, palette_tol=4,
        despeckle_min_px=4, strong_core_k=2,
    ),
    "koc": Radar(
        "koc", "Kochi S-band DWR (West TN / Coimbatore)", 9.926, 76.262, range_km=250.0, eff_range_km=240.0,
        url="https://mausam.imd.gov.in/Radar/caz_koc.gif",
        cx=401.0, cy=603.0, radius_px=300.0, palette=PAL_IMD_MAXZ, palette_tol=4,
        despeckle_min_px=4, strong_core_k=2,
    ),
    "tvm": Radar(
        "tvm", "Thiruvananthapuram C-band DWR (South TN)", 8.5374, 76.8657, range_km=240.0, eff_range_km=125.0,
        url="https://mausam.imd.gov.in/Radar/ppi_tvm.gif",
        cx=369.0, cy=371.0, radius_px=326.0, palette=PAL_IMD_TVM, palette_tol=4,
        plot_bbox=(0, 41, 738, 700), despeckle_min_px=6, strong_core_k=2,
    ),
}

PALETTE = PAL_IMD_MAXZ
PALETTE_TOL = 4
RAIN_DBZ = 20.0           # "rain" threshold (~0.65 mm/h with a=200,b=1.6)
ZR_A, ZR_B = 200.0, 1.6   # Z = a R^b (Marshall-Palmer)
LEADS = list(range(0, 181, 10))   # minutes ahead
CELL_DBZ = 35.0

DISTRICTS = {
    "Ariyalur": (11.14, 79.08), "Chengalpattu": (12.69, 79.98), "Chennai": (13.08, 80.27),
    "Coimbatore": (11.02, 76.96), "Cuddalore": (11.75, 79.77), "Dharmapuri": (12.13, 78.16),
    "Dindigul": (10.36, 77.98), "Erode": (11.34, 77.72), "Kallakurichi": (11.74, 78.96),
    "Kanchipuram": (12.83, 79.70), "Kanyakumari": (8.18, 77.43), "Karur": (10.96, 78.08),
    "Krishnagiri": (12.52, 78.21), "Madurai": (9.93, 78.12), "Mayiladuthurai": (11.10, 79.65),
    "Nagapattinam": (10.77, 79.84), "Namakkal": (11.22, 78.17), "Nilgiris": (11.41, 76.69),
    "Perambalur": (11.23, 78.88), "Pudukkottai": (10.38, 78.82), "Ramanathapuram": (9.37, 78.83),
    "Ranipet": (12.93, 79.33), "Salem": (11.66, 78.15), "Sivaganga": (9.85, 78.48),
    "Tenkasi": (8.96, 77.31), "Thanjavur": (10.79, 79.14), "Theni": (10.01, 77.48),
    "Thoothukudi": (8.76, 78.13), "Tiruchirappalli": (10.79, 78.70), "Tirunelveli": (8.71, 77.76),
    "Tirupathur": (12.50, 78.57), "Tiruppur": (11.11, 77.34), "Tiruvallur": (13.14, 79.91),
    "Tiruvannamalai": (12.23, 79.07), "Tiruvarur": (10.77, 79.64), "Vellore": (12.92, 79.13),
    "Viluppuram": (11.94, 79.49), "Virudhunagar": (9.59, 77.96),
    "Puducherry": (11.93, 79.83), "Karaikal": (10.92, 79.84),
}
PINCODE_SEED = {
    "600001": (13.09553, 80.28003, "Mint Building", "Chennai"),
    "605001": (11.8768, 79.8107, "Pondicherry H.O", "Puducherry"),
    "609602": (10.9174, 79.8258, "Dharmapuram", "Karaikal"),
    "625001": (9.9919, 78.1647, "Madurai Palace", "Madurai"),
    "641001": (10.92322, 76.9686, "Coimbatore Fort", "Coimbatore"),
    "620001": (10.8889, 78.5704, "Bheemanagar", "Tiruchirappalli"),
    "607001": (11.75793, 79.76548, "Manjakkuppam", "Cuddalore"),
    "632001": (12.7779, 79.1353, "Vellore H.O", "Vellore"),
}


def load_config(path: str | None):
    global BBOX, PALETTE, RAIN_DBZ, ZR_A, ZR_B, DEFAULT_WEIGHTS
    if not path:
        return
    cfg = json.loads(Path(path).read_text())
    BBOX.update(cfg.get("bbox", {}))
    if "palette" in cfg:
        PALETTE = [(float(d), tuple(c)) for d, c in cfg["palette"]]
    for rid, over in cfg.get("radars", {}).items():
        if rid in RADARS:
            for k, v in over.items():
                setattr(RADARS[rid], k, v)
        else:
            RADARS[rid] = Radar(id=rid, **over)
    RAIN_DBZ = cfg.get("rain_dbz", RAIN_DBZ)
    ZR_A, ZR_B = cfg.get("zr_a", ZR_A), cfg.get("zr_b", ZR_B)
    DEFAULT_WEIGHTS.update(cfg.get("weights", {}))


# =============================================================================
# 1. COMMON GRID HELPERS
# =============================================================================
@dataclass
class Grid:
    lat: np.ndarray
    lon: np.ndarray

    @classmethod
    def make(cls, step):
        return cls(np.round(np.arange(BBOX["lat0"], BBOX["lat1"] + 1e-6, step), 4),
                   np.round(np.arange(BBOX["lon0"], BBOX["lon1"] + 1e-6, step), 4))

    @property
    def LAT(self):
        return np.meshgrid(self.lat, self.lon, indexing="ij")[0]

    @property
    def LON(self):
        return np.meshgrid(self.lat, self.lon, indexing="ij")[1]

    @property
    def shape(self):
        return len(self.lat), len(self.lon)

    @property
    def km_per_px(self):
        s = float(self.lat[1] - self.lat[0])
        return s * 110.57, s * 111.32 * math.cos(math.radians(float(self.lat.mean())))

    def index(self, lat, lon):
        return (int(np.clip(round((lat - self.lat[0]) / (self.lat[1] - self.lat[0])), 0, len(self.lat) - 1)),
                int(np.clip(round((lon - self.lon[0]) / (self.lon[1] - self.lon[0])), 0, len(self.lon) - 1)))


def regrid(arr, lat, lon, grid: Grid):
    from scipy.interpolate import RegularGridInterpolator
    f = RegularGridInterpolator((lat, lon), arr, bounds_error=False, fill_value=None)
    pts = np.stack([grid.LAT, grid.LON], -1)
    return f(pts).astype(np.float32)


def sample(arr, grid: Grid, lat, lon):
    from scipy.interpolate import RegularGridInterpolator
    return float(RegularGridInterpolator((grid.lat, grid.lon), arr, bounds_error=False, fill_value=None)([[lat, lon]])[0])


def imd_category(mm):
    return IMD_NAMES[int(np.searchsorted(IMD_BINS, mm, side="right"))]


# =============================================================================
# 2. PART A - 24 h RAINFALL  (ECMWF GRIB + Open-Meteo multi-model blend)
# =============================================================================
class CumField:
    """Cumulative precipitation (mm) of one model vs valid time; windows = difference of two instants."""

    def __init__(self, times, arrays):
        o = np.argsort([t.timestamp() for t in times])
        self.t = np.array([times[i].timestamp() for i in o])
        self.a = np.asarray([arrays[i] for i in o], dtype=np.float32)

    def at(self, when: datetime):
        ts = when.timestamp()
        if ts < self.t[0] - 1 or ts > self.t[-1] + 1:
            return None
        j = int(np.clip(np.searchsorted(self.t, ts), 1, len(self.t) - 1))
        w = float(np.clip((ts - self.t[j - 1]) / (self.t[j] - self.t[j - 1]), 0, 1))
        return self.a[j - 1] * (1 - w) + self.a[j] * w

    def window(self, start, end):
        a, b = self.at(start), self.at(end)
        return None if a is None or b is None else np.clip(b - a, 0, None)


def ecmwf_candidates(days, now=None):
    now = now or datetime.now(UTC)
    cycles = (0, 6, 12, 18) if days <= 3 else (0, 12)
    t = (now - timedelta(hours=7)).replace(minute=0, second=0, microsecond=0)
    out = []
    for back in range(0, 72):
        c = t - timedelta(hours=back)
        if c.hour in cycles and c not in out:
            out.append(c)
        if len(out) >= 6:
            break
    return out


def download_ecmwf(model_key, run: datetime, days, outdir: Path) -> Path | None:
    """Download ONLY total precipitation (tp), 6-hourly steps, for one model run."""
    from ecmwf.opendata import Client
    outdir.mkdir(parents=True, exist_ok=True)
    target = outdir / f"{model_key}_{run:%Y%m%d%H}_tp.grib2"
    if target.exists() and target.stat().st_size > 10_000:
        return target
    client = Client(source="ecmwf", model=MODELS[model_key]["src"])
    steps = list(range(6, 24 * days + 7, 6))
    try:
        client.retrieve(date=run.strftime("%Y%m%d"), time=run.hour, stream="oper", type="fc",
                        step=steps, param="tp", target=str(target))
        return target
    except Exception as e:
        log.info("  %s %s not available (%s)", model_key, run.strftime("%Y-%m-%d %Hz"), str(e)[:90])
        target.unlink(missing_ok=True)
        return None


def read_ecmwf_grib(path: Path, run: datetime, grid: Grid) -> CumField:
    import xarray as xr
    ds = xr.open_dataset(path, engine="cfgrib",
                         backend_kwargs=dict(filter_by_keys={"shortName": "tp"}, indexpath=""))
    da = ds["tp"]
    if "step" not in da.dims:
        da = da.expand_dims("step")
    da = da.sortby("latitude").sel(latitude=slice(BBOX["lat0"] - .5, BBOX["lat1"] + .5),
                                   longitude=slice(BBOX["lon0"] - .5, BBOX["lon1"] + .5))
    # Crucial unit check: IFS stores `tp` in meters ("m"), AIFS-Single stores `tp` in "kg m**-2" (mm)
    units = str(da.attrs.get("units") or da.attrs.get("GRIB_units") or "m").strip().lower()
    scale = 1000.0 if units == "m" else 1.0
    hours = (da["step"].values / np.timedelta64(1, "h")).astype(float)
    lat, lon = da["latitude"].values, da["longitude"].values
    times, arrs = [run], [np.zeros(grid.shape, np.float32)]
    for i, h in enumerate(hours):
        times.append(run + timedelta(hours=float(h)))
        arrs.append(regrid(da.isel(step=i).values * scale, lat, lon, grid))
    return CumField(times, arrs)


def fetch_openmeteo_model(model_key, grid: Grid, past_days=2, forecast_days=5) -> CumField | None:
    import requests
    om = MODELS[model_key]["src"]
    lats, lons = np.arange(7.5, 14.01, 0.5), np.arange(75.5, 81.01, 0.5)
    pts = [(la, lo) for la in lats for lo in lons]
    series, tstamps = {}, None
    for i in range(0, len(pts), 50):
        chunk = pts[i:i + 50]
        params = dict(latitude=",".join(f"{p[0]:.2f}" for p in chunk), longitude=",".join(f"{p[1]:.2f}" for p in chunk),
                      hourly="precipitation", models=om, past_days=past_days, forecast_days=forecast_days,
                      timeformat="unixtime", timezone="UTC")
        for attempt in range(4):
            r = requests.get(OM_URL, params=params, timeout=60, headers={"User-Agent": USER_AGENT})
            if r.status_code == 429:
                time.sleep(5 * (attempt + 1))
                continue
            break
        if r.status_code != 200:
            log.warning("  %s: Open-Meteo HTTP %s %s", model_key, r.status_code, r.text[:100])
            return None
        data = r.json()
        data = data if isinstance(data, list) else [data]
        for p, loc in zip(chunk, data):
            h = loc["hourly"]
            key = "precipitation" if "precipitation" in h else f"precipitation_{om}"
            series[p] = np.array([np.nan if v is None else v for v in h[key]], dtype=np.float32)
            tstamps = h["time"]
        time.sleep(0.3)
    cube = np.stack([np.stack([series[(la, lo)] for lo in lons], -1) for la in lats], -2)
    good = ~np.isnan(cube).all(axis=(1, 2))
    if not good.any():
        return None
    last = int(np.where(good)[0].max()) + 1
    cube, tstamps = np.nan_to_num(cube[:last]), tstamps[:last]
    cum = np.cumsum(cube, axis=0)
    times = [datetime.fromtimestamp(tstamps[0] - 3600, UTC)] + [datetime.fromtimestamp(t, UTC) for t in tstamps]
    arrs = [np.zeros(grid.shape, np.float32)] + [regrid(c, lats, lons, grid) for c in cum]
    return CumField(times, arrs)


def make_windows(ref_run: datetime, ndays, offset_h):
    s = ref_run.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(hours=offset_h)
    while s < ref_run:
        s += timedelta(days=1)
    return [(s + timedelta(days=k), s + timedelta(days=k + 1)) for k in range(ndays)]


def blend(fields: dict, weights: dict, windows):
    out = []
    for (s, e) in windows:
        arrs = {m: f.window(s, e) for m, f in fields.items()}
        arrs = {m: a for m, a in arrs.items() if a is not None}
        if not arrs:
            continue
        w = np.array([weights.get(m, 0.0) for m in arrs], dtype=np.float32)
        w = w / w.sum() if w.sum() > 0 else np.full(len(arrs), 1 / len(arrs), np.float32)
        stack = np.stack(list(arrs.values()))
        mean = np.tensordot(w, stack, axes=1)
        spread = np.sqrt(np.tensordot(w, (stack - mean) ** 2, axes=1))
        pwet = np.tensordot(w, (stack >= WET_MM).astype(np.float32), axes=1)
        out.append(dict(start=s, end=e, mean=mean, spread=spread, pwet=pwet, models=list(arrs),
                        weights=dict(zip(arrs, map(float, w))), members=arrs))
    return out


def plot_daily(win, grid: Grid, path: Path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap
    cols = ["#ffffff", "#c8f0ff", "#7fd3ff", "#3c9bff", "#2ecc71", "#f1c40f", "#e67e22", "#c0392b", "#7d1f6e"]
    norm = BoundaryNorm([0, 0.1, 2.5, 15.6, 35.5, 64.5, 115.6, 204.5, 300, 1e4][:len(cols) + 1], len(cols))
    fig, ax = plt.subplots(figsize=(7.5, 8))
    m = ax.pcolormesh(grid.lon, grid.lat, win["mean"], cmap=ListedColormap(cols), norm=norm, shading="auto")
    ax.set_aspect(1 / math.cos(math.radians(11)))
    for name in ("Chennai", "Puducherry", "Karaikal", "Madurai", "Coimbatore", "Tiruchirappalli", "Tirunelveli"):
        la, lo = DISTRICTS[name]
        ax.plot(lo, la, "k.", ms=4)
        ax.text(lo + .05, la + .03, f"{name}\n{sample(win['mean'], grid, la, lo):.0f} mm", fontsize=7)
    names = ", ".join(f"{k} {v:.0%}" for k, v in win["weights"].items())
    ax.set_title(f"24 h rainfall (mm) ending {win['end'].astimezone(IST):%d %b %H:%M} IST\nblend: {names}", fontsize=9)
    fig.colorbar(m, ax=ax, shrink=.7, label="mm / 24 h (IMD classes)")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def cmd_daily(a):
    import xarray as xr
    keys = list(MODELS) if a.models == "all" else [k.strip() for k in a.models.split(",")]
    weights = dict(DEFAULT_WEIGHTS)
    if a.weights:
        weights = {kv.split("=")[0]: float(kv.split("=")[1]) for kv in a.weights.split(",")}
    grid, raw, out = Grid.make(NWP_STEP), HOME / "grib", HOME / "daily"
    out.mkdir(parents=True, exist_ok=True)
    fields, run_used = {}, None
    ecm = [k for k in keys if MODELS[k]["kind"] == "ecmwf"]
    runs = [datetime.strptime(a.run, "%Y%m%d%H").replace(tzinfo=UTC)] if a.run else ecmwf_candidates(a.days)
    for run in runs:
        got = {k: download_ecmwf(k, run, a.days, raw) for k in ecm}
        if all(got.values()) or (a.allow_partial and any(got.values())):
            for k, p in got.items():
                if p:
                    fields[k] = read_ecmwf_grib(p, run, grid)
            run_used = run
            break
    if ecm and not fields:
        sys.exit("No ECMWF open-data run found. Check internet / try --run YYYYMMDDHH.")
    run_used = run_used or datetime.now(UTC)
    log.info("ECMWF run used: %s", run_used)
    for k in keys:
        if MODELS[k]["kind"] == "om":
            log.info("Fetching %s ...", MODELS[k]["label"])
            f = fetch_openmeteo_model(k, grid, forecast_days=a.days + 2)
            if f is not None:
                fields[k] = f
    windows = make_windows(run_used, a.days, a.offset_h)
    wins = blend(fields, weights, windows)
    if not wins:
        sys.exit("No complete 24 h window - try --days 4 or an earlier --run.")
    ds = xr.Dataset(
        {"precip_mm": (("win", "lat", "lon"), np.stack([w["mean"] for w in wins])),
         "spread_mm": (("win", "lat", "lon"), np.stack([w["spread"] for w in wins])),
         "p_wet": (("win", "lat", "lon"), np.stack([w["pwet"] for w in wins]))},
        coords={"win": np.arange(len(wins)), "lat": grid.lat, "lon": grid.lon,
                "win_start": ("win", [w["start"].isoformat() for w in wins]),
                "win_end": ("win", [w["end"].isoformat() for w in wins])},
        attrs={"run": run_used.isoformat(), "models": ",".join(fields), "weights": json.dumps(wins[0]["weights"])})
    for m in fields:
        ds[f"precip_{m}"] = (("win", "lat", "lon"), np.stack([w["members"].get(m, np.full(grid.shape, np.nan, np.float32)) for w in wins]))
    tag = f"{run_used:%Y%m%d%H}"
    ds.to_netcdf(out / f"blend_{tag}.nc")
    ds.to_netcdf(out / "latest_blend.nc")
    with open(out / f"districts_{tag}.csv", "w", newline="") as fh:
        wr = csv.writer(fh)
        wr.writerow(["window_end_IST", "district", "lat", "lon", "blend_mm", "spread_mm", "p_wet_pct", "category"]
                    + [f"{m}_mm" for m in fields])
        for w in wins:
            for d, (la, lo) in DISTRICTS.items():
                mm = sample(w["mean"], grid, la, lo)
                wr.writerow([f"{w['end'].astimezone(IST):%Y-%m-%d %H:%M}", d, la, lo, f"{mm:.1f}",
                             f"{sample(w['spread'], grid, la, lo):.1f}", f"{100 * sample(w['pwet'], grid, la, lo):.0f}",
                             imd_category(mm)] + [f"{sample(w['members'][m], grid, la, lo):.1f}" if m in w["members"] else "" for m in fields])
    if not a.no_plots:
        for i, w in enumerate(wins):
            plot_daily(w, grid, out / f"rain24h_{tag}_day{i + 1}.png")
    for i, w in enumerate(wins):
        top = sorted(DISTRICTS, key=lambda d: -sample(w["mean"], grid, *DISTRICTS[d]))[:5]
        log.info("Day %d (ends %s IST): wettest -> %s", i + 1, f"{w['end'].astimezone(IST):%d %b %H:%M}",
                 ", ".join(f"{d} {sample(w['mean'], grid, *DISTRICTS[d]):.0f} mm" for d in top))
    log.info("Saved to %s", out)


# =============================================================================
# 3. PART B - RADAR NOWCASTING (IMD Multi-Radar Composite across TN + KL + PY)
# =============================================================================
def frame_dir(rid):
    return HOME / "radar" / rid


def _fetch_one_radar(r: Radar) -> int:
    """Download latest frame of a single radar; return 1 if new frame saved else 0."""
    import requests
    try:
        resp = requests.get(r.url, timeout=15, headers={"User-Agent": USER_AGENT, "Referer": "https://mausam.imd.gov.in/"})
        resp.raise_for_status()
        if not resp.content[:4] in (b"GIF8", b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1"):
            raise ValueError("response is not an image (wrong URL?)")
    except Exception as e:
        log.warning("radar %s: %s", r.id, e)
        return 0
    d = frame_dir(r.id)
    d.mkdir(parents=True, exist_ok=True)
    digest = hashlib.md5(resp.content).hexdigest()
    marker = d / ".last_md5"
    if marker.exists() and marker.read_text() == digest:
        return 0
    marker.write_text(digest)
    ext = ".gif" if resp.content[:3] == b"GIF" else ".png"
    (d / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}{ext}").write_bytes(resp.content)
    log.info("radar %s: new frame saved (%d bytes)", r.id, len(resp.content))
    return 1


def fetch_radar_once() -> int:
    """Download latest frames from all radars in parallel; skip duplicates & non-images."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(RADARS)) as ex:
        return sum(ex.map(_fetch_one_radar, RADARS.values()))


def cmd_radar_collect(a):
    keep = timedelta(hours=a.keep_hours)
    while True:
        fetch_radar_once()
        for r in RADARS.values():
            for p in frame_dir(r.id).glob("*Z.*"):
                if datetime.now(UTC) - parse_ts(p) > keep:
                    p.unlink()
        if a.once:
            return
        time.sleep(a.interval)


def parse_ts(p: Path) -> datetime:
    return datetime.strptime(p.stem[:15], "%Y%m%dT%H%M%S").replace(tzinfo=UTC)


def image_to_dbz(img, radar: Radar) -> np.ndarray:
    """Map calibrated IMD radar-picture colours to dBZ. Outside the radar circle = NaN."""
    rgb = np.asarray(img.convert("RGB"), dtype=np.int32)
    h, w, _ = rgb.shape
    cx = radar.cx if radar.cx is not None else w / 2
    cy = radar.cy if radar.cy is not None else h / 2
    rad = radar.radius_px or 0.48 * min(w, h)
    pal = radar.palette or PALETTE
    tol = radar.palette_tol or PALETTE_TOL
    best = np.full((h, w), 1 << 30, np.int32)
    val = np.zeros((h, w), np.float32)
    for dbz, col in pal:
        d = ((rgb - np.array(col, np.int32)) ** 2).sum(-1)
        m = d < best
        best[m], val[m] = d[m], dbz
    val[best > tol ** 2] = 0.0
    yy, xx = np.mgrid[0:h, 0:w]
    val[np.hypot(xx - cx, yy - cy) > rad] = np.nan
    return val


_COORD_CACHE = {}


def radar_to_grid(dbz_img, radar: Radar, grid: Grid):
    from scipy.ndimage import map_coordinates
    h, w = dbz_img.shape
    cx = radar.cx if radar.cx is not None else w / 2
    cy = radar.cy if radar.cy is not None else h / 2
    rad = radar.radius_px or 0.48 * min(w, h)
    key = (radar.id, h, w, cx, cy, rad, radar.mask_within_km, radar.min_lon, grid.shape)
    if key not in _COORD_CACHE:
        LAT, LON = grid.LAT, grid.LON
        dy = (LAT - radar.lat) * 110.57
        dx = (LON - radar.lon) * 111.32 * np.cos(np.radians((LAT + radar.lat) / 2))
        dist = np.hypot(dx, dy)
        inside = (dist <= radar.range_km) & (dist >= radar.mask_within_km) & (LON >= radar.min_lon)
        _COORD_CACHE[key] = (cy - dy / radar.range_km * rad, cx + dx / radar.range_km * rad, inside)
    py, px, inside = _COORD_CACHE[key]
    out = map_coordinates(np.nan_to_num(dbz_img, nan=0.0), [py, px], order=0, mode="constant", cval=0.0)
    return np.where(inside, out, np.nan).astype(np.float32)


def _radial_spoke_mask_grid(val: np.ndarray, radar: Radar, grid: Grid, min_km: float = 48.0, gap_km: float = 16.0) -> np.ndarray:
    """Detect thin transmitter-interference radial wedges on grid without touching wide storm bands."""
    ys, xs = np.where(val >= 20.0)
    out = np.zeros(val.shape, dtype=bool)
    if len(xs) < 8:
        return out
    dy = (grid.lat[ys] - radar.lat) * 110.57
    dx = (grid.lon[xs] - radar.lon) * 111.32 * math.cos(math.radians(radar.lat))
    r = np.hypot(dx, dy)
    th = np.degrees(np.arctan2(dx, dy)) % 360.0
    az_bin = 1.0
    nT = 360
    tb = (th / az_bin).astype(int) % nT
    rb = (r / 2.5).astype(int)
    M = np.zeros((nT, int(rb.max()) + 2), dtype=bool)
    M[tb, rb] = True
    S = np.zeros_like(M)
    gap = int(gap_km / 2.5)
    minb = max(4, int(min_km / 2.5))
    flank = (-4, -3, 3, 4)
    for t in range(nT):
        idx = np.flatnonzero(M[t])
        if idx.size < minb:
            continue
        start = prev = idx[0]
        for i in list(idx[1:]) + [None]:
            if i is None or i - prev > gap:
                if prev - start + 1 >= minb:
                    flank_hits = sum(M[(t + dt) % nT, start:prev + 1].any() for dt in flank)
                    if flank_hits <= 1:
                        for dt in (-1, 0, 1):
                            S[(t + dt) % nT, start:prev + 1] = True
                if i is not None:
                    start = i
            prev = i
    bad = S[tb, rb]
    if bad.any():
        out[ys[bad], xs[bad]] = True
    return out


def radar_image_to_grid_dbz(img, radar: Radar, grid: Grid) -> np.ndarray:
    """Multi-stage clutter-resistant LUT projection onto geographic grid."""
    from scipy import ndimage as ndi
    rgb_full = np.asarray(img.convert("RGB"), dtype=np.int32)
    h, w, _ = rgb_full.shape
    cx = radar.cx if radar.cx is not None else w / 2
    cy = radar.cy if radar.cy is not None else h / 2
    rad = radar.radius_px or 0.48 * min(w, h)
    eff_r = radar.eff_range_km if radar.eff_range_km is not None else radar.range_km
    key = (radar.id, h, w, cx, cy, rad, eff_r, radar.mask_within_km, radar.min_lon, radar.plot_bbox, grid.shape)
    if key not in _COORD_CACHE:
        LAT, LON = grid.LAT, grid.LON
        dy = (LAT - radar.lat) * 110.57
        dx = (LON - radar.lon) * 111.32 * np.cos(np.radians((LAT + radar.lat) / 2))
        dist = np.hypot(dx, dy)
        inside = (dist <= eff_r) & (dist >= radar.mask_within_km) & (LON >= radar.min_lon)
        py = cy - dy / radar.range_km * rad
        px = cx + dx / radar.range_km * rad
        if radar.plot_bbox is not None:
            bx0, by0, bx1, by1 = radar.plot_bbox
            inside &= (px >= bx0) & (px < bx1) & (py >= by0) & (py < by1)
        else:
            inside &= (py >= 0) & (py < h) & (px >= 0) & (px < w)
        _COORD_CACHE[key] = (py, px, inside)
    py, px, valid = _COORD_CACHE[key]
    py_i = np.clip(np.rint(py).astype(np.int32), 0, h - 1)
    px_i = np.clip(np.rint(px).astype(np.int32), 0, w - 1)
    rgb = rgb_full[py_i, px_i]
    pal = radar.palette or PALETTE
    tol = radar.palette_tol if radar.palette_tol is not None else PALETTE_TOL
    best = np.full(grid.shape, 1 << 30, np.int32)
    val = np.zeros(grid.shape, np.float32)
    for dbz, col in pal:
        d = ((rgb - np.array(col, np.int32)) ** 2).sum(-1)
        m = d < best
        best[m], val[m] = d[m], dbz
    # Reject basemap fills, gray frame chrome, hill shading & sub-20 dBZ clear-air clutter
    val[best > tol ** 2] = 0.0
    for ex in ((204, 204, 204), (204, 204, 153)):
        ex_d = ((rgb - np.array(ex, np.int32)) ** 2).sum(-1)
        val[ex_d <= 36] = 0.0
    val[val < RAIN_DBZ] = 0.0
    val[~valid] = 0.0

    if not (val >= 20.0).any():
        return np.where(valid, val, np.nan).astype(np.float32)

    # 1. Remove long radial transmitter interference spokes
    spokes = _radial_spoke_mask_grid(val, radar, grid)
    if spokes.any():
        val[spokes] = 0.0

    # 2. Connected-component despeckling (drop isolated 1-3 px AP flecks)
    wet = val >= 20.0
    lab, n = ndi.label(wet, structure=np.ones((3, 3), dtype=np.int32))
    if n > 0:
        sizes = ndi.sum(wet, lab, index=np.arange(1, n + 1))
        small = np.flatnonzero(sizes < radar.despeckle_min_px) + 1
        if len(small):
            val[np.isin(lab, small)] = 0.0

    # 3. Shape verification on strong echoes (>=34 dBZ must anchor a solid k x k core)
    k = max(2, radar.strong_core_k)
    strong = val >= 34.0
    if strong.any():
        solid = ndi.binary_opening(strong, structure=np.ones((k, k), dtype=bool))
        keep = ndi.binary_propagation(solid, structure=np.ones((3, 3), dtype=bool), mask=strong)
        val[strong & ~keep] = 32.0

    return np.where(valid, val, np.nan).astype(np.float32)


_DECODED_FRAME_CACHE: dict[tuple[str, tuple[int, int]], np.ndarray] = {}


def load_composites(grid: Grid, window_min=120, tol_s=420):
    from PIL import Image
    frames = []
    for r in RADARS.values():
        for p in sorted(frame_dir(r.id).glob("*Z.*")):
            frames.append((parse_ts(p), r, p))
    if not frames:
        return []
    frames.sort(key=lambda x: x[0])
    newest = frames[-1][0]
    frames = [f for f in frames if newest - f[0] <= timedelta(minutes=window_min)]
    # Drop individual stale radar feeds older than 60 min from the latest composite window
    stale_cutoff = timedelta(minutes=60)
    frames_fresh = [f for f in frames if (newest - f[0]) <= stale_cutoff]
    if len(frames_fresh) >= 2:
        frames = frames_fresh
    groups, cur = [], [frames[0]]
    for f in frames[1:]:
        if (f[0] - cur[0][0]).total_seconds() <= tol_s:
            cur.append(f)
        else:
            groups.append(cur)
            cur = [f]
    groups.append(cur)
    comps = []
    for g in groups:
        comp = np.full(grid.shape, np.nan, np.float32)
        used = {r.id: p.name for ts, r, p in g}
        for ts, r, p in g:
            if used[r.id] != p.name:
                continue
            try:
                ckey = (str(p), grid.shape)
                dec = _DECODED_FRAME_CACHE.get(ckey)
                if dec is None:
                    dec = radar_image_to_grid_dbz(Image.open(p), r, grid)
                    if len(_DECODED_FRAME_CACHE) > 120:
                        _DECODED_FRAME_CACHE.clear()
                    _DECODED_FRAME_CACHE[ckey] = dec
                comp = np.fmax(comp, dec)
            except Exception as e:
                log.warning("Skipping corrupt frame %s: %s", p.name, e)
        t = datetime.fromtimestamp(np.mean([x[0].timestamp() for x in g]), UTC)
        comps.append((t, comp))
    return comps


def dbz_to_rate(dbz):
    z = 10 ** (np.asarray(dbz, np.float32) / 10)
    r = (z / ZR_A) ** (1 / ZR_B)
    return np.where(dbz >= 10, np.clip(r, 0, 150), 0).astype(np.float32)


def rate_to_dbz(rate):
    r = np.clip(np.asarray(rate, np.float32), 1e-4, 150.0)
    z = ZR_A * (r ** ZR_B)
    dbz = 10.0 * np.log10(z)
    return np.where(rate >= 0.05, np.clip(dbz, 0.0, 65.0), 0.0).astype(np.float32)


def _global_shift(a, b):
    F, G = np.fft.fft2(a), np.fft.fft2(b)
    R = G * np.conj(F)
    r = np.fft.ifft2(R / (np.abs(R) + 1e-9)).real
    iy, ix = np.unravel_index(np.argmax(r), r.shape)
    dy = iy - r.shape[0] if iy > r.shape[0] // 2 else iy
    dx = ix - r.shape[1] if ix > r.shape[1] // 2 else ix
    return float(dy), float(dx)


def estimate_flow(comps, max_kmh, grid: Grid):
    from scipy.ndimage import gaussian_filter
    H, W = comps[0][1].shape
    fy, fx, wsum = np.zeros((H, W)), np.zeros((H, W)), np.zeros((H, W))
    gv, gn = [0.0, 0.0], 0.0
    try:
        import cv2
    except ImportError:
        cv2 = None
    for (t0, a), (t1, b) in zip(comps[:-1], comps[1:]):
        dt = (t1 - t0).total_seconds() / 60
        if dt < 3:
            continue
        a0, b0 = np.nan_to_num(a), np.nan_to_num(b)
        wgt = ((a0 >= 20) | (b0 >= 20)).astype(np.float64)
        if wgt.sum() < 35:
            continue
        sy, sx = _global_shift(a0, b0)
        gv[0] += sy / dt
        gv[1] += sx / dt
        gn += 1
        if cv2 is not None:
            u8 = lambda x: (np.clip(x, 0, 60) / 60 * 255).astype(np.uint8)
            fl = cv2.calcOpticalFlowFarneback(u8(a0), u8(b0), None, 0.5, 3, 21, 3, 5, 1.1, 0)
            fx += fl[..., 0] / dt * wgt
            fy += fl[..., 1] / dt * wgt
        else:
            fx += sx / dt * wgt
            fy += sy / dt * wgt
        wsum += wgt
    if gn == 0:
        return np.zeros((H, W)), np.zeros((H, W)), False
    gy, gx = gv[0] / gn, gv[1] / gn
    if cv2 is not None:
        num_y, num_x = gaussian_filter(fy, 12), gaussian_filter(fx, 12)
        den = gaussian_filter(wsum, 12)
        ly = np.where(den > 1e-3, num_y / np.maximum(den, 1e-6), gy)
        lx = np.where(den > 1e-3, num_x / np.maximum(den, 1e-6), gx)
        vy, vx = 0.5 * ly + 0.5 * gy, 0.5 * lx + 0.5 * gx
    else:
        vy, vx = np.full((H, W), gy), np.full((H, W), gx)
    ky, kx = grid.km_per_px
    spd = np.hypot(vy * ky, vx * kx) * 60
    cap = np.minimum(1, max_kmh / np.maximum(spd, 1e-6))
    return vy * cap, vx * cap, True


def ensemble_nowcast(base, vy, vx, n=16, seed=7):
    from scipy.ndimage import gaussian_filter, map_coordinates
    rng = np.random.default_rng(seed)
    H, W = base.shape
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    prob = np.zeros((len(LEADS), H, W), np.float32)
    rate = np.zeros_like(prob)
    for m in range(n):
        s = 1.0 if m == 0 else 1 + 0.15 * rng.standard_normal()
        th = 0.0 if m == 0 else math.radians(10 * rng.standard_normal())
        c, sn = math.cos(th), math.sin(th)
        mvx, mvy = s * (c * vx - sn * vy), s * (sn * vx + c * vy)
        for li, t in enumerate(LEADS):
            f = map_coordinates(base, [yy - mvy * t, xx - mvx * t], order=1, mode="constant", cval=0.0)
            ex, rr = (f >= RAIN_DBZ).astype(np.float32), dbz_to_rate(f)
            if t > 0:
                sg = 0.6 + 1.2 * t / 60
                ex, rr = gaussian_filter(ex, sg), gaussian_filter(rr, sg)
            prob[li] += ex
            rate[li] += rr
    return prob / n, rate / n


def find_cells(dbz, grid: Grid, min_px=4):
    from scipy import ndimage as ndi
    lab, n = ndi.label(np.nan_to_num(dbz) >= CELL_DBZ)
    ky, kx = grid.km_per_px
    cells = []
    for i in range(1, n + 1):
        m = lab == i
        if m.sum() < min_px:
            continue
        cy, cx = ndi.center_of_mass(np.where(m, np.nan_to_num(dbz), 0))
        cells.append(dict(lat=float(np.interp(cy, np.arange(len(grid.lat)), grid.lat)),
                          lon=float(np.interp(cx, np.arange(len(grid.lon)), grid.lon)),
                          max_dbz=float(np.nanmax(dbz[m])), area_km2=float(m.sum() * ky * kx)))
    return sorted(cells, key=lambda c: -c["max_dbz"])


def compass(deg):
    return ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"][int((deg % 360) / 22.5 + .5) % 16]


def track_cells(prev, now, dt_min, max_km=45):
    used = set()
    for c in now:
        best, bd = None, 1e9
        for j, p in enumerate(prev):
            if j in used:
                continue
            dx = (c["lon"] - p["lon"]) * 111.32 * math.cos(math.radians(c["lat"]))
            dy = (c["lat"] - p["lat"]) * 110.57
            d = math.hypot(dx, dy)
            if d < bd:
                best, bd, bv = j, d, (dx, dy)
        if best is not None and bd <= max_km and dt_min >= 3.0:
            used.add(best)
            dx, dy = bv
            cand_spd = round(bd / dt_min * 60, 1)
            if 1.5 <= cand_spd < MAX_PLAUSIBLE_SPEED_KMH:
                c["speed_kmh"] = cand_spd
                c["toward"] = compass(math.degrees(math.atan2(dx, dy)))
                c["bearing_deg"] = round(math.degrees(math.atan2(dx, dy)) % 360)
    return now


@dataclass
class Nowcast:
    grid: Grid
    time: datetime
    current: np.ndarray
    coverage: np.ndarray
    prob: np.ndarray
    rate: np.ndarray
    vy: np.ndarray
    vx: np.ndarray
    cells: list
    motion_ok: bool
    age_min: float
    engine: str = "optical_flow"


class DeepLearningEngine:
    """Connects trained TransAtU-Net / LSTMAtU-Net PyTorch checkpoints on radar dBZ grids."""

    def __init__(self, model_type: str = "transatunet"):
        self.model_type = model_type
        self.ckpt_dir = Path(__file__).resolve().parent / "ml-pipeline" / "checkpoints"

    def predict(self, frames: np.ndarray) -> np.ndarray:
        import torch
        import torch.nn.functional as F
        ml_src = str(Path(__file__).resolve().parent / "ml-pipeline" / "src")
        if ml_src not in sys.path:
            sys.path.insert(0, ml_src)
        from transformer_nowcast import TransAtUNet
        from lstmatu_net import LSTMAtUNet

        ckpt = self.ckpt_dir / f"{self.model_type}_best.pt"
        if not ckpt.exists():
            raise FileNotFoundError(f"Trained checkpoint not found at {ckpt}; run ml-pipeline/src/train.py first.")

        state = torch.load(ckpt, map_location="cpu", weights_only=False)
        in_ch = state.get("in_channels", 10)
        out_ch = state.get("out_channels", 10)
        base_c = state.get("base_c", 16)

        if self.model_type == "lstmatunet":
            model = LSTMAtUNet(in_channels=in_ch, out_channels=out_ch, base_c=base_c)
        else:
            model = TransAtUNet(in_channels=in_ch, out_channels=out_ch, base_c=base_c, num_transformer_layers=2, num_heads=4)
        model.load_state_dict(state["model_state_dict"])
        model.eval()

        # Convert dBZ frames -> rain rate (mm/h) -> tile/pad to in_ch x 32 x 32 -> infer -> resize back
        rates = dbz_to_rate(frames)
        t_len, H, W = rates.shape
        if t_len < in_ch:
            pad = np.repeat(rates[:1], in_ch - t_len, axis=0)
            rates = np.concatenate([pad, rates], axis=0)
        else:
            rates = rates[-in_ch:]
        x = torch.from_numpy(rates).unsqueeze(0).float()  # (1, in_ch, H, W)
        x_32 = F.interpolate(x, size=(32, 32), mode="bilinear", align_corners=False)
        with torch.no_grad():
            y_32 = torch.relu(model(x_32))
        y_hw = F.interpolate(y_32, size=(H, W), mode="bilinear", align_corners=False).squeeze(0).numpy()  # (out_ch, H, W)

        # Interpolate out_ch frames (12m..120m+) onto LEADS (0..180m)
        pred_rates = np.zeros((len(LEADS), H, W), dtype=np.float32)
        src_t = np.linspace(12, 180, out_ch)
        for idx, m in enumerate(LEADS):
            if m == 0:
                pred_rates[idx] = rates[-1]
            else:
                j = int(np.clip(np.searchsorted(src_t, m), 1, out_ch - 1))
                w = float(np.clip((m - src_t[j - 1]) / max(src_t[j] - src_t[j - 1], 1e-6), 0.0, 1.0))
                pred_rates[idx] = y_hw[j - 1] * (1.0 - w) + y_hw[j] * w
        return pred_rates


_NOWCAST_CACHE: dict[str, tuple[float, Nowcast]] = {}


def run_nowcast(max_kmh=MAX_PLAUSIBLE_SPEED_KMH, members=16, engine="optical_flow") -> Nowcast | None:
    key = f"{engine}_{members}"
    now_s = time.time()
    cached = _NOWCAST_CACHE.get(key)
    if cached and (now_s - cached[0]) < 180:
        return cached[1]
    grid = Grid.make(RADAR_STEP)
    comps = load_composites(grid, window_min=180) or load_composites(grid, window_min=2880)
    if len(comps) < 2:
        log.error("Need >= 2 radar composites; have %d. Run `radar-collect` for 20+ min.", len(comps))
        return None
    comps = comps[-6:]
    filled = [(t, np.nan_to_num(c)) for t, c in comps]
    vy, vx, ok = estimate_flow(filled, max_kmh, grid)
    t_now, base = filled[-1]
    cov = ~np.isnan(comps[-1][1])
    age = (datetime.now(UTC) - t_now).total_seconds() / 60
    if engine in ("transatunet", "lstmatunet"):
        rate = DeepLearningEngine(engine).predict(np.stack([f for _, f in filled]))
        prob = np.clip(1.0 / (1.0 + np.exp(-3.0 * (rate - 0.5))), 0.0, 1.0).astype(np.float32)
    else:
        prob, rate = ensemble_nowcast(base, vy, vx, members)
    cells = find_cells(base, grid)
    prev_cells = find_cells(filled[-2][1], grid)
    dt = (filled[-1][0] - filled[-2][0]).total_seconds() / 60
    cells = track_cells(prev_cells, cells, dt, max_km=25)
    nc = Nowcast(grid, t_now, base, cov | (base > 0), prob, rate, vy, vx, cells, ok, age, engine)
    _NOWCAST_CACHE[key] = (now_s, nc)
    return nc


def rate_class(r):
    return "none" if r < 0.1 else "light" if r < 2.5 else "moderate" if r < 7.6 else "heavy" if r < 35 else "very heavy"


def point_nowcast(nc: Nowcast, lat, lon, radius_km=4.0, p_thr=0.5) -> dict:
    iy, ix = nc.grid.index(lat, lon)
    ky, kx = nc.grid.km_per_px
    ry, rx = max(1, int(radius_km / ky)), max(1, int(radius_km / kx))
    sl = (slice(max(iy - ry, 0), iy + ry + 1), slice(max(ix - rx, 0), ix + rx + 1))
    covered = any(math.hypot((lat - r.lat) * 110.57, (lon - r.lon) * 111.32 * math.cos(math.radians(lat))) <= r.range_km
                  for r in RADARS.values())
    rows = [dict(minutes=m, prob=round(float(nc.prob[i][sl].max()), 2), rate_mmph=round(float(nc.rate[i][sl].max()), 1),
                 clock_IST=f"{(nc.time + timedelta(minutes=m)).astimezone(IST):%H:%M}") for i, m in enumerate(LEADS)]
    res = dict(lat=lat, lon=lon, covered=covered, radar_time_IST=f"{nc.time.astimezone(IST):%H:%M}",
               radar_age_min=round(nc.age_min), timeline=rows)
    if not covered:
        res["summary"] = "Outside IMD DWR radar coverage - check multi-model NWP outlook."
        return res
    wet = [r["prob"] >= p_thr for r in rows]
    peak = max(rows, key=lambda r: r["rate_mmph"])
    res["peak"] = dict(minutes=peak["minutes"], rate_mmph=peak["rate_mmph"], intensity=rate_class(peak["rate_mmph"]))
    if wet[0]:
        end = next((r["minutes"] for r, w in zip(rows, wet) if not w), None)
        res["state"] = "raining_now"
        res["summary"] = (f"Rain is falling at/near this pincode now; expected to {'ease in about ' + str(end) + ' min' if end else 'continue for the next 3 h'}. "
                          f"Peak ~{peak['rate_mmph']} mm/h ({res['peak']['intensity']}).")
    elif any(wet):
        i = wet.index(True)
        dur = sum(1 for w in wet[i:] if w) * 10
        res["state"] = "rain_expected"
        res["eta_min"] = rows[i]["minutes"]
        res["summary"] = (f"Rain likely from about {rows[i]['clock_IST']} IST (in ~{rows[i]['minutes']} min, {rows[i]['prob']:.0%} chance), "
                          f"lasting ~{dur} min; peak ~{peak['rate_mmph']} mm/h ({res['peak']['intensity']}).")
    else:
        mx = max(r["prob"] for r in rows)
        res["state"] = "dry"
        res["summary"] = f"No rain expected here in the next 3 h (highest chance {mx:.0%})."
    near = [c for c in nc.cells if math.hypot((c["lat"] - lat) * 110.57, (c["lon"] - lon) * 111.32 * math.cos(math.radians(lat))) < 120]
    res["nearby_cells"] = near[:3]
    if res["radar_age_min"] > 40:
        res["summary"] += f"  (Warning: radar frame is {res['radar_age_min']} min old.)"
    return res


def plot_nowcast(nc: Nowcast, path: Path, points=()):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    g = nc.grid
    fig, axs = plt.subplots(1, 4, figsize=(18, 5.6), sharey=True)
    ky, kx = g.km_per_px
    for ax, (title, field, kind) in zip(axs, [("Radar now (dBZ)", nc.current, "dbz")] +
                                         [(f"P(rain) +{m} min", nc.prob[LEADS.index(m)], "p") for m in (60, 120, 180)]):
        if kind == "dbz":
            im = ax.pcolormesh(g.lon, g.lat, np.ma.masked_less(field, 5), cmap="turbo", vmin=5, vmax=60, shading="auto")
        else:
            im = ax.pcolormesh(g.lon, g.lat, np.ma.masked_less(field, 0.05), cmap="Blues", vmin=0, vmax=1, shading="auto")
        ax.set_aspect(1 / math.cos(math.radians(11)))
        ax.set_title(title)
        for r in RADARS.values():
            ax.plot(r.lon, r.lat, "k^", ms=6)
        for c in nc.cells[:8]:
            ax.plot(c["lon"], c["lat"], "ko", ms=3)
        for la, lo, lab in points:
            ax.plot(lo, la, "r*", ms=11)
            ax.text(lo + .04, la + .04, lab, color="red", fontsize=8)
        fig.colorbar(im, ax=ax, shrink=.75)
    sy = float(np.median(nc.vy[nc.current >= 15])) if (nc.current >= 15).any() else 0
    sx = float(np.median(nc.vx[nc.current >= 15])) if (nc.current >= 15).any() else 0
    spd = math.hypot(sy * ky, sx * kx) * 60
    fig.suptitle(f"Nowcast from {nc.time.astimezone(IST):%d %b %H:%M} IST radar | echo motion {spd:.0f} km/h toward "
                 f"{compass(math.degrees(math.atan2(sx * kx, sy * ky)))}", fontsize=11)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


_LAST_RADAR_FETCH: float = 0.0
_RADAR_META_EXTRA = {
    "kkl": ("S-Band DWR", "Central & Cauvery Delta TN / Karaikal (0–250 km)"),
    "kkl_ext": ("S-Band Extended", "Bay of Bengal Offshore Outer Ring (250–500 km)"),
    "shr": ("S-Band DWR", "North TN, Chennai Metro & Tiruvallur (240 km)"),
    "plk": ("X-Band DWR", "Chennai Urban High-Res Core (85 km)"),
    "koc": ("S-Band DWR", "Western TN, Coimbatore, Nilgiris & Erode (250 km)"),
    "tvm": ("C-Band DWR", "Southern TN, Kanyakumari, Tirunelveli & Tenkasi (240 km)"),
}


def dbz_to_rgba_base64(dbz_grid: np.ndarray, min_dbz: float = 20.0) -> str:
    """Render a 2D (lat x lon) dBZ array as a crisp block-stepped north-up RGBA PNG data URI."""
    import base64
    import io
    from PIL import Image

    arr = np.flipud(np.nan_to_num(dbz_grid, nan=0.0))
    h, w = arr.shape
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    # Distinct Cyan -> Cobalt -> Violet -> Rose -> Tangerine -> Solar Gold stepped bands
    stops = [
        (20.0, (56, 189, 248, 175)),   # Sky Cyan (Light 20+)
        (27.0, (59, 130, 246, 195)),   # Cobalt Blue (Light-Mod 27+)
        (34.0, (168, 85, 247, 212)),   # Vibrant Violet (Moderate 34+)
        (41.0, (236, 72, 153, 226)),   # Electric Rose (Heavy 41+)
        (48.0, (249, 115, 22, 238)),   # Vivid Tangerine (Very Heavy 48+)
        (55.0, (253, 224, 71, 248)),   # Solar Gold (Extreme 55+)
    ]
    for thr, col in stops:
        m = arr >= thr
        if m.any():
            rgba[m] = col
    rgba[arr < min_dbz, 3] = 0
    buf = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").resize((w * 2, h * 2), Image.Resampling.NEAREST).save(buf, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _dbz_severity(dbz: float) -> str:
    if dbz >= 55.0:
        return "Extreme"
    if dbz >= 48.0:
        return "Very Heavy"
    if dbz >= 41.0:
        return "Heavy"
    if dbz >= 34.0:
        return "Moderate"
    if dbz >= 27.0:
        return "Light-Mod"
    return "Light"


def compute_district_impacts(
    base_dbz: np.ndarray,
    rate_cube: np.ndarray,
    grid: Grid,
    t_now: datetime,
    radius_km: float = 18.0,
) -> list[dict]:
    """Identify districts experiencing active rain bands (>=22 dBZ) or downwind ETA windows (+10..+120m)."""
    ky, kx = grid.km_per_px
    ry = max(2, int(round(radius_km / ky)))
    rx = max(2, int(round(radius_km / kx)))
    H, W = base_dbz.shape

    impacts: list[dict] = []
    # LEADS indexes 0..12 correspond to 0..120 min (10-min steps)
    lead_slices = [(LEADS[idx], base_dbz if idx == 0 else rate_to_dbz(rate_cube[idx])) for idx in range(min(13, len(LEADS)))]

    for dist_name, (lat, lon) in DISTRICTS.items():
        iy, ix = grid.index(lat, lon)
        y0, y1 = max(0, iy - ry), min(H, iy + ry + 1)
        x0, x1 = max(0, ix - rx), min(W, ix + rx + 1)
        if y0 >= y1 or x0 >= x1:
            continue

        timeline_dbz: list[tuple[int, float]] = []
        for m, field in lead_slices:
            patch = field[y0:y1, x0:x1]
            # Use 95th percentile (at least 4 px worth) to avoid single-pixel noise triggering an impact badge
            vals = patch[patch >= 20.0]
            if vals.size >= 3:
                pk = float(np.percentile(vals, 90))
            else:
                pk = 0.0
            timeline_dbz.append((m, pk))

        now_dbz = timeline_dbz[0][1]
        max_future_dbz = max(pk for _, pk in timeline_dbz)
        if max_future_dbz < 22.0:
            continue

        wet_mins = [m for m, pk in timeline_dbz if pk >= 22.0]
        if now_dbz >= 22.0:
            status = "active"
            end_m = wet_mins[-1]
            eta_window = "Now" if end_m >= 110 else f"Now–{(t_now + timedelta(minutes=end_m)).astimezone(IST):%H:%M}"
        else:
            status = "incoming"
            start_m, end_m = wet_mins[0], wet_mins[-1]
            t0_str = (t_now + timedelta(minutes=start_m)).astimezone(IST).strftime("%H:%M")
            t1_str = (t_now + timedelta(minutes=max(start_m + 20, end_m))).astimezone(IST).strftime("%H:%M")
            eta_window = f"{t0_str}–{t1_str}"

        impacts.append({
            "district": dist_name,
            "lat": round(lat, 4),
            "lon": round(lon, 4),
            "status": status,
            "peak_dbz": round(max_future_dbz, 1),
            "severity": _dbz_severity(max_future_dbz),
            "eta_window_ist": eta_window,
        })

    impacts.sort(key=lambda d: (0 if d["status"] == "active" else 1, -d["peak_dbz"]))
    return impacts[:14]


_RADAR_PAYLOAD_CACHE: dict[str, tuple[float, dict]] = {}
_BG_FETCH_LOCK = threading.Lock()


def _bg_refresh_radars():
    if not _BG_FETCH_LOCK.acquire(blocking=False):
        return
    try:
        saved = fetch_radar_once()
        if saved > 0:
            _RADAR_PAYLOAD_CACHE.clear()
    except Exception as e:
        log.warning("Background radar refresh skipped: %s", e)
    finally:
        _BG_FETCH_LOCK.release()


def build_radar_map_payload(refresh: bool = False, engine: str = "optical_flow") -> dict:
    """Assemble live 6-channel mosaic frames (+0/+30/+60/+90/+120 min), storm trajectories, & district ETAs."""
    global _LAST_RADAR_FETCH
    now_s = time.time()
    cached = _RADAR_PAYLOAD_CACHE.get(engine)
    if not refresh and cached and (now_s - cached[0]) < 180:
        return cached[1]
    grid = Grid.make(RADAR_STEP)
    comps = load_composites(grid, window_min=180) or load_composites(grid, window_min=2880)
    newest_age_s = (datetime.now(UTC) - comps[-1][0]).total_seconds() if comps else 1e9
    if refresh or not comps:
        try:
            fetch_radar_once()
        except Exception as e:
            log.warning("Live radar fetch skipped/partial: %s", e)
        _LAST_RADAR_FETCH = now_s
        _RADAR_PAYLOAD_CACHE.clear()
        comps = load_composites(grid, window_min=180) or load_composites(grid, window_min=2880)
    elif newest_age_s > 600 and (now_s - _LAST_RADAR_FETCH) > 180:
        # Serve archived frames instantaneously and refresh IMD in the background
        _LAST_RADAR_FETCH = now_s
        threading.Thread(target=_bg_refresh_radars, daemon=True).start()

    lead_steps = [0, 30, 60, 90, 120]
    frames_out = []
    cells_out = []
    district_impacts = []
    motion_ok = False
    t_now = datetime.now(UTC)
    age_min = 0.0

    if comps:
        recent = comps[-6:]
        filled = [(t, np.nan_to_num(c)) for t, c in recent]
        t_now, base = filled[-1]
        age_min = max(0.0, (datetime.now(UTC) - t_now).total_seconds() / 60.0)
        vy = np.zeros_like(base, dtype=np.float64)
        vx = np.zeros_like(base, dtype=np.float64)
        rate = np.repeat(dbz_to_rate(base)[None, :, :], len(LEADS), axis=0)
        if len(filled) >= 2:
            vy, vx, motion_ok = estimate_flow(filled, MAX_PLAUSIBLE_SPEED_KMH, grid)
            if engine in ("transatunet", "lstmatunet"):
                try:
                    rate = DeepLearningEngine(engine).predict(np.stack([f for _, f in filled]))
                except Exception as e:
                    log.warning("DL engine fallback to optical_flow: %s", e)
                    _, rate = ensemble_nowcast(base, vy, vx, n=12)
            else:
                _, rate = ensemble_nowcast(base, vy, vx, n=12)

        for m in lead_steps:
            dbz_field = base if m == 0 else rate_to_dbz(rate[LEADS.index(m)])
            frames_out.append({
                "lead_min": m,
                "label": "Live (T+0)" if m == 0 else f"+{m} min",
                "clock_ist": f"{(t_now + timedelta(minutes=m)).astimezone(IST):%H:%M}",
                "max_dbz": round(float(np.nanmax(dbz_field)), 1) if np.isfinite(dbz_field).any() else 0.0,
                "overlay_data_uri": dbz_to_rgba_base64(dbz_field),
            })

        # Track genuine coherent convective cores >= 35 dBZ (min 6 px) after despeckling
        prev_thr = globals().get("CELL_DBZ", 35.0)
        globals()["CELL_DBZ"] = 35.0
        try:
            raw_cells = find_cells(base, grid, min_px=6)
            if len(filled) >= 2:
                dt_min = max(1.0, (filled[-1][0] - filled[-2][0]).total_seconds() / 60.0)
                raw_cells = track_cells(find_cells(filled[-2][1], grid, min_px=6), raw_cells, dt_min, max_km=25)
        finally:
            globals()["CELL_DBZ"] = prev_thr

        ky, kx = grid.km_per_px
        for idx, c in enumerate(raw_cells[:10]):
            spd = c.get("speed_kmh")
            brg = c.get("bearing_deg")
            twd = c.get("toward")
            if spd is None and motion_ok:
                iy, ix = grid.index(c["lat"], c["lon"])
                dy_km_h = float(vy[iy, ix] * ky * 60.0)
                dx_km_h = float(vx[iy, ix] * kx * 60.0)
                raw_spd = round(math.hypot(dx_km_h, dy_km_h), 1)
                if 2.0 <= raw_spd < (MAX_PLAUSIBLE_SPEED_KMH - 2.0):
                    spd = raw_spd
                    brg = round(math.degrees(math.atan2(dx_km_h, dy_km_h)) % 360)
                    twd = compass(brg)
                else:
                    spd, brg, twd = 0.0, None, "Stationary"
            rain_rate = round(float(dbz_to_rate(np.array([c["max_dbz"]], dtype=np.float32))[0]), 1)
            nearest = min(
                DISTRICTS.items(),
                key=lambda kv: math.hypot((c["lat"] - kv[1][0]) * 110.57, (c["lon"] - kv[1][1]) * 111.32 * math.cos(math.radians(c["lat"]))),
            )[0]
            traj = []
            for m in (0, 30, 60, 90):
                tlat, tlon = c["lat"], c["lon"]
                if m > 0 and spd and brg is not None:
                    dist_km = spd * (m / 60.0)
                    rad = math.radians(brg)
                    tlat = round(c["lat"] + (dist_km * math.cos(rad)) / 110.57, 4)
                    tlon = round(c["lon"] + (dist_km * math.sin(rad)) / (111.32 * math.cos(math.radians(c["lat"]))), 4)
                traj.append({
                    "lead_min": m,
                    "lat": tlat,
                    "lon": tlon,
                    "clock_ist": f"{(t_now + timedelta(minutes=m)).astimezone(IST):%H:%M}",
                })
            cells_out.append({
                "id": f"CELL-{idx + 1:02d}",
                "lat": round(c["lat"], 4),
                "lon": round(c["lon"], 4),
                "max_dbz": round(c["max_dbz"], 1),
                "rain_rate_mmph": rain_rate,
                "intensity": rate_class(rain_rate),
                "area_km2": round(c["area_km2"], 1),
                "speed_kmh": spd if spd is not None else 0.0,
                "toward": twd or "Stationary",
                "bearing_deg": brg,
                "nearest_district": nearest,
                "trajectory": traj,
            })
        district_impacts = compute_district_impacts(base, rate, grid, t_now)
    else:
        empty = np.zeros(grid.shape, dtype=np.float32)
        uri = dbz_to_rgba_base64(empty)
        for m in lead_steps:
            frames_out.append({
                "lead_min": m,
                "label": "Live (T+0)" if m == 0 else f"+{m} min",
                "clock_ist": f"{(t_now + timedelta(minutes=m)).astimezone(IST):%H:%M}",
                "max_dbz": 0.0,
                "overlay_data_uri": uri,
            })

    radars_out = []
    for rid, r in RADARS.items():
        latest_files = sorted(frame_dir(rid).glob("*Z.*"))
        last_ist = parse_ts(latest_files[-1]).astimezone(IST).strftime("%d %b %H:%M IST") if latest_files else "No cached frame"
        band, cov_area = _RADAR_META_EXTRA.get(rid, ("DWR", "Regional"))
        radars_out.append({
            "id": rid,
            "name": r.name,
            "lat": r.lat,
            "lon": r.lon,
            "range_km": r.range_km,
            "band": band,
            "coverage_area": cov_area,
            "last_frame_ist": last_ist,
            "has_frame": bool(latest_files),
            "raw_url": f"/api/radar/raw/{rid}",
        })

    payload = {
        "status": "ok" if comps else "no_frames",
        "engine": engine,
        "motion_ok": motion_ok,
        "refresh_interval_min": 10,
        "radar_time_ist": t_now.astimezone(IST).strftime("%d %b %Y, %H:%M IST"),
        "age_min": round(age_min, 1),
        "bbox": [[BBOX["lat0"], BBOX["lon0"]], [BBOX["lat1"], BBOX["lon1"]]],
        "radars": radars_out,
        "frames": frames_out,
        "cells": cells_out,
        "district_impacts": district_impacts,
    }
    _RADAR_PAYLOAD_CACHE[engine] = (time.time(), payload)
    return payload


def cmd_nowcast(a):
    if a.fetch:
        fetch_radar_once()
    nc = run_nowcast(members=a.members, engine=a.engine)
    if not nc:
        sys.exit(1)
    log.info("Radar time %s IST (%.0f min old) | motion estimated: %s", f"{nc.time.astimezone(IST):%H:%M}", nc.age_min, nc.motion_ok)
    for c in nc.cells[:6]:
        log.info("  cell %.2fN %.2fE  max %.0f dBZ  %.0f km2  %s", c["lat"], c["lon"], c["max_dbz"], c["area_km2"],
                 f"-> {c['toward']} at {c['speed_kmh']} km/h" if "speed_kmh" in c else "(new/untracked)")
    pts = []
    for pin in a.pincode or []:
        loc = PincodeResolver().resolve(pin)
        if loc:
            res = point_nowcast(nc, loc["lat"], loc["lon"])
            log.info("  %s %s: %s", pin, loc["name"], res["summary"])
            pts.append((loc["lat"], loc["lon"], pin))
    out = HOME / "nowcast"
    out.mkdir(parents=True, exist_ok=True)
    (out / "cells.json").write_text(json.dumps(nc.cells, indent=1))
    if a.png:
        plot_nowcast(nc, out / f"nowcast_{nc.time:%Y%m%dT%H%M}.png", pts)
        log.info("PNG saved in %s", out)


def cmd_evaluate(a):
    """Hindcast archived radar composites: optical flow vs persistence (CSI, POD, FAR, HSS)."""
    ml_src = str(Path(__file__).resolve().parent / "ml-pipeline" / "src")
    if ml_src not in sys.path:
        sys.path.insert(0, ml_src)
    from metrics import evaluate_precipitation_metrics

    grid = Grid.make(RADAR_STEP)
    comps = load_composites(grid, window_min=720)
    if len(comps) < 6:
        sys.exit(f"Need >= 6 archived composites to hindcast; found {len(comps)}. Run radar-collect first.")

    split = max(2, len(comps) // 2)
    hist, future = comps[:split], comps[split:]
    filled_hist = [(t, np.nan_to_num(c)) for t, c in hist]
    vy, vx, _ = estimate_flow(filled_hist, 120, grid)
    t0, base_dbz = filled_hist[-1]
    _, flow_rates = ensemble_nowcast(base_dbz, vy, vx, n=8)
    pers_rate = dbz_to_rate(base_dbz)

    for tf, obs_c in future:
        dt_min = round((tf - t0).total_seconds() / 60)
        if dt_min <= 0 or dt_min > 180:
            continue
        li = int(np.argmin(np.abs(np.array(LEADS) - dt_min)))
        obs_r = dbz_to_rate(np.nan_to_num(obs_c))
        m_flow = evaluate_precipitation_metrics(flow_rates[li], obs_r, thresholds=(0.2, 0.5))
        m_pers = evaluate_precipitation_metrics(pers_rate, obs_r, thresholds=(0.2, 0.5))
        log.info("+%3d min | Flow CSI(0.2)=%.3f POD=%.3f | Pers CSI(0.2)=%.3f",
                 dt_min, m_flow["thresholds"][">= 0.2mm"]["CSI"], m_flow["thresholds"][">= 0.2mm"]["POD"],
                 m_pers["thresholds"][">= 0.2mm"]["CSI"])


# =============================================================================
# 4. PART C - PINCODE LOOKUP + REAL-TIME ANSWER
# =============================================================================
PIN_RE = re.compile(r"^6[0-4]\d{4}$")   # Tamil Nadu + Puducherry circle: 600001-643999


class PincodeResolver:
    """1) pincodes.csv (2,054 India Post TN/PY records) 2) built-in seed 3) cache 4) Nominatim geocoder."""

    def __init__(self):
        self.csv = HOME / "pincodes.csv"
        self.cache_f = HOME / "pincode_cache.json"
        self.cache = json.loads(self.cache_f.read_text()) if self.cache_f.exists() else {}
        self.table = {}
        if self.csv.exists():
            with open(self.csv, newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    self.table[row["pincode"].strip()] = dict(lat=float(row["lat"]), lon=float(row["lon"]),
                                                              name=row.get("name", ""), district=row.get("district", ""))

    def resolve(self, pin: str):
        pin = str(pin).strip()
        if not PIN_RE.match(pin):
            log.error("%s is not a Tamil Nadu / Puducherry pincode (expected 600001-643999)", pin)
            return None
        if pin in self.table:
            return self.table[pin]
        if pin in PINCODE_SEED:
            la, lo, nm, ds = PINCODE_SEED[pin]
            return dict(lat=la, lon=lo, name=nm, district=ds)
        if pin in self.cache:
            return self.cache[pin]
        import requests
        try:
            r = requests.get("https://nominatim.openstreetmap.org/search", timeout=20, headers={"User-Agent": USER_AGENT},
                             params=dict(postalcode=pin, country="India", format="json", limit=5, addressdetails=1))
            for hit in r.json():
                la, lo = float(hit["lat"]), float(hit["lon"])
                if BBOX["lat0"] <= la <= BBOX["lat1"] and BBOX["lon0"] <= lo <= BBOX["lon1"]:
                    loc = dict(lat=la, lon=lo, name=hit.get("display_name", pin)[:60], district=hit.get("address", {}).get("state_district", ""))
                    self.cache[pin] = loc
                    HOME.mkdir(parents=True, exist_ok=True)
                    self.cache_f.write_text(json.dumps(self.cache, indent=1))
                    time.sleep(1.1)
                    return loc
        except Exception as e:
            log.warning("geocoder failed for %s: %s", pin, e)
        log.error("Could not locate %s. Add it to %s", pin, self.csv)
        return None


def live_now(lat, lon):
    import requests
    try:
        r = requests.get(OM_URL, timeout=20, headers={"User-Agent": USER_AGENT}, params=dict(
            latitude=lat, longitude=lon, current="precipitation,temperature_2m,relative_humidity_2m",
            hourly="precipitation,precipitation_probability", forecast_days=1, timezone="Asia/Kolkata"))
        d = r.json()
        now_h = datetime.now(IST).strftime("%Y-%m-%dT%H:00")
        i = d["hourly"]["time"].index(now_h) if now_h in d["hourly"]["time"] else 0
        return dict(precip_now_mm=d["current"]["precipitation"], temp_c=d["current"]["temperature_2m"],
                    rh=d["current"]["relative_humidity_2m"],
                    next3h_mm=round(sum(v or 0 for v in d["hourly"]["precipitation"][i + 1:i + 4]), 1),
                    next3h_prob=max([v or 0 for v in d["hourly"]["precipitation_probability"][i + 1:i + 4]] or [0]))
    except Exception as e:
        log.debug("live_now failed: %s", e)
        return None


def nwp_for_point(lat, lon):
    f = HOME / "daily" / "latest_blend.nc"
    if not f.exists():
        return None
    import xarray as xr
    ds = xr.open_dataset(f)
    now = datetime.now(UTC)
    out = []
    for i in range(ds.sizes["win"]):
        end = datetime.fromisoformat(str(ds["win_end"].values[i]))
        if end < now:
            continue
        p = ds.isel(win=i).interp(lat=lat, lon=lon)
        mm = float(p["precip_mm"])
        out.append(dict(ends_IST=f"{end.astimezone(IST):%d %b %H:%M}", mm=round(mm, 1), category=imd_category(mm),
                        p_wet=round(float(p["p_wet"]), 2), spread=round(float(p["spread_mm"]), 1)))
    return dict(run=ds.attrs.get("run"), models=ds.attrs.get("models"), windows=out[:3])


def answer_for_pincode(pin, nc: Nowcast | None, with_live=True) -> dict:
    loc = PincodeResolver().resolve(pin)
    if not loc:
        return dict(pincode=pin, error="unknown or non-TN/PY pincode")
    res = dict(pincode=pin, place=loc["name"], district=loc["district"], lat=loc["lat"], lon=loc["lon"])
    res["nowcast_0_3h"] = point_nowcast(nc, loc["lat"], loc["lon"]) if nc else dict(summary="No radar frames archived yet - run radar-collect.")
    res["observation"] = live_now(loc["lat"], loc["lon"]) if with_live else None
    res["model_24h"] = nwp_for_point(loc["lat"], loc["lon"])
    return res


def print_answer(r):
    if "error" in r:
        print(f"{r['pincode']}: {r['error']}")
        return
    print(f"\n=== {r['pincode']}  {r['place']} ({r['district']}) ===")
    print("NOWCAST 0-3 h :", r["nowcast_0_3h"]["summary"])
    if r.get("observation"):
        o = r["observation"]
        print(f"RIGHT NOW     : {o['precip_now_mm']} mm in current hour, {o['temp_c']} C, RH {o['rh']}% | model next 3 h: {o['next3h_mm']} mm (up to {o['next3h_prob']}% chance)")
    m = r.get("model_24h")
    if m:
        for w in m["windows"]:
            print(f"MODEL 24 h    : to {w['ends_IST']} IST -> {w['mm']} mm ({w['category']}), {w['p_wet']:.0%} of models rainy")


def cmd_pincode(a):
    nc = run_nowcast(members=a.members) if not a.no_radar else None
    for pin in a.pins:
        r = answer_for_pincode(pin, nc, not a.no_live)
        print(json.dumps(r, indent=1, default=str)) if a.json else print_answer(r)


# =============================================================================
# 5. SERVER (FastAPI)
# =============================================================================
STATE = dict(nc=None, updated=None, lock=threading.Lock())


def _refresh_loop(interval):
    while True:
        try:
            fetch_radar_once()
            nc = run_nowcast()
            with STATE["lock"]:
                STATE["nc"], STATE["updated"] = nc, datetime.now(UTC).isoformat()
        except Exception:
            log.exception("refresh failed")
        time.sleep(interval)


def cmd_serve(a):
    import uvicorn
    from fastapi import FastAPI, HTTPException
    from fastapi.middleware.cors import CORSMiddleware
    app = FastAPI(title="hyperlocal-nowcast")
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET"])
    threading.Thread(target=_refresh_loop, args=(a.interval,), daemon=True).start()

    @app.get("/api/health")
    def health():
        return dict(ok=True, updated=STATE["updated"], have_nowcast=STATE["nc"] is not None)

    @app.get("/api/pincode/{pin}")
    def pincode(pin: str):
        if not PIN_RE.match(pin):
            raise HTTPException(400, "Enter a Tamil Nadu / Puducherry pincode (600001-643999)")
        with STATE["lock"]:
            r = answer_for_pincode(pin, STATE["nc"])
        if "error" in r:
            raise HTTPException(404, r["error"])
        return r

    @app.get("/api/cells")
    def cells():
        nc = STATE["nc"]
        return dict(time=nc.time.isoformat(), cells=nc.cells) if nc else dict(cells=[])

    uvicorn.run(app, host=a.host, port=a.port)


# =============================================================================
# 6. SELFTEST - synthetic storm, no internet needed
# =============================================================================
def cmd_selftest(a):
    from PIL import Image
    global HOME
    orig_home = HOME
    HOME = Path(tempfile.mkdtemp(prefix="rainnow_test_"))
    # Copy pincodes.csv if present in orig_home so selftest uses real pincodes too
    if (orig_home / "pincodes.csv").exists():
        (HOME / "pincodes.csv").write_text((orig_home / "pincodes.csv").read_text(encoding="utf-8"), encoding="utf-8")
    W = H = 600
    vx_kmh, vy_kmh = 20.0, 25.0
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    saved_radars = {rid: (r.cx, r.cy, r.radius_px, r.palette, r.palette_tol) for rid, r in RADARS.items()}
    for rid, r in RADARS.items():
        r.cx, r.cy, r.radius_px, r.palette, r.palette_tol = W / 2, H / 2, 285.0, PAL_IMD_MAXZ, 28
    for k in range(6):
        age_min = (5 - k) * 10
        ts = now - timedelta(minutes=age_min)
        c_lat = 11.58 - vy_kmh * age_min / 60 / 110.57
        c_lon = 79.50 - vx_kmh * age_min / 60 / (111.32 * math.cos(math.radians(11.6)))
        for rid in ("kkl", "shr"):
            r = RADARS[rid]
            yy, xx = np.mgrid[0:H, 0:W]
            dx_km = (xx - r.cx) / r.radius_px * r.range_km
            dy_km = (r.cy - yy) / r.radius_px * r.range_km
            lat = r.lat + dy_km / 110.57
            lon = r.lon + dx_km / (111.32 * np.cos(np.radians(lat)))
            ex = (lon - c_lon) * 111.32 * np.cos(np.radians(lat))
            ey = (lat - c_lat) * 110.57
            dbz = 52 * np.exp(-(ex ** 2 + ey ** 2) / (2 * 14 ** 2))
            img = np.full((H, W, 3), 25, np.uint8)
            for d, col in PAL_IMD_MAXZ:
                img[dbz >= d] = col
            d = frame_dir(rid)
            d.mkdir(parents=True, exist_ok=True)
            Image.fromarray(img).save(d / f"{ts:%Y%m%dT%H%M%S}Z.png")
    nc = run_nowcast(members=12)
    log.info("selftest: tracked %d cell(s); truth = %.1f km/h toward NNE", len(nc.cells), math.hypot(vx_kmh, vy_kmh))
    for c in nc.cells[:2]:
        log.info("  cell max %.0f dBZ -> %s at %s km/h", c["max_dbz"], c.get("toward"), c.get("speed_kmh"))
    ky, kx = nc.grid.km_per_px
    m = nc.current >= 15
    log.info("  median flow = %.1f km/h N, %.1f km/h E (truth 25 N, 20 E)", np.median(nc.vy[m]) * ky * 60, np.median(nc.vx[m]) * kx * 60)
    for pin in ("605001", "600001", "641001", "625001"):
        res = answer_for_pincode(pin, nc, with_live=False)
        log.info("  %s %s -> %s", pin, res["place"], res["nowcast_0_3h"]["summary"])
    plot_nowcast(nc, HOME / "selftest.png", [(11.93, 79.83, "605001")])
    log.info("PNG: %s", HOME / "selftest.png")
    for rid, vals in saved_radars.items():
        RADARS[rid].cx, RADARS[rid].cy, RADARS[rid].radius_px, RADARS[rid].palette, RADARS[rid].palette_tol = vals


# =============================================================================
# 7. CLI
# =============================================================================
def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config")
    p.add_argument("--home")
    p.add_argument("-v", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("daily"); d.set_defaults(fn=cmd_daily)
    d.add_argument("--models", default="ifs,aifs", help="comma list from %s or 'all'" % ",".join(MODELS))
    d.add_argument("--weights", help="e.g. ifs=.5,aifs=.5")
    d.add_argument("--days", type=int, default=3)
    d.add_argument("--offset-h", type=int, default=3, help="window start = 00 UTC + this (3 = IMD 0830 IST day)")
    d.add_argument("--run", help="force ECMWF run YYYYMMDDHH (UTC)")
    d.add_argument("--allow-partial", action="store_true")
    d.add_argument("--no-plots", action="store_true")
    c = sub.add_parser("radar-collect"); c.set_defaults(fn=cmd_radar_collect)
    c.add_argument("--interval", type=int, default=600)
    c.add_argument("--once", action="store_true")
    c.add_argument("--keep-hours", type=int, default=12)
    n = sub.add_parser("nowcast"); n.set_defaults(fn=cmd_nowcast)
    n.add_argument("--fetch", action="store_true", help="download a fresh frame first")
    n.add_argument("--png", action="store_true")
    n.add_argument("--pincode", nargs="*")
    n.add_argument("--members", type=int, default=16)
    n.add_argument("--engine", default="optical_flow", choices=["optical_flow", "transatunet", "lstmatunet"])
    ev = sub.add_parser("evaluate"); ev.set_defaults(fn=cmd_evaluate)
    q = sub.add_parser("pincode"); q.set_defaults(fn=cmd_pincode)
    q.add_argument("pins", nargs="+")
    q.add_argument("--no-live", action="store_true")
    q.add_argument("--no-radar", action="store_true")
    q.add_argument("--json", action="store_true")
    q.add_argument("--members", type=int, default=16)
    s = sub.add_parser("serve"); s.set_defaults(fn=cmd_serve)
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--interval", type=int, default=600)
    t = sub.add_parser("selftest"); t.set_defaults(fn=cmd_selftest)
    a = p.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.v else logging.INFO, format="%(message)s")
    global HOME
    if a.home:
        HOME = Path(a.home)
    load_config(a.config)
    HOME.mkdir(parents=True, exist_ok=True)
    a.fn(a)


if __name__ == "__main__":
    main()
