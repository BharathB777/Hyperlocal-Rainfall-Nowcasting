# Coastal & Regional Rainfall Nowcasting Platform (Tamil Nadu & Puducherry)

> **Developed by Bharath B, Ariyan M, and Hemnnath G**  
> Sri Manakula Vinayagar Engineering College (Autonomous), Puducherry

An end-to-end meteorology and spatio-temporal deep learning platform for **+1h to +3h rainfall nowcasting** across **Tamil Nadu and Puducherry** (`7.8°N–13.8°N, 76.0°E–80.5°E`), combining multi-source surface ingestion (`Open-Meteo ERA5/IFS` + `Ambient Weather` Personal Weather Stations), live `IMD` Doppler Weather Radar (`DWR`) compositing & optical-flow advection, PyTorch nowcasting architectures (`TransAtU-Net`, `LSTMAtU-Net`, `ConvLSTM`), a `FastAPI` backend, and a `Next.js` interactive dashboard.

---

## Project Scope & Key Technical Details

1. **Multi-Source Spatiotemporal Dataset (`ml-pipeline/src/train.py`, `feature_engineering.py`)**:
   - Constructs `32×32` Inverse Distance Weighting (`IDW`, $p=2$) grids over `16` nodes (`6` Ambient Weather PWS around Auroville/Puducherry + `10` Open-Meteo ERA5/IFS virtual reference nodes).
   - Evaluates symmetric `9`-window boundary-purged splits across `2,736` hourly steps (`2,728` windows $\rightarrow$ `Train=1,909`, `Val=400`, `Test=401`), plus target-time ERA5 (`N=329`) vs. IFS (`N=72`) attribution and retrospective 2024 Cyclone Fengal ERA5 evaluation (`N=136`).
2. **Deep Learning & Baseline Suite (`ml-pipeline/src/`)**:
   - **`TransAtU-Net`** (`transformer_nowcast.py`): Width-16 DSC encoder/decoder + channel-wise `ECSA` (`ecsa.py`) + 4-token spatial Multi-Head Self-Attention bottleneck (`1,816,431` parameters; `25.39 ms` standalone batch-1 CPU latency).
   - **`LSTMAtU-Net`** (`lstmatu_net.py`): Base-width-16 re-implementation (`7,317,362` parameters) with `VerticalConvLSTM` bottleneck and `BasePaperTLoss` (`loss.py`).
   - **Baselines**: `ConvLSTM` (`convlstm_baseline.py`, `85.4K` params), Farneback `Optical Flow` + `Persistence` (`train.py`), and `+1h` tabular `Random Forest` & `XGBoost`.
   - **Verification & Ablation**: Single-seed & 3-seed `{42, 123, 777}` evaluation (`run_multiseed_all.py`) plus matched-loss ablations (`MSE`, `BasePaperTLoss`, `EnhancedWeightedNowcastLoss` with dry-bias subtraction).
3. **Experimental Live Radar Optical-Flow & 24h NWP Blend CLI (`rainnow.py`)**:
   - Composites live `6`-scan IMD DWR feeds (Chennai Pallikaranai `85 km`, Sriharikota `240 km`, Karaikal `250/500 km`, Kochi `250 km`, Thiruvananthapuram `2.0°` clipped to `125 km`) with decluttering and Farneback advection, alongside weighted multi-model 24h blends (`IFS`, `AIFS`, `GFS`, `ICON`, `GEM`, `GraphCast`) mapped across `2,054` India Post pincodes (`rainnow_data/pincodes.csv`).
4. **Full-Stack Web Platform (`backend/` & `web-app/`)**:
   - **`FastAPI` Backend (`backend/`)**: Asynchronous `SQLAlchemy` + `aiosqlite` persistence, background polling (`ingestion.py`), `nowcast_service` inference router, station analytics, Q&A (`ask_engine.py`), and social publishing hooks (`social_sync.py`).
   - **`Next.js` Frontend (`web-app/`)**: Forecast maps (`ToggleRainfallMap.tsx`, `LiveRadarMap.tsx`), station dashboards, pincode lookup (`PincodeLookup.tsx`), and Tamil/English advisory pages.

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
│   └── src/
│       ├── build_pincodes.py       # India Post / GeoNames TN+PY pincode builder
│       ├── convlstm_baseline.py    # 2D ConvLSTM baseline model
│       ├── ecmwf_downloader.py     # Open Data GRIB downloader utilities
│       ├── ecsa.py                 # Efficient Channel and Space Attention module
│       ├── feature_engineering.py  # Thermodynamic features & IDW grid generator
│       ├── loss.py                 # BasePaperTLoss & EnhancedWeightedNowcastLoss
│       ├── lstmatu_net.py          # Width-16 LSTMAtU-Net model
│       ├── metrics.py              # CSI, POD, FAR, HSS, MAE, RMSE evaluators
│       ├── nowcast_service.py      # Inference & ECMWF blending service
│       ├── run_multiseed_all.py    # 3-seed {42,123,777} purged split runner
│       ├── train.py                # End-to-end training & purged evaluation pipeline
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

## Quickstart & Reproducibility

### 1. Clone the Repository
```bash
git clone https://github.com/BharathB777/Hyperlocal-Rainfall-Nowcasting.git
cd Hyperlocal-Rainfall-Nowcasting
```

### 2. Verify PyTorch Models, Losses & Metrics
```bash
python ml-pipeline/src/verify_models.py
```

### 3. Train & Evaluate Purged Benchmarks (ML Pipeline)
```bash
# Single-seed purged N=401 training, baseline comparison & ablations
python ml-pipeline/src/train.py

# Three-seed {42, 123, 777} purged split evaluation
python ml-pipeline/src/run_multiseed_all.py
```

### 4. Backend API (FastAPI)
```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn main:app --reload --port 8000
```
Interactive OpenAPI docs run at `http://localhost:8000/docs`.

### 5. Frontend Dashboard (Next.js)
```bash
cd web-app
npm install
npm run dev
```
Open `http://localhost:3000`.

### 6. Live Radar & Pincode CLI
```bash
python rainnow.py selftest
python rainnow.py nowcast --pincode 605001
```

---

## License

Released under the **MIT License** — see [`LICENSE`](./LICENSE). Local SQLite databases (`*.db`), API secrets (`.env`), large CSV caches, and binary model weights (`*.pt`) are excluded via `.gitignore`.
