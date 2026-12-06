"use client";

import { useEffect, useRef, useState } from "react";
import "leaflet/dist/leaflet.css";
import {
  Thermometer,
  Flame,
  Snowflake,
  Droplets,
  Calendar,
  RefreshCw,
  Brain,
} from "lucide-react";
import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
} from "recharts";
import { fetchTemperatureMap } from "@/lib/api";
import type { TemperatureDistrict, TemperatureMapResponse } from "@/lib/types";

type MetricKey = "tmax" | "tmin" | "apparent" | "spread";

function tempColor(val: number, metric: MetricKey): string {
  if (metric === "spread") {
    if (val <= 2.5) return "#06b6d4"; // Very moist / high convective instability potential
    if (val <= 5.0) return "#10b981";
    if (val <= 8.0) return "#facc15";
    return "#f97316";
  }
  if (val >= 38) return "#dc2626";
  if (val >= 34) return "#f97316";
  if (val >= 30) return "#facc15";
  if (val >= 25) return "#22c55e";
  if (val >= 20) return "#38bdf8";
  return "#818cf8";
}

export default function TemperatureMapPage() {
  const mapRef = useRef<HTMLDivElement | null>(null);
  const leafletMapRef = useRef<any>(null);
  const markersGroupRef = useRef<any>(null);

  const [day, setDay] = useState<number>(1);
  const [model, setModel] = useState<"blend" | "ecmwf" | "icon">("blend");
  const [metric, setMetric] = useState<MetricKey>("tmax");
  const [loading, setLoading] = useState<boolean>(true);
  const [data, setData] = useState<TemperatureMapResponse | null>(null);
  const [selected, setSelected] = useState<TemperatureDistrict | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    fetchTemperatureMap(day, model)
      .then((res) => {
        if (!active) return;
        setData(res);
        setSelected((prev) => {
          if (!res.districts.length) return null;
          return prev ? res.districts.find((d) => d.id === prev.id) ?? res.districts[0] : res.districts[0];
        });
      })
      .catch((err) => console.warn("Failed loading temperature map:", err))
      .finally(() => active && setLoading(false));
    return () => {
      active = false;
    };
  }, [day, model]);

  useEffect(() => {
    let cancelled = false;
    async function initMap() {
      if (!mapRef.current || leafletMapRef.current) return;
      const L = (await import("leaflet")).default;
      if (cancelled || !mapRef.current) return;

      const map = L.map(mapRef.current, {
        center: [10.85, 78.35],
        zoom: 7,
        minZoom: 6,
        maxZoom: 11,
        attributionControl: false,
      });
      L.tileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
        { maxZoom: 16 }
      ).addTo(map);
      L.tileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
        { maxZoom: 16 }
      ).addTo(map);

      markersGroupRef.current = L.layerGroup().addTo(map);
      leafletMapRef.current = map;
      setTimeout(() => map.invalidateSize(), 250);
    }
    initMap();
    return () => {
      cancelled = true;
      if (leafletMapRef.current) {
        leafletMapRef.current.remove();
        leafletMapRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    let active = true;
    async function renderMarkers() {
      const grp = markersGroupRef.current;
      if (!grp || !data) return;
      const L = (await import("leaflet")).default;
      if (!active) return;

      grp.clearLayers();
      data.districts.forEach((d) => {
        const val =
          metric === "tmax"
            ? d.tmax_c
            : metric === "tmin"
            ? d.tmin_c
            : metric === "apparent"
            ? d.apparent_max_c
            : d.dew_point_spread_c;
        const col = tempColor(val, metric);
        const isSel = selected?.id === d.id;

        const m = L.circleMarker([d.lat, d.lon], {
          radius: isSel ? 13 : 10,
          color: isSel ? "#ffffff" : "#0f172a",
          weight: isSel ? 2.5 : 1.5,
          fillColor: col,
          fillOpacity: 0.9,
        }).addTo(grp);

        m.bindTooltip(`${d.name}: ${val.toFixed(1)}°C`, { direction: "top" });
        m.on("click", () => setSelected(d));
      });
    }
    renderMarkers();
    return () => {
      active = false;
    };
  }, [data, metric, selected]);

  const metricLabel =
    metric === "tmax"
      ? "Daily Max (°C)"
      : metric === "tmin"
      ? "Daily Min (°C)"
      : metric === "apparent"
      ? "Heat Stress / Feels-Like (°C)"
      : "Dew-Point Spread T - Td (°C)";

  return (
    <div className="min-h-screen py-8 px-4 sm:px-6 lg:px-8 max-w-7xl mx-auto space-y-6">
      {/* Header */}
      <div className="glass-card p-5 sm:p-6 border border-teal/30 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2 mb-1">
            <Thermometer className="h-5 w-5 text-accent-temp" />
            <h1 className="text-2xl font-bold text-text-primary tracking-tight">
              Tamil Nadu &amp; Puducherry 7-Day Temperature &amp; Convective Spread Map
            </h1>
          </div>
          <p className="text-xs sm:text-sm text-text-secondary">
            ECMWF IFS + DWD ICON daily highs/lows, apparent heat stress &amp; dew-point depression (T − Td, input driver for TransAtU-Net convective triggering).
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <div className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-surface border border-border-subtle text-xs">
            <Calendar className="h-3.5 w-3.5 text-teal" />
            <select
              value={day}
              onChange={(e) => setDay(Number(e.target.value))}
              className="bg-transparent text-text-primary font-bold focus:outline-none cursor-pointer"
            >
              {[1, 2, 3, 4, 5, 6, 7].map((d) => (
                <option key={d} value={d} className="bg-surface">
                  Day {d}
                </option>
              ))}
            </select>
          </div>

          <div className="flex rounded-xl overflow-hidden border border-border-subtle bg-surface text-xs">
            {(["blend", "ecmwf", "icon"] as const).map((mk) => (
              <button
                key={mk}
                type="button"
                onClick={() => setModel(mk)}
                className={`px-3 py-1.5 font-semibold uppercase transition-colors ${
                  model === mk ? "bg-teal text-white" : "text-text-secondary hover:text-text-primary"
                }`}
              >
                {mk === "blend" ? "ECMWF+ICON" : mk}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Metric Tabs */}
      <div className="flex flex-wrap items-center gap-2">
        {[
          { id: "tmax", label: "Daily Max", icon: Flame },
          { id: "tmin", label: "Daily Min", icon: Snowflake },
          { id: "apparent", label: "Heat Stress (Feels Like)", icon: Thermometer },
          { id: "spread", label: "Dew-Point Spread (T - Td)", icon: Droplets },
        ].map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setMetric(item.id as MetricKey)}
              className={`px-4 py-2 rounded-xl text-xs font-bold flex items-center gap-1.5 border transition-all ${
                metric === item.id
                  ? "bg-teal text-white border-teal shadow-md shadow-teal/20"
                  : "bg-surface-card border-border-subtle text-text-secondary hover:text-text-primary"
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {item.label}
            </button>
          );
        })}
        {loading && <RefreshCw className="h-4 w-4 animate-spin text-teal ml-2" />}
      </div>

      {/* Main Map + Inspector */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <div className="lg:col-span-7 glass-card border border-border-subtle overflow-hidden">
          <div className="px-4 py-2.5 bg-surface/80 border-b border-border-subtle flex items-center justify-between text-xs">
            <span className="font-bold text-text-primary">
              Layer: {metricLabel} · {data?.date || `Day ${day}`}
            </span>
            <span className="text-text-secondary font-mono">{data?.generated_at_ist}</span>
          </div>
          <div ref={mapRef} className="h-[520px] w-full" />
        </div>

        <div className="lg:col-span-5 space-y-5">
          {selected && (
            <div className="glass-card p-5 border border-teal/35 space-y-4">
              <div className="flex items-start justify-between">
                <div>
                  <span className="text-[10px] font-bold uppercase tracking-wider text-teal">
                    {selected.region}
                  </span>
                  <h2 className="text-xl font-bold text-text-primary">{selected.name}</h2>
                </div>
                <div className="text-right font-mono">
                  <div className="text-2xl font-black text-accent-temp">{selected.tmax_c}°C</div>
                  <div className="text-xs text-sky-400">Min {selected.tmin_c}°C</div>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2.5 text-xs">
                <div className="p-3 rounded-xl bg-surface/70 border border-border-subtle">
                  <span className="text-[10px] text-text-secondary uppercase block">Heat Stress Max</span>
                  <strong className="text-base text-text-primary font-mono">{selected.apparent_max_c}°C</strong>
                </div>
                <div className="p-3 rounded-xl bg-surface/70 border border-border-subtle">
                  <span className="text-[10px] text-text-secondary uppercase block">Dew-Point Spread</span>
                  <strong className="text-base text-teal font-mono">{selected.dew_point_spread_c}°C</strong>
                </div>
                <div className="p-3 rounded-xl bg-surface/70 border border-border-subtle">
                  <span className="text-[10px] text-text-secondary uppercase block">ECMWF IFS Tmax</span>
                  <strong className="text-sm text-text-primary font-mono">{selected.ecmwf_tmax_c ?? "—"}°C</strong>
                </div>
                <div className="p-3 rounded-xl bg-surface/70 border border-border-subtle">
                  <span className="text-[10px] text-text-secondary uppercase block">DWD ICON Tmax</span>
                  <strong className="text-sm text-text-primary font-mono">{selected.icon_tmax_c ?? "—"}°C</strong>
                </div>
              </div>

              {/* 6-Hourly Diurnal Cycle Chart */}
              <div>
                <div className="text-xs font-bold text-text-primary mb-2">
                  6-Hourly Diurnal Temperature Cycle ({data?.date})
                </div>
                <div className="h-44 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={selected.diurnal_6h} margin={{ top: 5, right: 10, left: -20, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#21295C" opacity={0.5} />
                      <XAxis dataKey="time_ist" stroke="#8BA4B8" fontSize={11} />
                      <YAxis stroke="#8BA4B8" fontSize={11} domain={["auto", "auto"]} />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: "#0A1628",
                          borderColor: "#1C7293",
                          borderRadius: "10px",
                          fontSize: "12px",
                        }}
                      />
                      <Area
                        type="monotone"
                        dataKey="temp_c"
                        name="Temp (°C)"
                        stroke="#FF6B35"
                        fill="#FF6B35"
                        fillOpacity={0.25}
                        strokeWidth={2}
                      />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              </div>

              <div className="p-3 rounded-xl bg-teal/10 border border-teal/30 text-[11px] text-text-secondary flex items-start gap-2">
                <Brain className="h-4 w-4 text-teal shrink-0 mt-0.5" />
                <span>
                  <strong className="text-text-primary">Why this matters for Nowcasting:</strong> Narrow dew-point spread (<em>T − T<sub>d</sub> &le; 2.5°C</em>) paired with afternoon coastal heating primes sea-breeze convergence fed into TransAtU-Net&apos;s thermodynamic channel.
                </span>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
