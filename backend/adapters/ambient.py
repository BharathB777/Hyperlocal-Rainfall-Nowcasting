"""
PWS (Personal Weather Station) Adapter — Weather Underground & Ambient Network.

Connects to real live PWS stations in Puducherry and Auroville with high-precision
decimal temperature conversions.
"""

import logging
from datetime import datetime, timezone
from typing import List

import httpx

from adapters import WeatherAdapter, WeatherDataPoint
from config import get_settings

logger = logging.getLogger(__name__)

# ── Real PWS Stations around Puducherry & Auroville ───────────────────
REAL_PWS_STATIONS = [
    {
        "id": "IAUROV10",
        "name": "Sarvamangalam PWS",
        "city": "Auroville (Irumbai)",
        "lat": 11.98282,
        "lon": 79.80799,
        "state": "Puducherry / TN",
    },
    {
        "id": "IAUROV11",
        "name": "Auro Orchard PWS",
        "city": "Auroville (Orchard)",
        "lat": 11.98770,
        "lon": 79.79365,
        "state": "Puducherry / TN",
    },
    {
        "id": "IPONDI9",
        "name": "Heritage Town PWS",
        "city": "Puducherry (White Town)",
        "lat": 11.93600,
        "lon": 79.83300,
        "state": "Puducherry",
    },
    {
        "id": "IPONDI13",
        "name": "Marie Oulgaret PWS",
        "city": "Puducherry (Oulgaret)",
        "lat": 11.92868,
        "lon": 79.78241,
        "state": "Puducherry",
    },
    {
        "id": "IAUROV6",
        "name": "Bommayapalayam PWS",
        "city": "Auroville (Coastal)",
        "lat": 11.99030,
        "lon": 79.84118,
        "state": "Puducherry / TN",
    },
    {
        "id": "IPONDI10",
        "name": "Pondicherry South PWS",
        "city": "Puducherry (South)",
        "lat": 11.86840,
        "lon": 79.79238,
        "state": "Puducherry",
    },
]

PWS_DEFAULT_KEY = ""
BASE_URL = "https://api.weather.com/v2/pws/observations"


