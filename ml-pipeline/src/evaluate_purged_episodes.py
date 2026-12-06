"""Recompute non-overlapping 9h-episode statistics on the purged N=401 test split.

Computes descriptive summaries, Friedman tests, two-sided Holm-Bonferroni Wilcoxon
signed-rank tests (W = min(W+, W-), zero differences dropped via zero_method='wilcox'),
and 9-offset stride sensitivity (offsets 0..8) for:
  - pod_02:   wet-episode POD (>= 0.2 mm/h), excluding zero-rain episodes
  - pod_10:   heavy-episode POD (>= 1.0 mm/h), excluding non-heavy episodes
  - rmse_rain: conditional rainy-episode RMSE (same N_wet subset as pod_02)
  - rmse_all:  unconditional all-episode RMSE (all 45/44 sampled episodes, including dry)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np
import torch
from scipy.stats import friedmanchisquare, rankdata, wilcoxon

SRC_DIR = Path(__file__).resolve().parent
CKPT_DIR = SRC_DIR.parent / "checkpoints"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import train
from lstmatu_net import LSTMAtUNet
from metrics import evaluate_precipitation_metrics
from transformer_nowcast import TransAtUNet


def load_checkpoint(cls_fn, ckpt_path: Path) -> torch.nn.Module:
    state = torch.load(ckpt_path, map_location="cpu", weights_only=True)
    if isinstance(state, dict) and "model_state_dict" in state:
        state = state["model_state_dict"]
    model = cls_fn()
    model.load_state_dict(state)
    model.eval()
    return model


def build_synthetic_dry_tensor() -> torch.Tensor:
    dx = torch.zeros(1, train.IN_CHANNELS, train.GRID_H, train.GRID_W)
    dx[0, 6] = 10.0 / 15.0  # T - Td = 10 C
    dx[0, 8] = 0.50         # RH = 50%
    dx[0, 9] = 10.0 / 40.0  # |V| = 10 km/h
    return dx


def compute_optical_flow(X_te: np.ndarray) -> np.ndarray:
    n = len(X_te)
    yy, xx = np.mgrid[0:32, 0:32].astype(np.float32)
    u8 = lambda z: (np.clip(z, 0, 60) / 60.0 * 255.0).astype(np.uint8)
    out = []
    for i in range(n):
        prev_f, curr_f = X_te[i, 4], X_te[i, 5]
        fl = cv2.calcOpticalFlowFarneback(u8(prev_f), u8(curr_f), None, 0.5, 3, 21, 3, 5, 1.1, 0)
        dx_f = np.clip(fl[..., 0], -4.0, 4.0)
        dy_f = np.clip(fl[..., 1], -4.0, 4.0)
        out.append(
            np.stack(
                [
                    np.clip(
                        cv2.remap(
                            curr_f.astype(np.float32),
                            xx - dx_f * h,
                            yy - dy_f * h,
                            cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_REPLICATE,
                        ),
                        0.0,
                        None,
                    )
                    for h in range(1, 4)
                ],
                axis=0,
            )
        )
    return np.stack(out, axis=0)


def main() -> None:
    df = train.load_or_build_dataset()
    X, Y, *_ = train.build_spatiotemporal_tensors(df)
    pg = train.PAST_FRAMES + train.OUT_CHANNELS
    n_tr, n_va = int(0.70 * len(X)), int(0.15 * len(X))
    X_te, Y_te = X[n_tr + n_va + pg :], Y[n_tr + n_va + pg :]  # Purged N=401 [2327..2727]
    n_te = len(X_te)

    pers_p = np.repeat(X_te[:, 5:6], 3, axis=1)
    of_p = compute_optical_flow(X_te)

    dx = build_synthetic_dry_tensor()
    conv = load_checkpoint(lambda: train.ConvLSTMBaseline(), CKPT_DIR / "convlstm_best.pt")
    lstm = load_checkpoint(lambda: LSTMAtUNet(10, 3, 16), CKPT_DIR / "lstmatunet_best.pt")
    trans = load_checkpoint(lambda: TransAtUNet(10, 3, 16, num_transformer_layers=2, num_heads=4), CKPT_DIR / "transatunet_best.pt")

    with torch.no_grad():
        xt = torch.from_numpy(X_te)
        conv_p = torch.relu(conv(xt)).numpy()
        lstm_p = np.clip(torch.relu(lstm(xt)).numpy() - torch.relu(lstm(dx)).numpy(), 0.0, None)
        trans_p = np.clip(torch.relu(trans(xt)).numpy() - torch.relu(trans(dx)).numpy(), 0.0, None)

    preds_map = {
        "Persistence": pers_p,
        "OpticalFlow": of_p,
        "ConvLSTM_Raw": conv_p,
        "LSTMAtU-Net_Deb": lstm_p,
        "TransAtU-Net_Deb": trans_p,
    }

    w_metrics = {m: [] for m in preds_map}
    wet_flags, heavy_flags = [], []
    for i in range(n_te):
        yt = Y_te[i : i + 1]
        wet_flags.append(bool((yt >= 0.2).any()))
        heavy_flags.append(bool((yt >= 1.0).any()))
        for m, pr in preds_map.items():
            ev = evaluate_precipitation_metrics(pr[i : i + 1], yt, thresholds=(0.2, 1.0))
            w_metrics[m].append({
                "pod_02": float(ev["thresholds"][">= 0.2mm"]["POD"]),
                "pod_10": float(ev["thresholds"][">= 1.0mm"]["POD"]),
                "rmse": float(ev["continuous"]["RMSE"]),
            })

    def run_offset(offset: int) -> dict:
        idxs = list(range(offset, n_te, 9))
        wet_idx = [i for i in idxs if wet_flags[i]]
        hvy_idx = [i for i in idxs if heavy_flags[i]]
        out = {"offset": offset, "n_blocks": len(idxs), "n_wet": len(wet_idx), "n_heavy": len(hvy_idx)}
        for mk, sub_idx in [("pod_02", wet_idx), ("pod_10", hvy_idx), ("rmse_rain", wet_idx), ("rmse_all", idxs)]:
            vecs = {m: np.array([w_metrics[m][i]["rmse" if mk in ("rmse_rain", "rmse_all") else mk] for i in sub_idx]) for m in preds_map}
            chi2, fp = friedmanchisquare(*[vecs[m] for m in preds_map])
            desc = {}
            for m, v in vecs.items():
                q1, med, q3 = np.percentile(v, [25, 50, 75])
                desc[m] = {"mean": round(float(v.mean()), 3), "sd": round(float(v.std(ddof=1)), 3), "median": round(float(med), 3), "q1": round(float(q1), 2), "q3": round(float(q3), 2)}
            comps = ["LSTMAtU-Net_Deb", "ConvLSTM_Raw", "OpticalFlow", "Persistence"]
            raw_p, wil_out = {}, {}
            t_vec = vecs["TransAtU-Net_Deb"]
            for c in comps:
                diff = t_vec - vecs[c]
                nz = diff[diff != 0]
                stat = wilcoxon(t_vec, vecs[c], alternative="two-sided", zero_method="wilcox")
                n_nz = len(nz)
                tot = n_nz * (n_nz + 1) / 2.0 if n_nz > 0 else 1.0
                abs_r = rankdata(np.abs(nz)) if n_nz > 0 else np.array([])
                w_p = float(abs_r[nz > 0].sum()) if n_nz > 0 else 0.0
                w_m = float(abs_r[nz < 0].sum()) if n_nz > 0 else 0.0
                r_rb = (w_p - w_m) / tot if n_nz > 0 else 0.0
                raw_p[c] = float(stat.pvalue)
                wil_out[c] = {
                    "W": float(stat.statistic),
                    "n_nz": int(n_nz),
                    "mean_diff": float(diff.mean()),
                    "rank_biserial_r": float(r_rb),
                    "p_raw": float(stat.pvalue),
                }
            order = sorted(comps, key=lambda k: raw_p[k])
            prev_h = 0.0
            for rank_idx, c in enumerate(order):
                adj = min(1.0, max(prev_h, raw_p[c] * (len(comps) - rank_idx)))
                prev_h = adj
                wil_out[c]["p_holm"] = float(adj)
            out[mk] = {"friedman_chi2": float(chi2), "friedman_p": float(fp), "descriptives": desc, "wilcoxon": wil_out}
        return out

    off0 = run_offset(0)
    all_offs = [run_offset(o) for o in range(9)]
    pod_lstm_holm = [o["pod_02"]["wilcoxon"]["LSTMAtU-Net_Deb"]["p_holm"] for o in all_offs]
    pod_lstm_raw = [o["pod_02"]["wilcoxon"]["LSTMAtU-Net_Deb"]["p_raw"] for o in all_offs]
    rmse_lstm_holm = [o["rmse_rain"]["wilcoxon"]["LSTMAtU-Net_Deb"]["p_holm"] for o in all_offs]

    summary = {
        "n_test_purged": n_te,
        "offset0": off0,
        "sensitivity_9_offsets": {
            "n_blocks_range": [min(o["n_blocks"] for o in all_offs), max(o["n_blocks"] for o in all_offs)],
            "n_wet_range": [min(o["n_wet"] for o in all_offs), max(o["n_wet"] for o in all_offs)],
            "n_heavy_range": [min(o["n_heavy"] for o in all_offs), max(o["n_heavy"] for o in all_offs)],
            "pod_lstm_raw_lt05": sum(p < 0.05 for p in pod_lstm_raw),
            "pod_lstm_holm_lt05": sum(p < 0.05 for p in pod_lstm_holm),
            "pod_lstm_holm_range": [min(pod_lstm_holm), max(pod_lstm_holm)],
            "rmse_lstm_holm_lt05": sum(p < 0.05 for p in rmse_lstm_holm),
            "rmse_lstm_holm_range": [min(rmse_lstm_holm), max(rmse_lstm_holm)],
        },
    }
    out_p = CKPT_DIR / "purged_n401_stats.json"
    out_p.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"Saved {out_p} (Offset 0: N={off0['n_blocks']}, wet={off0['n_wet']}, heavy={off0['n_heavy']})")


if __name__ == "__main__":
    main()
