"use client";

import { useEffect, useRef, useState } from "react";
import "leaflet/dist/leaflet.css";
import {
  Layers,
  Sliders,
  Calendar,
  Eye,
  Info,
  Sparkles,
  RefreshCw,
} from "lucide-react";
import { fetchRainfallBlend } from "@/lib/api";
import type { RainfallBlendResponse, BlendDistrict } from "@/lib/types";

interface ToggleRainfallMapProps {
  embeddedInBlog?: boolean;
}

const COLOR_SCALE = [
  { min: 0, max: 2.5, label: "< 2.5 mm", desc: "Dry / Trace", color: "#64748b" },
  { min: 2.5, max: 15.6, label: "2.5–15.5 mm", desc: "Light", color: "#38bdf8" },
  { min: 15.6, max: 35.5, label: "15.6–35.4 mm", desc: "Moderate", color: "#3b82f6" },
  { min: 35.5, max: 64.5, label: "35.5–64.4 mm", desc: "Mod–Heavy", color: "#a855f7" },
  { min: 64.5, max: 115.6, label: "64.5–115.5 mm", desc: "Heavy", color: "#ec4899" },
  { min: 115.6, max: 999, label: ">= 115.6 mm", desc: "Very Heavy+", color: "#f97316" },
];

function getColorForRain(mm: number): string {
  if (mm >= 115.6) return "#f97316";
  if (mm >= 64.5) return "#ec4899";
  if (mm >= 35.5) return "#a855f7";
  if (mm >= 15.6) return "#3b82f6";
  if (mm >= 2.5) return "#38bdf8";
  return "#64748b";
}

