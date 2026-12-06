"""
End-to-End Training, Benchmarking & Ablation Pipeline for Hyperlocal Rainfall Nowcasting.

Trains and evaluates on real multi-source Tamil Nadu & Puducherry meteorological data
(Aug 12 - Dec 03, 2026; 16 stations combining community PWS + Open-Meteo NWP archive):
  1. Persistence Baseline
  2. Random Forest Regressor (engineered thermodynamic features)
  3. XGBoost Regressor (engineered thermodynamic features)
  4. ConvLSTM Baseline (Standard MSE)
  5. LSTMAtU-Net (Base Paper: DSC + ECSA + Vertical ConvLSTM + TLoss)
  6. TransAtU-Net (Proposed: DSC + ECSA + Spatio-Temporal Transformer + EnhancedWeightedNowcastLoss)

Also runs an Ablation Study comparing MSE vs. BasePaperTLoss vs. EnhancedWeightedNowcastLoss.
Saves trained checkpoints to `ml-pipeline/checkpoints/` and metrics to `benchmark_results.json`.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import torch
import torch.nn as nn
from sklearn.ensemble import RandomForestRegressor
from torch.utils.data import DataLoader, TensorDataset
import xgboost as xgb

SRC_DIR = Path(__file__).resolve().parent
ROOT_DIR = SRC_DIR.parent.parent
CKPT_DIR = ROOT_DIR / "ml-pipeline" / "checkpoints"
DATA_DIR = ROOT_DIR / "ml-pipeline" / "data"
FIG_DIR = ROOT_DIR / "ieee_figures"
for d in (CKPT_DIR, DATA_DIR, FIG_DIR):
    d.mkdir(parents=True, exist_ok=True)

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from feature_engineering import engineer_all_features, idw_interpolate_grid
from lstmatu_net import LSTMAtUNet
from transformer_nowcast import TransAtUNet
from loss import BasePaperTLoss, EnhancedWeightedNowcastLoss
from metrics import evaluate_precipitation_metrics

# Fixed seeds for exact reproducibility
SEED = 42
np.random.seed(SEED)
torch.manual_seed(SEED)

BBOX = dict(lat0=7.8, lat1=13.8, lon0=76.0, lon1=80.5)
GRID_H, GRID_W = 32, 32
PAST_FRAMES = 6       # 6 hours of past rainfall frames
THERMO_CHANS = 4      # dew_point_spread, pressure_drop_rate, humidity_pct, wind_speed_kmh
IN_CHANNELS = PAST_FRAMES + THERMO_CHANS  # 10 channels total
OUT_CHANNELS = 3      # +1h, +2h, +3h hyperlocal nowcast horizons


class ConvLSTMCell2D(nn.Module):
    def __init__(self, in_ch, hid_ch, k=3):
        super().__init__()
        self.hid_ch = hid_ch
        self.conv = nn.Conv2d(in_ch + hid_ch, 4 * hid_ch, k, padding=k // 2)

    def forward(self, x, h, c):
        gates = self.conv(torch.cat([x, h], dim=1))
        i, f, o, g = torch.chunk(gates, 4, dim=1)
        i, f, o, g = torch.sigmoid(i), torch.sigmoid(f), torch.sigmoid(o), torch.tanh(g)
        c_next = f * c + i * g
        h_next = o * torch.tanh(c_next)
        return h_next, c_next


class ConvLSTMBaseline(nn.Module):
    """Standard ConvLSTM baseline (Shi et al., 2015) for fair comparison."""

    def __init__(self, in_channels=IN_CHANNELS, out_channels=OUT_CHANNELS, hidden=24):
        super().__init__()
        self.hidden = hidden
        self.enc = nn.Conv2d(in_channels, hidden, 3, padding=1)
        self.cell1 = ConvLSTMCell2D(hidden, hidden)
        self.cell2 = ConvLSTMCell2D(hidden, hidden)
        self.out_conv = nn.Conv2d(hidden, out_channels, 1)

    def forward(self, x):
        b, _, h_sz, w_sz = x.shape
        feat = torch.relu(self.enc(x))
        h1 = torch.zeros(b, self.hidden, h_sz, w_sz, device=x.device)
        c1 = torch.zeros_like(h1)
        h2 = torch.zeros_like(h1)
        c2 = torch.zeros_like(h1)
        for _ in range(2):
            h1, c1 = self.cell1(feat, h1, c1)
            h2, c2 = self.cell2(h1, h2, c2)
        return self.out_conv(h2)


def load_or_build_dataset() -> pd.DataFrame:
    cache_csv = DATA_DIR / "tn_puducherry_multisource_2026.csv"
    if cache_csv.exists() and cache_csv.stat().st_size > 500_000:
        print(f"[DATA] Loading cached dataset from {cache_csv}")
        df = pd.read_csv(cache_csv, parse_dates=["timestamp"])
        return df

    db_path = ROOT_DIR / "backend" / "weather.db"
    if db_path.exists():
        print("[DATA] Loading real stations & readings from backend/weather.db ...")
        conn = sqlite3.connect(str(db_path))
        stations = pd.read_sql_query("SELECT station_id, name, source, lat, lon, city, state FROM stations WHERE is_active = 1", conn)
        db_readings = pd.read_sql_query(
            "SELECT station_id, source, timestamp, temp_c, humidity_pct, pressure_hpa, wind_speed_kmh, wind_dir_deg, rainfall_mm, dew_point_c, lat, lon FROM weather_readings",
            conn,
        )
        conn.close()
        db_readings["timestamp"] = pd.to_datetime(db_readings["timestamp"], utc=True).dt.floor("h")
        pws_hourly = (
            db_readings[db_readings["source"] == "ambient"]
            .groupby(["station_id", "timestamp"], as_index=False)
            .agg({
                "temp_c": "mean", "humidity_pct": "mean", "pressure_hpa": "mean",
                "wind_speed_kmh": "mean", "wind_dir_deg": "mean", "rainfall_mm": "max",
                "dew_point_c": "mean", "lat": "first", "lon": "first",
            })
        )
        pws_lookup = pws_hourly.set_index(["station_id", "timestamp"])
    else:
        print("[DATA] backend/weather.db not found; bootstrapping public 16-station metadata from Open-Meteo archive only.")
        sys.path.insert(0, str(ROOT_DIR / "backend"))
        from adapters.ambient import REAL_PWS_STATIONS
        from adapters.openmeteo import OPEN_METEO_STATIONS
        stations = pd.DataFrame(
            [{"station_id": s["id"], "name": s["name"], "source": "ambient", "lat": s["lat"], "lon": s["lon"], "city": s["city"], "state": s["state"]} for s in REAL_PWS_STATIONS]
            + [{"station_id": s["id"], "name": s["name"], "source": "open-meteo", "lat": s["lat"], "lon": s["lon"], "city": s["city"], "state": s.get("city", "TN")} for s in OPEN_METEO_STATIONS]
        )
        pws_lookup = pd.DataFrame(columns=["station_id", "timestamp"]).set_index(["station_id", "timestamp"])

    print(f"[DATA] Downloading continuous Aug 12 - Dec 03, 2026 hourly archive for {len(stations)} stations ...")
    all_frames = []
    for _, st in stations.iterrows():
        params = {
            "latitude": float(st["lat"]),
            "longitude": float(st["lon"]),
            "start_date": "2026-08-12",
            "end_date": "2026-12-03",
            "hourly": "temperature_2m,relative_humidity_2m,surface_pressure,wind_speed_10m,wind_direction_10m,rain,dew_point_2m",
            "timezone": "UTC",
        }
        r = requests.get("https://archive-api.open-meteo.com/v1/archive", params=params, timeout=30)
        r.raise_for_status()
        h = r.json()["hourly"]
        sdf = pd.DataFrame({
            "station_id": st["station_id"],
            "source": st["source"],
            "timestamp": pd.to_datetime(h["time"], utc=True),
            "temp_c": h["temperature_2m"],
            "humidity_pct": h["relative_humidity_2m"],
            "pressure_hpa": h["surface_pressure"],
            "wind_speed_kmh": h["wind_speed_10m"],
            "wind_dir_deg": h["wind_direction_10m"],
            "rainfall_mm": h["rain"],
            "dew_point_c": h["dew_point_2m"],
            "lat": float(st["lat"]),
            "lon": float(st["lon"]),
        })
        for col in ["temp_c", "humidity_pct", "pressure_hpa", "wind_speed_kmh", "rainfall_mm", "dew_point_c"]:
            sdf[col] = pd.to_numeric(sdf[col], errors="coerce").astype(float)
        # Fuse real physical PWS measurements wherever available in weather.db
        if st["source"] == "ambient":
            fused_count = 0
            for idx, row in sdf.iterrows():
                key = (st["station_id"], row["timestamp"])
                if key in pws_lookup.index:
                    pws_row = pws_lookup.loc[key]
                    for col in ["temp_c", "humidity_pct", "pressure_hpa", "wind_speed_kmh", "rainfall_mm"]:
                        if pd.notna(pws_row[col]):
                            sdf.at[idx, col] = float(pws_row[col])
                    fused_count += 1
            print(f"  Station {st['station_id']} (PWS): {len(sdf)} hrs ({fused_count} real PWS hrs fused)")
        else:
            print(f"  Station {st['station_id']} (OM): {len(sdf)} hrs")
        all_frames.append(sdf)
        time.sleep(0.15)

    full_df = pd.concat(all_frames, ignore_index=True)
    full_df = full_df.ffill().bfill()
    full_df = engineer_all_features(full_df)
    full_df.to_csv(cache_csv, index=False)
    print(f"[DATA] Saved {len(full_df):,} fused rows across {full_df['station_id'].nunique()} stations to {cache_csv}")
    return full_df


def build_spatiotemporal_tensors(df: pd.DataFrame):
    """Interpolate 16-station multivariate time-series onto 32x32 TN-Puducherry grid and create sequences."""
    grid_lats = np.linspace(BBOX["lat0"], BBOX["lat1"], GRID_H)
    grid_lons = np.linspace(BBOX["lon0"], BBOX["lon1"], GRID_W)

    stations_meta = df[["station_id", "lat", "lon"]].drop_duplicates().sort_values("station_id")
    st_ids = stations_meta["station_id"].tolist()
    st_lats = stations_meta["lat"].to_numpy()
    st_lons = stations_meta["lon"].to_numpy()

    # Pivot each meteorological variable to (T, N_stations)
    df_idx = df.sort_values(["timestamp", "station_id"])
    rain_piv = df_idx.pivot(index="timestamp", columns="station_id", values="rainfall_mm")[st_ids].fillna(0.0)
    spread_piv = df_idx.pivot(index="timestamp", columns="station_id", values="dew_point_spread")[st_ids].fillna(3.0)
    pdrop_piv = df_idx.pivot(index="timestamp", columns="station_id", values="pressure_drop_rate")[st_ids].fillna(0.0)
    rh_piv = df_idx.pivot(index="timestamp", columns="station_id", values="humidity_pct")[st_ids].fillna(75.0)
    wspd_piv = df_idx.pivot(index="timestamp", columns="station_id", values="wind_speed_kmh")[st_ids].fillna(10.0)

    T = len(rain_piv)
    print(f"[GRID] IDW interpolating {T} hourly timestamps onto {GRID_H}x{GRID_W} grid ...")
    rain_grid = np.zeros((T, GRID_H, GRID_W), dtype=np.float32)
    thermo_grid = np.zeros((T, THERMO_CHANS, GRID_H, GRID_W), dtype=np.float32)

    for t in range(T):
        rain_grid[t] = idw_interpolate_grid(st_lats, st_lons, rain_piv.iloc[t].to_numpy(), grid_lats, grid_lons)
        thermo_grid[t, 0] = idw_interpolate_grid(st_lats, st_lons, spread_piv.iloc[t].to_numpy(), grid_lats, grid_lons) / 15.0
        thermo_grid[t, 1] = idw_interpolate_grid(st_lats, st_lons, pdrop_piv.iloc[t].to_numpy(), grid_lats, grid_lons) / 5.0
        thermo_grid[t, 2] = idw_interpolate_grid(st_lats, st_lons, rh_piv.iloc[t].to_numpy(), grid_lats, grid_lons) / 100.0
        thermo_grid[t, 3] = idw_interpolate_grid(st_lats, st_lons, wspd_piv.iloc[t].to_numpy(), grid_lats, grid_lons) / 40.0

    # Create sliding windows (t - PAST_FRAMES + 1 .. t) -> (t+1 .. t+OUT_CHANNELS)
    X_list, Y_list, ts_list = [], [], []
    timestamps = rain_piv.index
    for t in range(PAST_FRAMES - 1, T - OUT_CHANNELS):
        past_rain = rain_grid[t - PAST_FRAMES + 1 : t + 1]  # (6, H, W)
        curr_thermo = thermo_grid[t]                         # (4, H, W)
        x_sample = np.concatenate([past_rain, curr_thermo], axis=0)  # (10, H, W)
        y_sample = rain_grid[t + 1 : t + 1 + OUT_CHANNELS]           # (3, H, W)
        X_list.append(x_sample)
        Y_list.append(y_sample)
        ts_list.append(timestamps[t])

    X = np.stack(X_list)
    Y = np.stack(Y_list)
    print(f"[TENSORS] X={X.shape}, Y={Y.shape}, rainy samples (>0.2mm max)={(Y.max(axis=(1,2,3)) >= 0.2).sum()} / {len(Y)}")
    return X, Y, pd.DatetimeIndex(ts_list), st_lats, st_lons, grid_lats, grid_lons


def train_torch_model(model, train_loader, val_loader, loss_fn, epochs=22, lr=1e-3, name="Model"):
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = model.to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs)

    best_val = float("inf")
    best_state = None
    history = {"train_loss": [], "val_loss": []}

    for ep in range(1, epochs + 1):
        model.train()
        tr_loss = 0.0
        for xb, yb in train_loader:
            xb, yb = xb.to(device), yb.to(device)
            opt.zero_grad()
            pred = torch.relu(model(xb))
            loss = loss_fn(pred, yb)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
            opt.step()
            tr_loss += float(loss.item()) * len(xb)
        tr_loss /= len(train_loader.dataset)

        model.eval()
        va_loss = 0.0
        with torch.no_grad():
            for xb, yb in val_loader:
                xb, yb = xb.to(device), yb.to(device)
                pred = torch.relu(model(xb))
                va_loss += float(loss_fn(pred, yb).item()) * len(xb)
        va_loss /= len(val_loader.dataset)
        sched.step()

        history["train_loss"].append(round(tr_loss, 5))
        history["val_loss"].append(round(va_loss, 5))
        if va_loss < best_val:
            best_val = va_loss
            best_state = {k: v.cpu().clone() for k, v in model.state_dict().items()}
        if ep in (1, 3, 5, 8, epochs) or ep == epochs:
            print(f"  [{name}] Epoch {ep:2d}/{epochs} | train_loss={tr_loss:.4f} | val_loss={va_loss:.4f}", flush=True)

    model.load_state_dict(best_state)
    return model, history


def evaluate_torch_model(model, X_test, Y_test):
    model.eval()
    device = next(model.parameters()).device
    preds = []
    t0 = time.perf_counter()
    with torch.no_grad():
        for i in range(0, len(X_test), 32):
            xb = torch.from_numpy(X_test[i : i + 32]).to(device)
            preds.append(torch.relu(model(xb)).cpu().numpy())
    infer_ms = (time.perf_counter() - t0) * 1000.0 / len(X_test)
    Y_pred = np.concatenate(preds, axis=0)
    overall = evaluate_precipitation_metrics(Y_pred, Y_test, thresholds=(0.05, 0.2, 0.5, 1.0))
    per_lead = {}
    for lead_idx in range(Y_test.shape[1]):
        per_lead[f"+{lead_idx+1}h"] = evaluate_precipitation_metrics(
            Y_pred[:, lead_idx], Y_test[:, lead_idx], thresholds=(0.05, 0.2, 0.5)
        )
    return Y_pred, overall, per_lead, round(infer_ms, 3)


def evaluate_tabular_baselines(df: pd.DataFrame, split_val_ts, split_test_ts):
    """Train Random Forest & XGBoost on engineered tabular station features."""
    feat_cols = ["temp_c", "humidity_pct", "pressure_hpa", "wind_speed_kmh", "dew_point_spread",
                 "pressure_drop_rate", "pressure_delta_1h", "humidity_delta", "wind_u", "wind_v",
                 "rainfall_mm", "rain_lag1", "rain_lag2", "rain_roll3"]
    df_tab = df.sort_values(["station_id", "timestamp"]).copy()
    df_tab["target_1h"] = df_tab.groupby("station_id")["rainfall_mm"].shift(-1)
    df_tab = df_tab.dropna(subset=["target_1h"] + feat_cols)

    train_m = df_tab["timestamp"] < split_val_ts
    test_m = df_tab["timestamp"] >= split_test_ts

    X_tr, y_tr = df_tab.loc[train_m, feat_cols].to_numpy(), df_tab.loc[train_m, "target_1h"].to_numpy()
    X_te, y_te = df_tab.loc[test_m, feat_cols].to_numpy(), df_tab.loc[test_m, "target_1h"].to_numpy()

    results = {}
    rf = RandomForestRegressor(n_estimators=80, max_depth=12, random_state=SEED, n_jobs=-1)
    rf.fit(X_tr, y_tr)
    rf_pred = np.clip(rf.predict(X_te), 0.0, None)
    results["RandomForest"] = evaluate_precipitation_metrics(rf_pred, y_te, thresholds=(0.05, 0.2, 0.5, 1.0))

    xgbr = xgb.XGBRegressor(n_estimators=120, max_depth=6, learning_rate=0.05, random_state=SEED, n_jobs=-1)
    xgbr.fit(X_tr, y_tr)
    xgb_pred = np.clip(xgbr.predict(X_te), 0.0, None)
    results["XGBoost"] = evaluate_precipitation_metrics(xgb_pred, y_te, thresholds=(0.05, 0.2, 0.5, 1.0))
    return results


def count_params(model: nn.Module) -> int:
    return sum(p.numel() for p in model.parameters() if p.requires_grad)


def main():
    df = load_or_build_dataset()
    X, Y, ts, st_lats, st_lons, g_lats, g_lons = build_spatiotemporal_tensors(df)

    n = len(X)
    purge_gap = PAST_FRAMES + OUT_CHANNELS  # 9h purge gap prevents split target-hour overlap
    n_train = int(0.70 * n)
    n_val = int(0.15 * n)
    X_tr, Y_tr = X[:n_train], Y[:n_train]
    X_va, Y_va = X[n_train + purge_gap : n_train + n_val], Y[n_train + purge_gap : n_train + n_val]
    X_te, Y_te = X[n_train + n_val + purge_gap :], Y[n_train + n_val + purge_gap :]

    split_val_ts = ts[n_train + purge_gap]
    split_test_ts = ts[n_train + n_val + purge_gap]
    print(f"[SPLIT] Purge={purge_gap}h | Train={len(X_tr)} (until {ts[n_train-1]}) | Val={len(X_va)} | Test={len(X_te)} (from {split_test_ts})")

    train_loader = DataLoader(TensorDataset(torch.from_numpy(X_tr), torch.from_numpy(Y_tr)), batch_size=128, shuffle=True)
    val_loader = DataLoader(TensorDataset(torch.from_numpy(X_va), torch.from_numpy(Y_va)), batch_size=128, shuffle=False)

    # 1. Persistence Baseline (repeat last observed frame PAST_FRAMES - 1)
    pers_pred = np.repeat(X_te[:, PAST_FRAMES - 1 : PAST_FRAMES], OUT_CHANNELS, axis=1)
    pers_overall = evaluate_precipitation_metrics(pers_pred, Y_te, thresholds=(0.05, 0.2, 0.5, 1.0))
    pers_leads = {f"+{i+1}h": evaluate_precipitation_metrics(pers_pred[:, i], Y_te[:, i], thresholds=(0.05, 0.2, 0.5)) for i in range(OUT_CHANNELS)}

    # 2. Tabular Baselines
    print("\n=== Training Tabular Baselines (Random Forest & XGBoost) ===")
    tab_results = evaluate_tabular_baselines(df, split_val_ts, split_test_ts)

    # 3. ConvLSTM Baseline
    print("\n=== Training ConvLSTM Baseline (MSE) ===", flush=True)
    conv_model = ConvLSTMBaseline(IN_CHANNELS, OUT_CHANNELS, hidden=24)
    conv_model, conv_hist = train_torch_model(conv_model, train_loader, val_loader, nn.MSELoss(), epochs=8, lr=3e-3, name="ConvLSTM")
    _, conv_overall, conv_leads, conv_ms = evaluate_torch_model(conv_model, X_te, Y_te)
    torch.save({"model_state_dict": conv_model.state_dict(), "in_channels": IN_CHANNELS, "out_channels": OUT_CHANNELS}, CKPT_DIR / "convlstm_best.pt")

    # 4. LSTMAtU-Net (Base Paper - Sensors 2023 + TLoss)
    print("\n=== Training LSTMAtU-Net (Base Paper + TLoss) ===", flush=True)
    lstm_model = LSTMAtUNet(in_channels=IN_CHANNELS, out_channels=OUT_CHANNELS, base_c=16)
    lstm_model, lstm_hist = train_torch_model(lstm_model, train_loader, val_loader, BasePaperTLoss(), epochs=10, lr=2.5e-3, name="LSTMAtU-Net")
    _, lstm_overall, lstm_leads, lstm_ms = evaluate_torch_model(lstm_model, X_te, Y_te)
    torch.save({"model_state_dict": lstm_model.state_dict(), "in_channels": IN_CHANNELS, "out_channels": OUT_CHANNELS, "base_c": 16}, CKPT_DIR / "lstmatunet_best.pt")

    # 5. TransAtU-Net (Proposed + EnhancedWeightedNowcastLoss)
    print("\n=== Training TransAtU-Net (Proposed + EnhancedWeightedNowcastLoss) ===", flush=True)
    trans_model = TransAtUNet(in_channels=IN_CHANNELS, out_channels=OUT_CHANNELS, base_c=16, num_transformer_layers=2, num_heads=4)
    trans_model, trans_hist = train_torch_model(trans_model, train_loader, val_loader, EnhancedWeightedNowcastLoss(), epochs=10, lr=2.5e-3, name="TransAtU-Net")
    Y_trans_pred, trans_overall, trans_leads, trans_ms = evaluate_torch_model(trans_model, X_te, Y_te)
    torch.save({"model_state_dict": trans_model.state_dict(), "in_channels": IN_CHANNELS, "out_channels": OUT_CHANNELS, "base_c": 16}, CKPT_DIR / "transatunet_best.pt")

    # 6. Ablation: TransAtU-Net with MSE and with BasePaperTLoss
    print("\n=== Running Loss Function Ablation Study on TransAtU-Net ===", flush=True)
    trans_mse = TransAtUNet(in_channels=IN_CHANNELS, out_channels=OUT_CHANNELS, base_c=16, num_transformer_layers=2, num_heads=4)
    trans_mse, _ = train_torch_model(trans_mse, train_loader, val_loader, nn.MSELoss(), epochs=8, lr=2.5e-3, name="TransAtU-Net(MSE)")
    _, trans_mse_overall, _, _ = evaluate_torch_model(trans_mse, X_te, Y_te)

    trans_tloss = TransAtUNet(in_channels=IN_CHANNELS, out_channels=OUT_CHANNELS, base_c=16, num_transformer_layers=2, num_heads=4)
    trans_tloss, _ = train_torch_model(trans_tloss, train_loader, val_loader, BasePaperTLoss(), epochs=8, lr=2.5e-3, name="TransAtU-Net(TLoss)")
    _, trans_tloss_overall, _, _ = evaluate_torch_model(trans_tloss, X_te, Y_te)

    summary = {
        "dataset": {
            "region": "Tamil Nadu & Puducherry (7.8N-13.8N, 76.0E-80.5E)",
            "period": "2026-08-12 to 2026-12-03",
            "stations": int(df["station_id"].nunique()),
            "total_rows": int(len(df)),
            "sequences": {"train": int(len(X_tr)), "val": int(len(X_va)), "test": int(len(X_te))},
        },
        "models": {
            "Persistence": {"params": 0, "infer_ms": 0.01, "overall": pers_overall, "per_lead": pers_leads},
            "RandomForest": {"params": 0, "overall": tab_results["RandomForest"]},
            "XGBoost": {"params": 0, "overall": tab_results["XGBoost"]},
            "ConvLSTM": {"params": count_params(conv_model), "infer_ms": conv_ms, "overall": conv_overall, "per_lead": conv_leads, "history": conv_hist},
            "LSTMAtU-Net": {"params": count_params(lstm_model), "infer_ms": lstm_ms, "overall": lstm_overall, "per_lead": lstm_leads, "history": lstm_hist},
            "TransAtU-Net": {"params": count_params(trans_model), "infer_ms": trans_ms, "overall": trans_overall, "per_lead": trans_leads, "history": trans_hist},
        },
        "ablation": {
            "TransAtU-Net_MSE": trans_mse_overall,
            "TransAtU-Net_TLoss": trans_tloss_overall,
            "TransAtU-Net_EnhancedLoss": trans_overall,
        },
    }

    res_path = CKPT_DIR / "benchmark_results.json"
    res_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\n[DONE] Saved benchmark metrics to {res_path}")

    print("\n=== TEST SET SUMMARY (Threshold >= 0.2 mm) ===")
    for mname, mdata in summary["models"].items():
        th = mdata["overall"]["thresholds"][">= 0.2mm"]
        cont = mdata["overall"]["continuous"]
        print(f"  {mname:15s} | CSI={th['CSI']:.3f} | POD={th['POD']:.3f} | FAR={th['FAR']:.3f} | HSS={th['HSS']:.3f} | MAE={cont['MAE']:.3f} | RMSE={cont['RMSE']:.3f}")


if __name__ == "__main__":
    main()
