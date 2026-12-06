"""
Hyperlocal Rainfall Nowcasting — FastAPI Backend
Main application entry point.

Configures:
  - CORS for frontend communication
  - Root landing `/` with service metadata and documentation links
  - API routes (weather data, stations, nowcast)
  - 24-48h historical backfill on startup
  - Background ingestion scheduler (APScheduler)
"""

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.cron import CronTrigger

from config import get_settings
from database import create_tables
from ingestion import run_ingestion, backfill_history
from routers.weather import router as weather_router

# ── Logging setup ────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s │ %(levelname)-7s │ %(name)-20s │ %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("nowcast")

settings = get_settings()
scheduler = AsyncIOScheduler()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Startup / shutdown lifecycle.
    """
    logger.info("🌧️  Hyperlocal Rainfall Nowcasting — Backend starting...")

    # 1. Create all DB tables
    await create_tables()
    logger.info("✅ Database tables ready")

    # 2. Run historical 24-48h backfill so graphs have full continuous curves
    logger.info("⏳ Backfilling 24-48h historical time-series telemetry...")
    await backfill_history()

    # 3. Ingest latest live snapshot & initial automated blog bulletin
    logger.info("🔄 Running initial live data ingestion...")
    await run_ingestion()

    try:
        from database import AsyncSessionLocal
        from social_sync import sync_social_posts
        async with AsyncSessionLocal() as db:
            await sync_social_posts(db)
    except Exception as exc:
        logger.warning("Initial blog dispatch sync skipped: %s", exc)

    # 4. Schedule high-frequency periodic ingestion (every 60s for PWS)
    scheduler.add_job(
        run_ingestion,
        trigger=IntervalTrigger(seconds=settings.INGESTION_INTERVAL_SECONDS),
        id="weather_ingestion",
        name="Weather Data Ingestion",
        replace_existing=True,
    )

    # 5. Automate ECMWF Open Data GRIB2 downloads after every 00Z, 06Z, 12Z & 18Z cycle
    async def scheduled_ecmwf_sync():
        try:
            import sys
            from pathlib import Path
            ml_src = str(Path(__file__).resolve().parent.parent / "ml-pipeline" / "src")
            if ml_src not in sys.path:
                sys.path.insert(0, ml_src)
            from ecmwf_downloader import ensure_ecmwf_tn_data
            res = await asyncio.to_thread(ensure_ecmwf_tn_data, True)
            logger.info("🛰️  Automated ECMWF 00Z/12Z sync complete: %s", list(res.get("models", {}).keys()))
            from database import AsyncSessionLocal
            from social_sync import sync_social_posts
            async with AsyncSessionLocal() as db:
                await sync_social_posts(db)
        except Exception as exc:
            logger.warning("Scheduled ECMWF sync skipped: %s", exc)

    scheduler.add_job(
        scheduled_ecmwf_sync,
        trigger=CronTrigger(hour="1,6,7,13,18,19", minute="30", timezone="UTC"),
        id="ecmwf_00z_12z_sync",
        name="ECMWF IFS & AIFS 00Z/12Z GRIB2 Sync",
        replace_existing=True,
    )

    # 6. Automated 10-minute 5-radar IMD DWR mosaic polling & cache pre-warming
    async def scheduled_radar_poll():
        try:
            import sys
            from pathlib import Path
            root_dir = Path(__file__).resolve().parent.parent
            if str(root_dir) not in sys.path:
                sys.path.insert(0, str(root_dir))
            import rainnow
            rainnow.HOME = root_dir / "rainnow_data"
            saved = await asyncio.to_thread(rainnow.fetch_radar_once)
            if saved > 0:
                rainnow._RADAR_PAYLOAD_CACHE.clear()
                rainnow._NOWCAST_CACHE.clear()
                await asyncio.to_thread(rainnow.build_radar_map_payload, False)
            logger.info("📡 Scheduled 6-channel IMD DWR poll complete (new frames saved: %d)", saved)
        except Exception as exc:
            logger.warning("Scheduled radar poll skipped: %s", exc)

    scheduler.add_job(
        scheduled_radar_poll,
        trigger=IntervalTrigger(minutes=10),
        id="imd_radar_10m_sync",
        name="IMD 6-Channel DWR 10-Min Archive & Prewarm",
        replace_existing=True,
    )

    # 7. Automated Blog Bulletin & Social Feed Sync (X API / FB Graph / RSS + ECMWF auto-dispatch)
    async def scheduled_blog_sync():
        try:
            from database import AsyncSessionLocal
            from social_sync import sync_social_posts
            async with AsyncSessionLocal() as db:
                res = await sync_social_posts(db)
            logger.info("📰 Automated blog & social feed sync complete (new posts: %d)", res.get("inserted", 0))
        except Exception as exc:
            logger.warning("Scheduled blog sync skipped: %s", exc)

    scheduler.add_job(
        scheduled_blog_sync,
        trigger=IntervalTrigger(minutes=10),
        id="social_blog_10m_sync",
        name="Automated Blog & Social Feed Sync (10m)",
        replace_existing=True,
    )
    scheduler.start()
    logger.info(f"⏰ PWS/OM ({settings.INGESTION_INTERVAL_SECONDS}s) + IMD 6-Channel (10m) + ECMWF cron + Blog sync active")

    yield

    scheduler.shutdown(wait=False)
    logger.info("🛑 Scheduler stopped. Backend shutting down.")


# ── FastAPI App ──────────────────────────────────────────────────────
app = FastAPI(
    title="Hyperlocal Rainfall Nowcasting API",
    description=(
        "Multi-source weather data fusion platform for Tamil Nadu & Puducherry. "
        "Fuses IMD AWS, Personal Weather Stations (PWS), and ECMWF NWP forecasts."
    ),
    version="0.1.0",
    lifespan=lifespan,
)

# ── CORS ─────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Root Landing Endpoint ────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def root():
    """
    Root landing page showing backend service information and links to Swagger UI and API endpoints.
    """
    return """
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <title>NowCast TN — Backend API</title>
        <style>
            body {
                background: #0A1628;
                color: #E8F1F8;
                font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
                margin: 0;
                padding: 40px 20px;
                display: flex;
                justify-content: center;
                align-items: center;
                min-height: 100vh;
                box-sizing: border-box;
            }
            .card {
                background: rgba(16, 32, 56, 0.85);
                border: 1px solid rgba(28, 114, 147, 0.3);
                border-radius: 16px;
                padding: 32px;
                max-width: 600px;
                width: 100%;
                box-shadow: 0 8px 32px rgba(0,0,0,0.4);
            }
            h1 { color: #00D4FF; margin-top: 0; font-size: 24px; }
            p { color: #8BA4B8; line-height: 1.6; font-size: 14px; }
            .badge {
                display: inline-block;
                background: rgba(6, 214, 160, 0.15);
                color: #06D6A0;
                padding: 4px 10px;
                border-radius: 8px;
                font-weight: bold;
                font-size: 12px;
                margin-bottom: 16px;
            }
            .links { margin-top: 24px; display: flex; flex-direction: column; gap: 10px; }
            a {
                display: block;
                background: #065A82;
                color: white;
                text-decoration: none;
                padding: 12px 16px;
                border-radius: 10px;
                font-weight: 500;
                font-size: 14px;
                transition: 0.2s;
            }
            a:hover { background: #1C7293; transform: translateY(-2px); }
            .sublink { background: rgba(255,255,255,0.05); color: #8BA4B8; border: 1px solid rgba(28, 114, 147, 0.2); }
            .sublink:hover { color: #E8F1F8; background: rgba(255,255,255,0.1); }
        </style>
    </head>
    <body>
        <div class="card">
            <span class="badge">● SYSTEM ONLINE (PORT 8000)</span>
            <h1>Hyperlocal Rainfall Nowcasting API</h1>
            <p>
                Multi-source weather data fusion backend for Tamil Nadu & Puducherry.
                Telemetry actively streaming from IMD AWS, Community Personal Weather Stations (PWS), and ECMWF NWP models.
            </p>
            <div class="links">
                <a href="/docs">📖 Open Interactive Swagger API Docs (/docs)</a>
                <a href="/api/overview" class="sublink">📊 GET /api/overview — System Telemetry Summary</a>
                <a href="/api/stations" class="sublink">📡 GET /api/stations — Active Weather Stations</a>
                <a href="http://localhost:3000" class="sublink" target="_blank">🌐 Open Next.js Frontend Dashboard (localhost:3000)</a>
            </div>
        </div>
    </body>
    </html>
    """


@app.get("/health")
async def health():
    return {"status": "ok", "service": "nowcast-backend"}


# ── Mount Routers ────────────────────────────────────────────────────
app.include_router(weather_router)