export default function ToggleRainfallMap({ embeddedInBlog = false }: ToggleRainfallMapProps) {
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapInstanceRef = useRef<any>(null);
  const layersRef = useRef<{
    baseTile: any;
    refTile: any;
    districtsLayer: any;
    markersGroup: any;
  }>({
    baseTile: null,
    refTile: null,
    districtsLayer: null,
    markersGroup: null,
  });

  const [day, setDay] = useState<number>(1);
  const [opacity, setOpacity] = useState<number>(0.88);
  const [basemapStyle, setBasemapStyle] = useState<"dark" | "atlas">("dark");
  const [activeMode, setActiveMode] = useState<"blend" | "ifs" | "aifs">("blend");
  const [showLabels, setShowLabels] = useState<boolean>(false);
  const [selectedDistrict, setSelectedDistrict] = useState<BlendDistrict | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [data, setData] = useState<RainfallBlendResponse | null>(null);
  const [districtGeo, setDistrictGeo] = useState<any>(null);

  const [weights, setWeights] = useState({ ifs: 50, aifs: 50 });

  useEffect(() => {
    let active = true;
    async function loadBlend() {
      setLoading(true);
      try {
        const res = await fetchRainfallBlend(day, {
          ifs: weights.ifs / 100,
          aifs: weights.aifs / 100,
        });
        if (!active) return;
        setData(res);
        setSelectedDistrict((prev) => {
          if (!res.districts.length) return null;
          return prev ? res.districts.find((d) => d.id === prev.id) ?? res.districts[0] : res.districts[0];
        });
      } catch (err) {
        console.warn("Failed to load rainfall blend:", err);
      } finally {
        if (active) setLoading(false);
      }
    }
    loadBlend();
    return () => {
      active = false;
    };
  }, [day, weights]);

  // Initialize Leaflet map once on mount
  useEffect(() => {
    let cancelled = false;
    async function initMap() {
      if (!mapContainerRef.current || mapInstanceRef.current) return;
      const L = (await import("leaflet")).default;
      if (cancelled || !mapContainerRef.current) return;

      const map = L.map(mapContainerRef.current, {
        center: [10.85, 78.35],
        zoom: 7,
        minZoom: 6,
        maxZoom: 11,
        attributionControl: false,
      });

      const baseTile = L.tileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
        { maxZoom: 16 }
      ).addTo(map);
      const refTile = L.tileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
        { maxZoom: 16, pane: "overlayPane", zIndex: 250 }
      ).addTo(map);

      layersRef.current.baseTile = baseTile;
      layersRef.current.refTile = refTile;
      layersRef.current.markersGroup = L.layerGroup().addTo(map);
      mapInstanceRef.current = map;

      fetch("/geo/tn_py_districts.geojson")
        .then((r) => (r.ok ? r.json() : null))
        .then((gj) => {
          if (!cancelled && gj) setDistrictGeo(gj);
        })
        .catch(() => {});

      setTimeout(() => map.invalidateSize(), 200);
    }
    initMap();
    return () => {
      cancelled = true;
      if (mapInstanceRef.current) {
        mapInstanceRef.current.remove();
        mapInstanceRef.current = null;
      }
    };
  }, []);

  // Switch Dark Radar / Light Atlas tiles cleanly
  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map || !layersRef.current.baseTile) return;
    if (basemapStyle === "dark") {
      layersRef.current.baseTile.setUrl(
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}"
      );
      layersRef.current.refTile?.setUrl(
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}"
      );
    } else {
      layersRef.current.baseTile.setUrl(
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}"
      );
      layersRef.current.refTile?.setUrl(
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}"
      );
    }
  }, [basemapStyle]);

  // Draw real 41-district TN & PY GeoJSON boundaries
  useEffect(() => {
    let active = true;
    async function syncBorders() {
      const map = mapInstanceRef.current;
      if (!map || !districtGeo) return;
      const L = (await import("leaflet")).default;
      if (!active) return;

      if (layersRef.current.districtsLayer) {
        map.removeLayer(layersRef.current.districtsLayer);
      }
      layersRef.current.districtsLayer = L.geoJSON(districtGeo, {
        interactive: false,
        style: () => ({
          color: basemapStyle === "dark" ? "#38bdf8" : "#334155",
          weight: basemapStyle === "dark" ? 1.1 : 1.35,
          opacity: basemapStyle === "dark" ? 0.35 : 0.6,
          fill: false,
        }),
      }).addTo(map);
    }
    syncBorders();
    return () => {
      active = false;
    };
  }, [districtGeo, basemapStyle]);

  const getDistrictRainfall = (district: BlendDistrict) => {
    if (activeMode === "blend") return district.blend_rainfall_mm;
    if (activeMode === "ifs") return district.models.ecmwf_ifs;
    return district.models.ecmwf_aifs;
  };

  // Render crisp interactive Leaflet district nodes
  useEffect(() => {
    let active = true;
    async function syncMarkers() {
      const grp = layersRef.current.markersGroup;
      if (!grp || !data) return;
      const L = (await import("leaflet")).default;
      if (!active) return;

      grp.clearLayers();
      data.districts.forEach((d) => {
        const rain = getDistrictRainfall(d);
        const col = getColorForRain(rain);
        const isSel = selectedDistrict?.id === d.id;
        const radius = Math.min(20, Math.max(9, 8 + Math.sqrt(rain) * 1.1));

        if (rain >= 2.5) {
          L.circleMarker([d.lat, d.lon], {
            radius: radius + 7,
            color: col,
            weight: 0,
            fillColor: col,
            fillOpacity: 0.22 * opacity,
            interactive: false,
          }).addTo(grp);
        }

        const marker = L.circleMarker([d.lat, d.lon], {
          radius,
          color: isSel ? "#ffffff" : "#0f172a",
          weight: isSel ? 2.5 : 1.5,
          fillColor: col,
          fillOpacity: opacity,
        }).addTo(grp);

        marker.bindTooltip(
          `<div style="font-family:sans-serif;font-size:11px">
            <strong>${d.name}</strong><br/>
            ${activeMode.toUpperCase()}: <b>${rain.toFixed(1)} mm</b> (24h)<br/>
            IFS: ${d.models.ecmwf_ifs} mm · AIFS: ${d.models.ecmwf_aifs} mm
          </div>`,
          { direction: "top" }
        );
        marker.on("click", () => {
          setSelectedDistrict(d);
          mapInstanceRef.current?.panTo([d.lat, d.lon], { animate: true });
        });

        if (showLabels) {
          L.marker([d.lat, d.lon], {
            interactive: false,
            icon: L.divIcon({
              className: "",
              iconSize: [0, 0],
              html: `<div style="transform:translate(-50%,-180%);white-space:nowrap;padding:1px 5px;border-radius:6px;background:rgba(15,23,42,0.82);border:1px solid ${col};color:#f8fafc;font:700 9.5px/1.2 sans-serif;pointer-events:none;">${d.name.split("/")[0].trim()} · ${Math.round(rain)}mm</div>`,
            }),
          }).addTo(grp);
        }
      });
    }
    syncMarkers();
    return () => {
      active = false;
    };
  }, [data, activeMode, opacity, showLabels, selectedDistrict]);

  const applyPreset = (preset: "equal" | "ifs_heavy" | "aifs_heavy") => {
    setActiveMode("blend");
    if (preset === "equal") setWeights({ ifs: 50, aifs: 50 });
    else if (preset === "ifs_heavy") setWeights({ ifs: 70, aifs: 30 });
    else setWeights({ ifs: 30, aifs: 70 });
  };

  return (
    <div className={`rounded-2xl border border-teal/30 bg-surface-card overflow-hidden shadow-2xl backdrop-blur-xl ${embeddedInBlog ? "my-8" : ""}`}>
      {/* ── Top App Bar ── */}
      <div className="bg-gradient-to-r from-deep-blue/80 via-surface to-deep-blue/60 border-b border-border-subtle p-4 sm:p-5 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="p-2.5 rounded-xl bg-teal/20 text-teal border border-teal/40">
            <Sliders className="h-5 w-5" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-lg sm:text-xl font-black text-text-primary tracking-tight">
                24–72h ECMWF IFS + AIFS Spatial Blend Map
              </h2>
              <span className="text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full bg-accent-rain/20 text-accent-rain border border-accent-rain/40">
                Live GRIB2 Tensors
              </span>
            </div>
            <p className="text-xs text-text-secondary mt-0.5">
              Georeferenced Tamil Nadu &amp; Puducherry district forecast derived directly from ECMWF Open Data GRIB2
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <div className="flex items-center gap-2 bg-surface/90 border border-teal/40 px-3 py-1.5 rounded-xl">
            <Calendar className="h-4 w-4 text-teal" />
            <select
              value={day}
              onChange={(e) => setDay(Number(e.target.value))}
              className="bg-transparent text-xs text-text-primary font-bold focus:outline-none cursor-pointer"
            >
              <option value={1} className="bg-surface text-text-primary">Day 1 (Next 0–24 Hours)</option>
              <option value={2} className="bg-surface text-text-primary">Day 2 (Next 24–48 Hours)</option>
              <option value={3} className="bg-surface text-text-primary">Day 3 (Next 48–72 Hours)</option>
            </select>
          </div>
          {loading && <RefreshCw className="h-4 w-4 text-teal animate-spin" />}
        </div>
      </div>

      {/* ── Main Workspace: Real Leaflet GeoJSON Map on Left, Controls on Right ── */}
      <div className="grid grid-cols-1 lg:grid-cols-12">
        <div className="lg:col-span-8 bg-surface flex flex-col">
          {/* Clean Non-Overlapping Control Toolbar */}
          <div className="px-4 py-2.5 bg-surface/95 border-b border-border-subtle flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <span className="px-2.5 py-1 rounded-lg bg-surface-card border border-border-subtle text-text-primary font-semibold flex items-center gap-1.5">
                <span
                  className="h-2 w-2 rounded-full"
                  style={{ backgroundColor: getColorForRain(selectedDistrict ? getDistrictRainfall(selectedDistrict) : 0) }}
                />
                Layer:{" "}
                <strong className="text-teal uppercase">
                  {activeMode === "blend" ? `IFS ${weights.ifs}% · AIFS ${weights.aifs}%` : activeMode.toUpperCase()}
                </strong>
              </span>
              {data?.day_label && (
                <span className="px-2.5 py-1 rounded-lg bg-surface-card border border-border-subtle text-[11px] text-text-secondary font-mono truncate max-w-[290px]">
                  {data.day_label}
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-3 text-text-secondary">
              <span className="text-[11px] flex items-center gap-1">
                <Eye className="h-3.5 w-3.5 text-teal" />
                {Math.round(opacity * 100)}%
              </span>
              <input
                type="range"
                min={0.35}
                max={1.0}
                step={0.05}
                value={opacity}
                onChange={(e) => setOpacity(parseFloat(e.target.value))}
                className="w-16 accent-teal cursor-pointer"
                title="Marker opacity"
              />
              <label className="text-[11px] flex items-center gap-1 cursor-pointer">
                <input
                  type="checkbox"
                  checked={showLabels}
                  onChange={(e) => setShowLabels(e.target.checked)}
                  className="accent-teal rounded"
                />
                Labels
              </label>
              <button
                type="button"
                onClick={() => setBasemapStyle((s) => (s === "dark" ? "atlas" : "dark"))}
                className="px-2 py-1 rounded-lg bg-white/5 border border-border-subtle hover:bg-white/10 text-[11px] font-medium text-text-primary"
              >
                {basemapStyle === "dark" ? "Dark Map" : "Light Atlas"}
              </button>
            </div>
          </div>

          {/* Interactive Leaflet Map Container */}
          <div className="relative h-[520px] w-full">
            <div ref={mapContainerRef} className="h-full w-full z-0" />
          </div>

          {/* Bottom Legend */}
          <div className="px-4 py-2.5 bg-surface/90 border-t border-border-subtle flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="font-bold text-text-primary text-[11px] uppercase tracking-wider">
              24-Hr Rainfall Scale (mm):
            </span>
            <div className="flex flex-wrap items-center gap-3">
              {COLOR_SCALE.map((item) => (
                <div key={item.label} className="flex items-center gap-1.5">
                  <span
                    className="w-3 h-3 rounded-sm border border-white/20 inline-block"
                    style={{ backgroundColor: item.color }}
                  />
                  <span className="text-[11px] text-text-secondary font-mono">
                    {item.label}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* ── SIDEBAR: BLEND WEIGHTS & SELECTED DISTRICT INSPECTOR (Col 9-12) ── */}
        <div className="lg:col-span-4 bg-surface p-5 sm:p-6 border-t lg:border-t-0 lg:border-l border-border-subtle flex flex-col justify-between space-y-6">
          <div className="space-y-5">
            <div className="p-3.5 rounded-xl bg-teal/10 border border-teal/30 text-xs text-text-secondary leading-relaxed">
              <span className="font-bold text-teal mb-1 flex items-center gap-1">
                <Info className="h-3.5 w-3.5" />
                ECMWF Blend Controls
              </span>
              Adjust weights between Physics-driven <strong>IFS</strong> and Deep-Learning <strong>AIFS-Single</strong> GRIB2 grids. Hover or click any district marker on the map to inspect.
            </div>

            <div className="space-y-2">
              <span className="text-xs font-bold text-text-primary uppercase tracking-wider block">
                Guidance Mode
              </span>
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => setActiveMode("blend")}
                  className={`p-2.5 rounded-xl text-xs font-bold transition-all flex items-center justify-center gap-1.5 ${
                    activeMode === "blend"
                      ? "bg-teal text-surface shadow-md shadow-teal/20"
                      : "bg-surface-card border border-border-subtle text-text-secondary hover:text-text-primary"
                  }`}
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  Multi-Model Blend
                </button>
                <button
                  type="button"
                  onClick={() => setActiveMode("ifs")}
                  className={`p-2.5 rounded-xl text-xs font-bold transition-all flex items-center justify-center gap-1.5 ${
                    activeMode !== "blend"
                      ? "bg-teal text-surface shadow-md shadow-teal/20"
                      : "bg-surface-card border border-border-subtle text-text-secondary hover:text-text-primary"
                  }`}
                >
                  <Layers className="h-3.5 w-3.5" />
                  Single Model
                </button>
              </div>
            </div>

            {activeMode !== "blend" ? (
              <div className="p-4 rounded-xl bg-surface-card border border-border-subtle space-y-2">
                <span className="text-[11px] font-bold text-text-secondary uppercase">
                  Select ECMWF Model (GRIB2)
                </span>
                <div className="grid grid-cols-2 gap-1.5">
                  {[
                    { id: "ifs", name: "ECMWF IFS (Physics)" },
                    { id: "aifs", name: "ECMWF AIFS (AI)" },
                  ].map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      onClick={() => setActiveMode(m.id as "ifs" | "aifs")}
                      className={`p-2 rounded-lg text-xs font-semibold text-left transition-all ${
                        activeMode === m.id
                          ? "bg-teal/20 border border-teal text-teal"
                          : "bg-white/[0.02] border border-transparent text-text-secondary hover:text-text-primary"
                      }`}
                    >
                      {m.name}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-bold text-text-primary uppercase tracking-wider">
                    Blend Ratio
                  </span>
                  <div className="flex gap-1">
                    <button
                      type="button"
                      onClick={() => applyPreset("equal")}
                      className="px-2 py-0.5 rounded text-[10px] font-semibold bg-white/5 hover:bg-teal/20 hover:text-teal border border-border-subtle"
                    >
                      50 / 50
                    </button>
                    <button
                      type="button"
                      onClick={() => applyPreset("ifs_heavy")}
                      className="px-2 py-0.5 rounded text-[10px] font-semibold bg-white/5 hover:bg-teal/20 hover:text-teal border border-border-subtle"
                    >
                      IFS 70%
                    </button>
                    <button
                      type="button"
                      onClick={() => applyPreset("aifs_heavy")}
                      className="px-2 py-0.5 rounded text-[10px] font-semibold bg-white/5 hover:bg-teal/20 hover:text-teal border border-border-subtle"
                    >
                      AIFS 70%
                    </button>
                  </div>
                </div>

                <div className="space-y-3 bg-surface-card p-4 rounded-xl border border-border-subtle">
                  <WeightRow
                    label="ECMWF IFS (Physics GRIB2)"
                    value={weights.ifs}
                    onChange={(v) => setWeights({ ...weights, ifs: v })}
                  />
                  <WeightRow
                    label="ECMWF AIFS-Single (AI GRIB2)"
                    value={weights.aifs}
                    onChange={(v) => setWeights({ ...weights, aifs: v })}
                    highlight
                  />
                </div>
              </div>
            )}

            {selectedDistrict && (
              <div className="p-4 rounded-xl bg-surface-card border border-teal/40 space-y-3">
                <div className="flex items-start justify-between">
                  <div>
                    <span className="text-[10px] font-bold uppercase tracking-wider text-teal">
                      {selectedDistrict.region}
                    </span>
                    <h4 className="text-base font-bold text-text-primary">{selectedDistrict.name}</h4>
                  </div>
                  <div className="text-right">
                    <div
                      className="text-xl font-black"
                      style={{ color: getColorForRain(getDistrictRainfall(selectedDistrict)) }}
                    >
                      {getDistrictRainfall(selectedDistrict)} mm
                    </div>
                    <span className="text-[10px] text-text-secondary uppercase">24-Hr GRIB2</span>
                  </div>
                </div>

                <div className="pt-2 border-t border-border-subtle grid grid-cols-2 gap-2 text-[11px] text-text-secondary font-mono">
                  <div className="bg-white/[0.02] p-1.5 rounded flex justify-between">
                    <span>IFS 24h:</span> <strong className="text-text-primary">{selectedDistrict.models.ecmwf_ifs} mm</strong>
                  </div>
                  <div className="bg-white/[0.02] p-1.5 rounded flex justify-between">
                    <span>AIFS 24h:</span> <strong className="text-text-primary">{selectedDistrict.models.ecmwf_aifs} mm</strong>
                  </div>
                  <div className="bg-teal/10 p-1.5 rounded flex justify-between text-teal">
                    <span>Next 6h IFS:</span> <strong>{selectedDistrict.models.next6h_ifs_mmph} mm/h</strong>
                  </div>
                  <div className="bg-accent-purple/10 p-1.5 rounded flex justify-between text-accent-purple">
                    <span>Next 6h AIFS:</span> <strong>{selectedDistrict.models.next6h_aifs_mmph} mm/h</strong>
                  </div>
                </div>
              </div>
            )}
          </div>

          <div className="pt-4 border-t border-border-subtle/60 text-[11px] text-text-secondary flex items-center justify-between">
            <span>Source: ECMWF Open Data GRIB2</span>
            <span className="text-teal font-medium">19 TN &amp; PY Districts</span>
          </div>
        </div>
      </div>
    </div>
  );
}

function WeightRow({
  label,
  value,
  onChange,
  highlight,
}: {
  label: string;
  value: number;
  onChange: (v: number) => void;
  highlight?: boolean;
}) {
  return (
    <div className={`space-y-1 ${highlight ? "p-2 rounded-lg bg-teal/10 border border-teal/20" : ""}`}>
      <div className="flex items-center justify-between text-xs">
        <span className={`font-semibold ${highlight ? "text-teal" : "text-text-primary"}`}>{label}</span>
        <span className="font-mono text-xs text-text-secondary font-bold">{value}%</span>
      </div>
      <input
        type="range"
        min={0}
        max={100}
        step={5}
        value={value}
        onChange={(e) => onChange(parseInt(e.target.value))}
        className="w-full accent-teal cursor-pointer h-1.5 bg-surface rounded-lg"
      />
    </div>
  );
}
