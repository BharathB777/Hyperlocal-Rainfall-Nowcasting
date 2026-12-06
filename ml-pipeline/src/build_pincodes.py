"""
Build Tamil Nadu & Puducherry Pincode Database (pincodes.csv)
from India Post geospatial records via GeoNames (IN.zip) and DataMeet PincodeBoundary.
"""
import csv
import io
import json
import re
import zipfile
from collections import defaultdict
from pathlib import Path

import numpy as np
import requests

PIN_RE = re.compile(r"^6[0-4]\d{4}$")  # Tamil Nadu & Puducherry circle (600001 - 643999)
OUT_DIR = Path(__file__).resolve().parent.parent.parent / "rainnow_data"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def fetch_datameet_chennai_centroids() -> dict:
    """Fetch official DataMeet Chennai PincodeBoundary GeoJSON and compute polygon centroids."""
    url = "https://raw.githubusercontent.com/datameet/PincodeBoundary/master/Chennai/boundary.geojson"
    centroids = {}
    try:
        print("Downloading DataMeet Chennai PincodeBoundary GeoJSON...")
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        gj = r.json()
        for feat in gj.get("features", []):
            props = feat.get("properties", {})
            pin = str(props.get("pin") or props.get("pin_code") or props.get("pincode") or props.get("PINCODE") or "").strip()
            if not PIN_RE.match(pin):
                continue
            geom = feat.get("geometry", {})
            gtype = geom.get("type")
            coords = geom.get("coordinates", [])
            pts = []
            if gtype == "Polygon" and coords:
                pts = coords[0]
            elif gtype == "MultiPolygon" and coords:
                largest = max((poly[0] for poly in coords if poly), key=len, default=[])
                pts = largest
            if pts:
                arr = np.array(pts, dtype=float)
                lon, lat = float(arr[:, 0].mean()), float(arr[:, 1].mean())
                name = str(props.get("area_name") or props.get("name") or props.get("Name") or f"Chennai {pin}").strip().title()
                centroids[pin] = (lat, lon, name, "Chennai")
        print(f"  DataMeet Chennai centroids extracted: {len(centroids)}")
    except Exception as e:
        print(f"  DataMeet warning: {e}")
    return centroids


def build_pincodes_csv():
    dm = fetch_datameet_chennai_centroids()

    print("Downloading India Post postal records via GeoNames (IN.zip)...")
    r = requests.get("https://download.geonames.org/export/zip/IN.zip", timeout=45)
    r.raise_for_status()
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    lines = zf.read("IN.txt").decode("utf-8").splitlines()

    grouped = defaultdict(list)
    for line in lines:
        parts = line.split("\t")
        if len(parts) < 11:
            continue
        pin = parts[1].strip()
        if not PIN_RE.match(pin):
            continue
        place = parts[2].strip()
        state = parts[3].strip()
        district = parts[5].strip() or state
        try:
            lat = float(parts[9])
            lon = float(parts[10])
        except ValueError:
            continue
        # Filter sanity bbox around TN & Puducherry
        if not (7.5 <= lat <= 14.0 and 76.0 <= lon <= 81.0):
            continue
        grouped[pin].append((lat, lon, place, district, state))

    rows = {}
    for pin, entries in grouped.items():
        avg_lat = round(float(np.mean([e[0] for e in entries])), 5)
        avg_lon = round(float(np.mean([e[1] for e in entries])), 5)
        # Prefer first office name and district
        name = entries[0][2]
        district = entries[0][3] or entries[0][4]
        if "puducherry" in entries[0][4].lower() or "pondicherry" in entries[0][4].lower():
            if not district:
                district = "Puducherry"
        rows[pin] = (avg_lat, avg_lon, name, district)

    # Overlay higher-precision DataMeet polygon centroids for Chennai where available
    for pin, (lat, lon, name, district) in dm.items():
        if pin in rows:
            # keep GeoNames readable office name if DataMeet name is generic
            orig_name = rows[pin][2]
            rows[pin] = (round(lat, 5), round(lon, 5), orig_name or name, district)
        else:
            rows[pin] = (round(lat, 5), round(lon, 5), name, district)

    out_csv = OUT_DIR / "pincodes.csv"
    with open(out_csv, "w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        wr.writerow(["pincode", "lat", "lon", "name", "district"])
        for pin in sorted(rows):
            la, lo, nm, dist = rows[pin]
            wr.writerow([pin, la, lo, nm, dist])

    print(f"Saved {len(rows)} unique TN & Puducherry pincodes to {out_csv}")
    for sample_pin in ["600001", "605001", "609602", "625001", "641001", "620001", "607001", "632001"]:
        print(f"  {sample_pin}: {rows.get(sample_pin)}")


if __name__ == "__main__":
    build_pincodes_csv()
