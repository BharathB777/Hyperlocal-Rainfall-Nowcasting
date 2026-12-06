# Coastal & Regional Rainfall Nowcasting Platform (Tamil Nadu & Puducherry)

> **Developed by Bharath B, Ariyan M, and Hemnnath G**  
> Department of Computer Science and Engineering, Sri Manakula Vinayagar Engineering College (Autonomous), Puducherry

An end-to-end meteorology and spatio-temporal deep learning platform for **+1h to +3h precipitation nowcasting** across **Tamil Nadu and Puducherry** (`7.8°N–13.8°N, 76.0°E–80.5°E`), combining multi-source surface ingestion (`Open-Meteo ERA5/IFS` + `Ambient Weather` Personal Weather Stations), experimental live `IMD` Doppler Weather Radar (`DWR`) compositing & optical-flow advection, PyTorch architectures (`TransAtU-Net`, `LSTMAtU-Net`, `ConvLSTM`), a `FastAPI` backend, and a `Next.js` dashboard.

> **Spatial Resolution Note:** Although the repository retains the original project title `Hyperlocal-Rainfall-Nowcasting`, offline IDW grids interpolate `16` surface nodes across `7.8°N–13.8°N, 76.0°E–80.5°E` onto `32×32` cells (`~15–21 km/px`), where historical targets derive `96.3%` from `ERA5/IFS` reanalysis/operational fill and `3.7%` from physical PWS observations. Live radar composites (`~2.2 km/px`) remain an unvalidated experimental prototype.

---

## Project Scope & Key Components

1. **Multi-Source Spatiotemporal Dataset & Purged Splits (`ml-pipeline/src/train.py`, `feature_engineering.py`)**:
   - Constructs `32×32` Inverse Distance Weighting (`IDW`, $p=2$) grids across `6` Ambient Weather PWS nodes (`Auroville/Puducherry`) and `10` Open-Meteo virtual nodes (`2,736` continuous hourly steps $\rightarrow$ `2,728` sliding `6h-in/3h-out` windows).
   - Enforces symmetric `9`-window boundary purging (`Train=1,909`, `Val=400`, `Test=401`), isolating pure `ERA5` (`N=329`) vs. `IFS`-targeted (`N=72`) windows.
2. **Deep Learning & Baseline Suite (`ml-pipeline/src/`)**:
   - **`TransAtU-Net`** (`transformer_nowcast.py`): Width-16 DSC encoder/decoder + channel-wise `ECSA` (`ecsa.py`) + 4-token spatial Multi-Head Self-Attention bottleneck (`1,816,431` parameters).
   - **`LSTMAtU-Net`** (`lstmatu_net.py`): Base-width-16 re-implementation (`7,317,362` parameters) with `VerticalConvLSTM` bottleneck and `BasePaperTLoss` (`loss.py`).
   - **Baselines**: `ConvLSTM` (`convlstm_baseline.py`, `85.4K` params), Farneback `Optical Flow` + `Persistence`, and `+1h` tabular `Random Forest` & `XGBoost`.
   - **Statistical & Ablation Scripts**: Three-seed `{42, 123, 777}` evaluation (`run_multiseed_all.py`) and purged `N=401` `45`-episode Friedman / Holm-Bonferroni Wilcoxon evaluation (`evaluate_purged_episodes.py`, covering wet `POD`, heavy `POD`, conditional rainy RMSE, unconditional all-episode RMSE, and offsets `0–8`).
3. **Experimental Live Radar Optical-Flow & 24h NWP Blend CLI (`rainnow.py`)**:
   - Composites live `6`-scan IMD DWR feeds (Chennai Pallikaranai `85 km`, Sriharikota `240 km`, Karaikal `250/500 km`, Kochi `250 km`, Thiruvananthapuram `2.0°` clipped to `125 km`) and weighted `24h` global NWP blends (`IFS`, `AIFS`, `GFS`, `ICON`, `GEM`, `GraphCast`) mapped across `2,054` India Post pincodes (`rainnow_data/pincodes.csv`).
4. **Full-Stack Web Platform (`backend/` & `web-app/`)**:
   - **`FastAPI` Backend (`backend/`)**: Async `SQLAlchemy` + `aiosqlite` persistence, background polling (`ingestion.py`), inference service, station analytics, Q&A (`ask_engine.py`), and social publishing hooks (`social_sync.py`).
   - **`Next.js` Frontend (`web-app/`)**: Interactive rainfall/radar maps (`ToggleRainfallMap.tsx`, `LiveRadarMap.tsx`), station dashboards, and pincode lookup (`PincodeLookup.tsx`).

---

## Repository Structure

