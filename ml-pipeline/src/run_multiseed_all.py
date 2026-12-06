"""Reproducible 3-seed purged-split evaluation for ConvLSTM, LSTMAtU-Net, and TransAtU-Net.

Runs seeds [42, 123, 777] with 9h purge gaps across both Train->Val and Val->Test
boundaries (Train=1,909, Val=400, Test=401) using identical hyperparameters to train.py.
Reuses the completed TransAtU-Net 3-seed run in multiseed_transatunet.json when present
and runs ConvLSTM (8 epochs) and LSTMAtU-Net (10 epochs) across all 3 seeds.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader, TensorDataset

SRC_DIR = Path(__file__).resolve().parent
CKPT_DIR = SRC_DIR.parent / "checkpoints"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import train
from lstmatu_net import LSTMAtUNet
from loss import BasePaperTLoss
from metrics import evaluate_precipitation_metrics


def set_seed(seed: int) -> None:
    np.random.seed(seed)
    torch.manual_seed(seed)


def dry_tensor() -> torch.Tensor:
    dx = torch.zeros(1, train.IN_CHANNELS, train.GRID_H, train.GRID_W)
    dx[0, 6] = 10.0 / 15.0
    dx[0, 8] = 0.50
    dx[0, 9] = 10.0 / 40.0
    return dx


def summarize(runs: list[dict], branch: str) -> dict:
    keys = list(runs[0][branch].keys())
    out = {}
    for k in keys:
        vals = [r[branch][k] for r in runs]
        out[k] = {
            "mean": round(float(np.mean(vals)), 4),
            "sd": round(float(np.std(vals, ddof=1)), 4),
        }
    return out


def eval_split(model: nn.Module, X_te: np.ndarray, Y_te: np.ndarray, debias: bool = True) -> tuple[dict, dict, float]:
    model.eval()
    preds = []
    with torch.no_grad():
        for i in range(0, len(X_te), 64):
            xb = torch.from_numpy(X_te[i : i + 64])
            preds.append(torch.relu(model(xb)).numpy())
    raw_p = np.concatenate(preds, axis=0)
    m_raw = evaluate_precipitation_metrics(raw_p, Y_te, thresholds=(0.2, 1.0))
    raw_d = {
        "CSI_02": round(m_raw["thresholds"][">= 0.2mm"]["CSI"], 4),
        "POD_02": round(m_raw["thresholds"][">= 0.2mm"]["POD"], 4),
        "FAR_02": round(m_raw["thresholds"][">= 0.2mm"]["FAR"], 4),
        "HSS_02": round(m_raw["thresholds"][">= 0.2mm"]["HSS"], 4),
        "POD_10": round(m_raw["thresholds"][">= 1.0mm"]["POD"], 4),
        "RMSE": round(m_raw["continuous"]["RMSE"], 4),
    }
    b_mean = 0.0
    deb_d = dict(raw_d)
    if debias:
        with torch.no_grad():
            b = torch.relu(model(dry_tensor())).numpy()
        b_mean = round(float(b.mean()), 4)
        deb_p = np.clip(raw_p - b, 0.0, None)
        m_deb = evaluate_precipitation_metrics(deb_p, Y_te, thresholds=(0.2, 1.0))
        deb_d = {
            "CSI_02": round(m_deb["thresholds"][">= 0.2mm"]["CSI"], 4),
            "POD_02": round(m_deb["thresholds"][">= 0.2mm"]["POD"], 4),
            "FAR_02": round(m_deb["thresholds"][">= 0.2mm"]["FAR"], 4),
            "HSS_02": round(m_deb["thresholds"][">= 0.2mm"]["HSS"], 4),
            "POD_10": round(m_deb["thresholds"][">= 1.0mm"]["POD"], 4),
            "RMSE": round(m_deb["continuous"]["RMSE"], 4),
        }
    return raw_d, deb_d, b_mean


def train_one(model_fn, loss_fn, X_tr, Y_tr, X_va, Y_va, X_te, Y_te, seed: int, epochs: int, lr: float, debias: bool, label: str) -> dict:
    set_seed(seed)
    tr_loader = DataLoader(TensorDataset(torch.from_numpy(X_tr), torch.from_numpy(Y_tr)), batch_size=128, shuffle=True)
    va_loader = DataLoader(TensorDataset(torch.from_numpy(X_va), torch.from_numpy(Y_va)), batch_size=128, shuffle=False)
    model = model_fn()
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs)
    best_val, best_ep, best_state = float("inf"), 1, None
    t0 = time.perf_counter()
    for ep in range(1, epochs + 1):
        model.train()
        for xb, yb in tr_loader:
            opt.zero_grad()
            loss = loss_fn(torch.relu(model(xb)), yb)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
            opt.step()
        model.eval()
        va_loss = 0.0
        with torch.no_grad():
            for xb, yb in va_loader:
                va_loss += float(loss_fn(torch.relu(model(xb)), yb).item()) * len(xb)
        va_loss /= len(X_va)
        sched.step()
        if va_loss < best_val:
            best_val = va_loss
            best_ep = ep
            best_state = {k: v.cpu().clone() for k, v in model.state_dict().items()}
    wall = round(time.perf_counter() - t0, 1)
    model.load_state_dict(best_state)
    raw_d, deb_d, b_mean = eval_split(model, X_te, Y_te, debias=debias)
    print(f"[{label} seed={seed}] ep={best_ep} wall={wall}s | raw CSI={raw_d['CSI_02']} | deb CSI={deb_d['CSI_02']} POD={deb_d['POD_02']} RMSE={deb_d['RMSE']}", flush=True)
    return {"seed": seed, "best_epoch": best_ep, "wall_s": wall, "b_dry_mean": b_mean, "raw": raw_d, "deb": deb_d}


def main():
    torch.set_num_threads(8)
    seeds = [42, 123, 777]
    df = train.load_or_build_dataset()
    X, Y, ts, *_ = train.build_spatiotemporal_tensors(df)
    n = len(X)
    pg = train.PAST_FRAMES + train.OUT_CHANNELS
    n_tr, n_va = int(0.70 * n), int(0.15 * n)
    X_tr, Y_tr = X[:n_tr], Y[:n_tr]
    X_va, Y_va = X[n_tr + pg : n_tr + n_va], Y[n_tr + pg : n_tr + n_va]
    X_te, Y_te = X[n_tr + n_va + pg :], Y[n_tr + n_va + pg :]

    out_path = CKPT_DIR / "multiseed_all.json"
    results = {
        "seeds": seeds,
        "purged_splits": {"gap_h": pg, "train": len(X_tr), "val": len(X_va), "test": len(X_te)},
        "models": {},
    }
    trans_path = CKPT_DIR / "multiseed_transatunet.json"
    if trans_path.exists():
        td = json.loads(trans_path.read_text(encoding="utf-8"))
        results["models"]["TransAtU-Net"] = {
            "runs": td["runs"],
            "raw_mean_sd": summarize(td["runs"], "raw"),
            "deb_mean_sd": td["deb_mean_sd"],
        }

    conv_runs = [
        train_one(lambda: train.ConvLSTMBaseline(10, 3, 24), nn.MSELoss(), X_tr, Y_tr, X_va, Y_va, X_te, Y_te, s, 8, 3e-3, False, "ConvLSTM")
        for s in seeds
    ]
    results["models"]["ConvLSTM"] = {"runs": conv_runs, "raw_mean_sd": summarize(conv_runs, "raw")}
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")

    lstm_runs = [
        train_one(lambda: LSTMAtUNet(10, 3, 16), BasePaperTLoss(), X_tr, Y_tr, X_va, Y_va, X_te, Y_te, s, 10, 2.5e-3, True, "LSTMAtU-Net")
        for s in seeds
    ]
    results["models"]["LSTMAtU-Net"] = {"runs": lstm_runs, "raw_mean_sd": summarize(lstm_runs, "raw"), "deb_mean_sd": summarize(lstm_runs, "deb")}
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print("Saved 3-seed benchmark for all models to", out_path, flush=True)


if __name__ == "__main__":
    main()