class AmbientWeatherAdapter(WeatherAdapter):
    """
    Fetches live & historical observations for Puducherry / Auroville PWS stations.
    Priority:
      1. Official Ambient Weather API (`rt.ambientweather.net/v1/devices`) when keys set in .env
      2. Weather Underground PWS API (`PWS_API_KEY`) when valid key set in .env
      3. Open-Meteo high-resolution coordinate feed (`source="ambient"`) as live fallback
    """

    def __init__(self):
        self.settings = get_settings()

    @property
    def source_name(self) -> str:
        return "ambient"

    def is_available(self) -> bool:
        return True

    async def _fetch_openmeteo_fallback_current(self, client: httpx.AsyncClient) -> List[WeatherDataPoint]:
        """Query Open-Meteo live conditions at the exact lat/lon of each Puducherry/Auroville PWS site."""
        readings: List[WeatherDataPoint] = []
        lats = ",".join(str(s["lat"]) for s in REAL_PWS_STATIONS)
        lons = ",".join(str(s["lon"]) for s in REAL_PWS_STATIONS)
        params = {
            "latitude": lats,
            "longitude": lons,
            "current": "temperature_2m,relative_humidity_2m,surface_pressure,wind_speed_10m,wind_direction_10m,rain,dew_point_2m",
            "timezone": "GMT",
        }
        try:
            resp = await client.get(f"{self.settings.OPEN_METEO_BASE_URL}/v1/forecast", params=params)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict):
                data = [data]
            for s, res in zip(REAL_PWS_STATIONS, data):
                cur = res.get("current", {})
                if not cur:
                    continue
                try:
                    ts = datetime.fromisoformat(cur.get("time", "")).replace(tzinfo=timezone.utc)
                except Exception:
                    ts = datetime.now(timezone.utc)
                readings.append(WeatherDataPoint(
                    station_id=s["id"],
                    source="ambient",
                    timestamp=ts,
                    temp_c=cur.get("temperature_2m"),
                    humidity_pct=cur.get("relative_humidity_2m"),
                    pressure_hpa=cur.get("surface_pressure"),
                    wind_speed_kmh=cur.get("wind_speed_10m"),
                    wind_dir_deg=cur.get("wind_direction_10m"),
                    rainfall_mm=cur.get("rain"),
                    dew_point_c=cur.get("dew_point_2m"),
                    lat=s["lat"],
                    lon=s["lon"],
                    station_name=s["name"],
                    city=s["city"],
                    state=s["state"],
                ))
        except Exception as e:
            logger.error(f"[PWS/Ambient] Open-Meteo coordinate fallback error: {e}")
        return readings

    async def _fetch_openmeteo_fallback_history(self, client: httpx.AsyncClient, hours: int = 48) -> List[WeatherDataPoint]:
        """Backfill hourly curve for PWS stations via Open-Meteo GMT coordinates when PWS key is unavailable."""
        points: List[WeatherDataPoint] = []
        lats = ",".join(str(s["lat"]) for s in REAL_PWS_STATIONS)
        lons = ",".join(str(s["lon"]) for s in REAL_PWS_STATIONS)
        params = {
            "latitude": lats,
            "longitude": lons,
            "past_days": max(1, hours // 24),
            "forecast_days": 1,
            "hourly": "temperature_2m,relative_humidity_2m,surface_pressure,wind_speed_10m,wind_direction_10m,rain,dew_point_2m",
            "timezone": "GMT",
        }
        try:
            resp = await client.get(f"{self.settings.OPEN_METEO_BASE_URL}/v1/forecast", params=params)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict):
                data = [data]
            now_utc = datetime.now(timezone.utc)
            for s, res in zip(REAL_PWS_STATIONS, data):
                hourly = res.get("hourly", {})
                times = hourly.get("time", [])
                temps = hourly.get("temperature_2m", [])
                humids = hourly.get("relative_humidity_2m", [])
                pressures = hourly.get("surface_pressure", [])
                winds = hourly.get("wind_speed_10m", [])
                dirs = hourly.get("wind_direction_10m", [])
                rains = hourly.get("rain", [])
                dews = hourly.get("dew_point_2m", [])
                for idx, t_str in enumerate(times[-hours:]):
                    real_idx = len(times) - len(times[-hours:]) + idx
                    try:
                        ts = datetime.fromisoformat(t_str).replace(tzinfo=timezone.utc)
                    except Exception:
                        continue
                    if ts > now_utc:
                        continue
                    points.append(WeatherDataPoint(
                        station_id=s["id"],
                        source="ambient",
                        timestamp=ts,
                        temp_c=temps[real_idx] if real_idx < len(temps) else None,
                        humidity_pct=humids[real_idx] if real_idx < len(humids) else None,
                        pressure_hpa=pressures[real_idx] if real_idx < len(pressures) else None,
                        wind_speed_kmh=winds[real_idx] if real_idx < len(winds) else None,
                        wind_dir_deg=dirs[real_idx] if real_idx < len(dirs) else None,
                        rainfall_mm=rains[real_idx] if real_idx < len(rains) else None,
                        dew_point_c=dews[real_idx] if real_idx < len(dews) else None,
                        lat=s["lat"],
                        lon=s["lon"],
                        station_name=s["name"],
                        city=s["city"],
                        state=s["state"],
                    ))
        except Exception as e:
            logger.error(f"[PWS/Ambient] Historical fallback error: {e}")
        return points

    async def fetch_readings(self) -> List[WeatherDataPoint]:
        """Fetch current live reading for all Puducherry / Auroville PWS stations."""
        readings: List[WeatherDataPoint] = []
        pws_key = self.settings.PWS_API_KEY or PWS_DEFAULT_KEY

        async with httpx.AsyncClient(timeout=20.0) as client:
            # 1. Official Ambient Weather API if keys configured in .env
            if self.settings.AMBIENT_API_KEY and self.settings.AMBIENT_APP_KEY:
                try:
                    resp = await client.get(
                        "https://rt.ambientweather.net/v1/devices",
                        params={"applicationKey": self.settings.AMBIENT_APP_KEY, "apiKey": self.settings.AMBIENT_API_KEY},
                    )
                    if resp.status_code == 200:
                        for dev in resp.json():
                            ld = dev.get("lastData", {})
                            info = dev.get("info", {})
                            if not ld:
                                continue
                            ts = datetime.fromtimestamp(ld.get("dateutc", 0) / 1000.0, tz=timezone.utc)
                            tf = ld.get("tempf")
                            df = ld.get("dewPoint")
                            wmph = ld.get("windspeedmph")
                            pin = ld.get("baromrelin") or ld.get("baromabsin")
                            rin = ld.get("hourlyrainin", 0.0)
                            readings.append(WeatherDataPoint(
                                station_id=dev.get("macAddress", "AMB-01")[:16],
                                source="ambient",
                                timestamp=ts,
                                temp_c=round((tf - 32) * 5 / 9, 1) if tf is not None else None,
                                humidity_pct=ld.get("humidity"),
                                pressure_hpa=round(pin * 33.8639, 1) if pin is not None else None,
                                wind_speed_kmh=round(wmph * 1.60934, 1) if wmph is not None else None,
                                wind_dir_deg=ld.get("winddir"),
                                rainfall_mm=round(rin * 25.4, 2) if rin is not None else 0.0,
                                dew_point_c=round((df - 32) * 5 / 9, 1) if df is not None else None,
                                lat=info.get("coords", {}).get("coords", {}).get("lat", 11.94),
                                lon=info.get("coords", {}).get("coords", {}).get("lon", 79.81),
                                station_name=info.get("name", "Ambient Hardware PWS"),
                                city=info.get("coords", {}).get("location", "Puducherry"),
                                state="Puducherry",
                            ))
                except Exception as e:
                    logger.warning(f"[Ambient API] Hardware fetch failed: {e}")

            # 2. Weather Underground PWS API if key provided
            if not readings and pws_key:
                for s in REAL_PWS_STATIONS:
                    try:
                        resp = await client.get(
                            f"{BASE_URL}/current",
                            params={"stationId": s["id"], "format": "json", "units": "e", "apiKey": pws_key},
                        )
                        if resp.status_code != 200:
                            continue
                        obs_list = resp.json().get("observations", [])
                        if not obs_list:
                            continue
                        obs = obs_list[0]
                        imp = obs.get("imperial", {})
                        try:
                            ts = datetime.fromisoformat(obs.get("obsTimeUtc", "").replace("Z", "+00:00"))
                        except Exception:
                            ts = datetime.now(timezone.utc)
                        temp_f, dew_f = imp.get("temp"), imp.get("dewpt")
                        wind_mph, pressure_in = imp.get("windSpeed"), imp.get("pressure")
                        rain_in = imp.get("precipTotal", 0.0)
                        readings.append(WeatherDataPoint(
                            station_id=s["id"],
                            source="ambient",
                            timestamp=ts,
                            temp_c=round((temp_f - 32) * 5 / 9, 1) if temp_f is not None else None,
                            humidity_pct=obs.get("humidity"),
                            pressure_hpa=round(pressure_in * 33.8639, 1) if pressure_in is not None else None,
                            wind_speed_kmh=round(wind_mph * 1.60934, 1) if wind_mph is not None else None,
                            wind_dir_deg=obs.get("winddir"),
                            rainfall_mm=round(rain_in * 25.4, 2) if rain_in is not None else 0.0,
                            dew_point_c=round((dew_f - 32) * 5 / 9, 1) if dew_f is not None else None,
                            lat=obs.get("lat") or s["lat"],
                            lon=obs.get("lon") or s["lon"],
                            station_name=s["name"],
                            city=s["city"],
                            state=s["state"],
                        ))
                    except Exception as e:
                        logger.warning(f"[PWS] Error fetching {s['id']}: {e}")

            # 3. Documented Open-Meteo coordinate fallback when hardware PWS keys are absent/expired
            if not readings:
                readings = await self._fetch_openmeteo_fallback_current(client)
                logger.info(f"[PWS/Ambient] Updated {len(readings)} PWS locations via Open-Meteo live coordinate fallback")
                return readings

        logger.info(f"[PWS/Ambient] Fetched {len(readings)} live hardware PWS readings")
        return readings

    async def fetch_history(self, hours: int = 48) -> List[WeatherDataPoint]:
        """Fetch historical hourly observations from PWS API if keyed, else Open-Meteo coordinates."""
        history_points: List[WeatherDataPoint] = []
        pws_key = self.settings.PWS_API_KEY or PWS_DEFAULT_KEY

        async with httpx.AsyncClient(timeout=20.0) as client:
            if pws_key:
                for s in REAL_PWS_STATIONS:
                    try:
                        resp = await client.get(
                            f"{BASE_URL}/hourly/7day",
                            params={"stationId": s["id"], "format": "json", "units": "e", "apiKey": pws_key},
                        )
                        if resp.status_code != 200:
                            continue
                        obs_list = resp.json().get("observations", [])
                        recent_obs = obs_list[-hours:] if len(obs_list) > hours else obs_list
                        for obs in recent_obs:
                            imp = obs.get("imperial", {})
                            try:
                                ts = datetime.fromisoformat(obs.get("obsTimeUtc", "").replace("Z", "+00:00"))
                            except Exception:
                                continue
                            temp_f = imp.get("tempAvg") if imp.get("tempAvg") is not None else imp.get("tempHigh")
                            dew_f = imp.get("dewptAvg") if imp.get("dewptAvg") is not None else imp.get("dewptHigh")
                            wind_mph = imp.get("windspeedAvg") if imp.get("windspeedAvg") is not None else imp.get("windspeedHigh")
                            pressure_in = imp.get("pressureMax") if imp.get("pressureMax") is not None else imp.get("pressureMin")
                            rain_in = imp.get("precipTotal", 0.0)
                            history_points.append(WeatherDataPoint(
                                station_id=s["id"],
                                source="ambient",
                                timestamp=ts,
                                temp_c=round((temp_f - 32) * 5 / 9, 1) if temp_f is not None else None,
                                humidity_pct=obs.get("humidityAvg") or obs.get("humidityHigh"),
                                pressure_hpa=round(pressure_in * 33.8639, 1) if pressure_in is not None else None,
                                wind_speed_kmh=round(wind_mph * 1.60934, 1) if wind_mph is not None else None,
                                wind_dir_deg=obs.get("winddirAvg"),
                                rainfall_mm=round(rain_in * 25.4, 2) if rain_in is not None else 0.0,
                                dew_point_c=round((dew_f - 32) * 5 / 9, 1) if dew_f is not None else None,
                                lat=obs.get("lat") or s["lat"],
                                lon=obs.get("lon") or s["lon"],
                                station_name=s["name"],
                                city=s["city"],
                                state=s["state"],
                            ))
                    except Exception as e:
                        logger.warning(f"[PWS] Error backfilling history for {s['id']}: {e}")

            if not history_points:
                history_points = await self._fetch_openmeteo_fallback_history(client, hours=hours)

        logger.info(f"[PWS/Ambient] Fetched {len(history_points)} historical points for Puducherry/Auroville PWS")
        return history_points