```text
Hyperlocal-Rainfall-Nowcasting/
├── backend/                        # FastAPI service, adapters & ORM
│   ├── adapters/                   # Ambient PWS, Open-Meteo, and IMD adapters
│   ├── routers/                    # REST API routers (/weather, /forecast, etc.)
│   ├── ask_engine.py               # Weather query engine
│   ├── config.py                   # Pydantic environment settings
│   ├── database.py                 # Async SQLAlchemy + aiosqlite setup
│   ├── ingestion.py                # APScheduler background ingestion loop
│   ├── main.py                     # FastAPI entry point
│   ├── models.py                   # ORM table definitions
│   ├── schemas.py                  # Pydantic response schemas
│   ├── social_sync.py              # Automated alert/blog sync utilities
│   ├── .env.example                # Environment variable template (no secrets)
│   └── requirements.txt            # Backend Python dependencies
├── ml-pipeline/
│   ├── checkpoints/*.json          # Reproducible benchmark, ablation & test metrics
│   ├── requirements.txt            # ML pipeline Python dependencies
│   └── src/
│       ├── build_pincodes.py       # India Post / GeoNames TN+PY pincode builder
│       ├── convlstm_baseline.py    # 2D ConvLSTM baseline model
│       ├── ecmwf_downloader.py     # Open Data GRIB downloader utilities
│       ├── ecsa.py                 # Efficient Channel and Space Attention module
│       ├── evaluate_purged_episodes.py # Purged N=401 Friedman/Holm-Wilcoxon & offsets 0..8
│       ├── feature_engineering.py  # Thermodynamic features & IDW grid generator
│       ├── loss.py                 # BasePaperTLoss & EnhancedWeightedNowcastLoss
│       ├── lstmatu_net.py          # Width-16 LSTMAtU-Net model
│       ├── metrics.py              # CSI, POD, FAR, HSS, MAE, RMSE evaluators
│       ├── nowcast_service.py      # Inference & ECMWF blending service
│       ├── run_multiseed_all.py    # 3-seed {42,123,777} purged split runner
│       ├── train.py                # End-to-end training & purged benchmark script
│       ├── transformer_nowcast.py  # TransAtU-Net (DSC + ECSA + 4-token MHSA)
│       └── verify_models.py        # Unit tests for losses, metrics & forward passes
├── rainnow_data/
│   └── pincodes.csv                # Spatial centroids for 2,054 TN & Puducherry pincodes
├── web-app/                        # Next.js TypeScript frontend
│   ├── public/                     # Static icons & TN/Puducherry district GeoJSON
│   ├── src/                        # App Router pages & map/chart components
│   ├── package.json
│   └── tsconfig.json
├── rainnow.py                      # Standalone DWR composite, optical flow & CLI engine
├── LICENSE                         # MIT License
└── .gitignore                      # Excludes .env, *.db, *.pt, *.csv, and runtime caches
```

---

## Obtaining Data & Reproducing Benchmarks

### 1. Clone & Install ML Environment
```bash
git clone https://github.com/BharathB777/Hyperlocal-Rainfall-Nowcasting.git
cd Hyperlocal-Rainfall-Nowcasting
pip install -r ml-pipeline/requirements.txt
```

### 2. Verify PyTorch Models, Losses & Metrics
```bash
python ml-pipeline/src/verify_models.py
```

### 3. Obtain Weather Archive & Train / Evaluate Purged Benchmarks
- When `ml-pipeline/data/tn_puducherry_multisource_2026.csv` and `backend/weather.db` are absent, `train.py` automatically downloads public `Aug 12 – Dec 03, 2026` hourly reanalysis/operational series from the **Open-Meteo Archive API** across all `16` station coordinates (no API key required).
- To fuse live Ambient Weather PWS telemetry (`3.7%` of the multi-source dataset in the paper), configure `AMBIENT_API_KEY` / `AMBIENT_APP_KEY` in `backend/.env` (from `backend/.env.example`) and run backend ingestion first.

```bash
# 1) Single-seed purged N=401 training, baseline comparison & ablations
python ml-pipeline/src/train.py

# 2) Three-seed {42, 123, 777} purged split evaluation
python ml-pipeline/src/run_multiseed_all.py

# 3) Purged N=401 45-episode Friedman / Holm-Wilcoxon tests & 9-offset sensitivity
python ml-pipeline/src/evaluate_purged_episodes.py
```

### 4. Backend API & Frontend Dashboard
```bash
# Terminal 1: FastAPI backend
cd backend
pip install -r requirements.txt
cp .env.example .env
uvicorn main:app --reload --port 8000

# Terminal 2: Next.js frontend
cd web-app
npm install
npm run dev
```
Open `http://localhost:3000` (frontend) and `http://localhost:8000/docs` (OpenAPI docs).

---

## License

Released under the **MIT License** — see [`LICENSE`](./LICENSE). Local SQLite databases (`*.db`), API secrets (`.env`), large CSV caches, and binary weights (`*.pt`) are excluded via `.gitignore`.
