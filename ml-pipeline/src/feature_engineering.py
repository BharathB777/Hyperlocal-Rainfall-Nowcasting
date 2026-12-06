"""
Feature Engineering Module for Hyperlocal Rainfall Nowcasting.
Computes thermodynamic and kinematic predictors from multi-source station telemetry
and provides Inverse Distance Weighting (IDW) spatial gridding over Tamil Nadu & Puducherry.
"""

import numpy as np
import pandas as pd


def compute_magnus_dew_point(temp_c: pd.Series, humidity_pct: pd.Series) -> pd.Series:
    """Estimate dew point temperature (C) via Magnus-Tetens approximation."""
    a, b = 17.27, 237.7
    rh = np.clip(humidity_pct.astype(float), 1.0, 100.0)
    t = temp_c.astype(float)
    alpha = ((a * t) / (b + t)) + np.log(rh / 100.0)
    return (b * alpha) / (a - alpha)


def compute_dew_point_spread(df: pd.DataFrame) -> pd.DataFrame:
    """Dew point depression = T - T_dew. Low spread indicates high condensation likelihood."""
    df = df.copy()
    if "dew_point_c" not in df.columns or df["dew_point_c"].isna().any():
        est_td = compute_magnus_dew_point(df["temp_c"], df["humidity_pct"])
        if "dew_point_c" in df.columns:
            df["dew_point_c"] = df["dew_point_c"].fillna(est_td)
        else:
            df["dew_point_c"] = est_td
    df["dew_point_spread"] = df["temp_c"] - df["dew_point_c"]
    return df


def compute_pressure_trends(df: pd.DataFrame, window_periods: int = 3) -> pd.DataFrame:
    """Calculates barometric pressure tendency (hPa change over window). Rapid drop precedes convection."""
    df = df.sort_values(by=["station_id", "timestamp"]).copy()
    df["pressure_drop_rate"] = df.groupby("station_id")["pressure_hpa"].diff(periods=window_periods).fillna(0.0)
    df["pressure_delta_1h"] = df.groupby("station_id")["pressure_hpa"].diff(periods=1).fillna(0.0)
    return df


def compute_humidity_trend(df: pd.DataFrame, window_periods: int = 3) -> pd.DataFrame:
    """Calculates relative humidity rate of change."""
    df = df.sort_values(by=["station_id", "timestamp"]).copy()
    df["humidity_delta"] = df.groupby("station_id")["humidity_pct"].diff(periods=window_periods).fillna(0.0)
    return df


def compute_wind_components(df: pd.DataFrame) -> pd.DataFrame:
    """Decomposes wind speed and meteorological bearing into zonal (u) and meridional (v) vectors."""
    df = df.copy()
    rad = np.deg2rad(df["wind_dir_deg"].fillna(0.0).astype(float))
    spd = df["wind_speed_kmh"].fillna(0.0).astype(float)
    df["wind_u"] = -spd * np.sin(rad)
    df["wind_v"] = -spd * np.cos(rad)
    return df


def engineer_all_features(df: pd.DataFrame) -> pd.DataFrame:
    """Run full meteorological feature engineering pipeline on station time-series."""
    df = compute_dew_point_spread(df)
    df = compute_pressure_trends(df, window_periods=3)
    df = compute_humidity_trend(df, window_periods=3)
    df = compute_wind_components(df)
    df["rainfall_mm"] = df["rainfall_mm"].fillna(0.0).clip(lower=0.0)
    df["rain_lag1"] = df.groupby("station_id")["rainfall_mm"].shift(1).fillna(0.0)
    df["rain_lag2"] = df.groupby("station_id")["rainfall_mm"].shift(2).fillna(0.0)
    df["rain_roll3"] = (
        df.groupby("station_id")["rainfall_mm"]
        .transform(lambda s: s.rolling(3, min_periods=1).mean())
    )
    return df


def idw_interpolate_grid(
    station_lats: np.ndarray,
    station_lons: np.ndarray,
    values: np.ndarray,
    grid_lats: np.ndarray,
    grid_lons: np.ndarray,
    power: float = 2.0,
) -> np.ndarray:
    """Inverse Distance Weighting (IDW) from irregular station coordinates onto a 2D spatial grid."""
    glat, glon = np.meshgrid(grid_lats, grid_lons, indexing="ij")  # (H, W)
    # Distance in approximate km
    dlat = (glat[:, :, None] - station_lats[None, None, :]) * 110.57
    dlon = (glon[:, :, None] - station_lons[None, None, :]) * 111.32 * np.cos(np.deg2rad(glat[:, :, None]))
    dist = np.sqrt(dlat ** 2 + dlon ** 2) + 1e-4
    weights = 1.0 / (dist ** power)
    weights /= np.sum(weights, axis=-1, keepdims=True)
    return np.sum(weights * values[None, None, :], axis=-1).astype(np.float32)


if __name__ == "__main__":
    print("Feature Engineering & IDW Spatial Gridding module loaded.")
