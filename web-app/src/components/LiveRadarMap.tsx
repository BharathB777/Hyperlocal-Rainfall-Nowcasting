"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import "leaflet/dist/leaflet.css";
import {
  Radio,
  Play,
  Pause,
  RefreshCw,
  Layers,
  Navigation,
  Eye,
  AlertTriangle,
  MapPin,
  Brain,
  Wind,
  X,
  Image as ImageIcon,
} from "lucide-react";
import { API_BASE, fetchLiveRadarMap } from "@/lib/api";
import type {
  LiveRadarMapResponse,
  RadarStationMeta,
  RadarStormCell,
  Station,
} from "@/lib/types";

interface LiveRadarMapProps {
  stations?: Station[];
  pinnedLocation?: { lat: number; lon: number; label: string } | null;
}

const DBZ_LEGEND = [
  { label: "20–27 dBZ", desc: "Light", color: "#38bdf8" },
  { label: "27–34 dBZ", desc: "Light–Mod", color: "#3b82f6" },
  { label: "34–41 dBZ", desc: "Moderate 34+", color: "#a855f7" },
  { label: "41–48 dBZ", desc: "Heavy 41+", color: "#ec4899" },
  { label: "48–55 dBZ", desc: "Very Heavy", color: "#f97316" },
  { label: "55+ dBZ", desc: "Extreme", color: "#fde047" },
];

function buildChevronVectorHtml(bearingDeg: number, accentColor: string, speedKmh: number, toward: string): string {
  return `<div style="position:relative;width:28px;height:28px;pointer-events:none;">
    <div style="transform:rotate(${bearingDeg}deg);width:24px;height:24px;margin:2px auto 0;">
      <svg width="24" height="24" viewBox="0 0 24 24">
        <polygon points="12,1 4,19 12,14.5 20,19" fill="${accentColor}" stroke="#0f172a" stroke-width="1.6" stroke-linejoin="round"/>
        <polygon points="12,4.5 7.5,16 12,13.5 16.5,16" fill="rgba(255,255,255,0.28)"/>
      </svg>
    </div>
    <div style="position:absolute;top:24px;left:50%;transform:translateX(-50%);white-space:nowrap;padding:1px 5px;border-radius:999px;background:rgba(15,23,42,0.88);border:1px solid ${accentColor};color:#f8fafc;font:700 9px/1.2 ui-monospace,monospace;">
      ${Math.round(speedKmh)} km/h ${toward}
    </div>
  </div>`;
}

const RADAR_RING_COLORS: Record<string, string> = {
  kkl: "#06b6d4",
  kkl_ext: "#0284c7",
  shr: "#38bdf8",
  plk: "#a855f7",
  koc: "#10b981",
  tvm: "#f59e0b",
};

export default function LiveRadarMap({ stations = [], pinnedLocation = null }: LiveRadarMapProps) {
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapInstanceRef = useRef<any>(null);
  const layersRef = useRef<{
    baseTile: any;
    refTile: any;
    districtsLayer: any;
    radarOverlay: any;
    ringsGroup: any;
    tracksGroup: any;
    impactsGroup: any;
    stationsGroup: any;
    pinGroup: any;
  }>({
    baseTile: null,
    refTile: null,
    districtsLayer: null,
    radarOverlay: null,
    ringsGroup: null,
    tracksGroup: null,
    impactsGroup: null,
    stationsGroup: null,
    pinGroup: null,
  });

  const [data, setData] = useState<LiveRadarMapResponse | null>(null);
  const [districtGeo, setDistrictGeo] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  // Interactive controls
  const [activeLeadIdx, setActiveLeadIdx] = useState<number>(0);
  const [isPlaying, setIsPlaying] = useState<boolean>(false);
  const [engine, setEngine] = useState<"optical_flow" | "transatunet">("optical_flow");
  const [opacity, setOpacity] = useState<number>(0.86);
  const [basemapStyle, setBasemapStyle] = useState<"dark" | "atlas">("dark");

  // Layer toggles
  const [showRadarOverlay, setShowRadarOverlay] = useState<boolean>(true);
  const [showDistrictBorders, setShowDistrictBorders] = useState<boolean>(true);
  const [showDistrictImpacts, setShowDistrictImpacts] = useState<boolean>(true);
  const [showRadarRings, setShowRadarRings] = useState<boolean>(true);
  const [showStormTracks, setShowStormTracks] = useState<boolean>(true);
  const [showStations, setShowStations] = useState<boolean>(true);

  const [selectedCell, setSelectedCell] = useState<RadarStormCell | null>(null);
  const [previewRadar, setPreviewRadar] = useState<RadarStationMeta | null>(null);

  const loadRadarData = useCallback(
    async (forceRefresh = false) => {
      if (forceRefresh) setRefreshing(true);
      else setLoading(true);
      setError(null);
      try {
        const res = await fetchLiveRadarMap(forceRefresh, engine);
        setData(res);
        if (res.cells.length > 0) {
          setSelectedCell((prev) => prev ?? res.cells[0]);
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to fetch live radar composite");
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [engine]
  );

  // Initial load & idle-aware 10-minute auto-refresh matching IMD DWR cadence
  useEffect(() => {
    loadRadarData(false);
    let lastFetchAt = Date.now();
    const interval = setInterval(() => {
      if (typeof document === "undefined" || document.visibilityState === "visible") {
        lastFetchAt = Date.now();
        loadRadarData(true);
      }
    }, 10 * 60 * 1000);
    const onVisibility = () => {
      if (document.visibilityState === "visible" && Date.now() - lastFetchAt >= 10 * 60 * 1000) {
        lastFetchAt = Date.now();
        loadRadarData(true);
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      clearInterval(interval);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [loadRadarData]);

  // Playback timer (+0 -> +30 -> +60 -> +90 -> +120 min loop)
  useEffect(() => {
    if (!isPlaying || !data?.frames.length) return;
    const timer = setInterval(() => {
      setActiveLeadIdx((idx) => (idx + 1) % data.frames.length);
    }, 1300);
    return () => clearInterval(timer);
  }, [isPlaying, data?.frames.length]);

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
        maxZoom: 12,
        zoomControl: true,
        attributionControl: false,
      });

      const darkTiles = L.tileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
        { maxZoom: 16 }
      ).addTo(map);
      const refTiles = L.tileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
        { maxZoom: 16, pane: "overlayPane", zIndex: 250 }
      ).addTo(map);

      layersRef.current.baseTile = darkTiles;
      layersRef.current.refTile = refTiles;
      layersRef.current.ringsGroup = L.layerGroup().addTo(map);
      layersRef.current.tracksGroup = L.layerGroup().addTo(map);
      layersRef.current.impactsGroup = L.layerGroup().addTo(map);
      layersRef.current.stationsGroup = L.layerGroup().addTo(map);
      layersRef.current.pinGroup = L.layerGroup().addTo(map);
      mapInstanceRef.current = map;

      fetch("/geo/tn_py_districts.geojson")
        .then((r) => (r.ok ? r.json() : null))
        .then((gj) => {
          if (!cancelled && gj) setDistrictGeo(gj);
        })
        .catch(() => {});

      setTimeout(() => map.invalidateSize(), 250);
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

  // Update basemap tile URL when toggled (Dark Slate Navy vs Muted Cartographic Atlas)
  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map || !layersRef.current.baseTile) return;
    if (basemapStyle === "dark") {
      layersRef.current.baseTile.setUrl(
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}"
      );
      if (layersRef.current.refTile) {
        layersRef.current.refTile.setUrl(
          "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}"
        );
        if (!map.hasLayer(layersRef.current.refTile)) layersRef.current.refTile.addTo(map);
      }
    } else {
      layersRef.current.baseTile.setUrl(
        "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}"
      );
      if (layersRef.current.refTile) {
        layersRef.current.refTile.setUrl(
          "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}"
        );
        if (!map.hasLayer(layersRef.current.refTile)) layersRef.current.refTile.addTo(map);
      }
    }
  }, [basemapStyle]);

  // Render crisp TN & PY District GeoJSON Borders
  useEffect(() => {
    let active = true;
    async function syncDistricts() {
      const map = mapInstanceRef.current;
      if (!map) return;
      const L = (await import("leaflet")).default;
      if (!active) return;

      if (layersRef.current.districtsLayer) {
        map.removeLayer(layersRef.current.districtsLayer);
        layersRef.current.districtsLayer = null;
      }
      if (!showDistrictBorders || !districtGeo) return;

      const borderCol = basemapStyle === "dark" ? "#38bdf8" : "#334155";
      const borderOp = basemapStyle === "dark" ? 0.36 : 0.62;
      const layer = L.geoJSON(districtGeo, {
        interactive: false,
        style: () => ({
          color: borderCol,
          weight: basemapStyle === "dark" ? 1.1 : 1.35,
          opacity: borderOp,
          fill: false,
        }),
      }).addTo(map);
      layersRef.current.districtsLayer = layer;
    }
    syncDistricts();
    return () => {
      active = false;
    };
  }, [districtGeo, showDistrictBorders, basemapStyle]);

  // Update georeferenced 6-channel radar mosaic overlay when frame / toggle / opacity changes
  useEffect(() => {
    let active = true;
    async function syncOverlay() {
      const map = mapInstanceRef.current;
      if (!map || !data || !data.frames.length) return;
      const L = (await import("leaflet")).default;
      if (!active) return;

      if (layersRef.current.radarOverlay) {
        map.removeLayer(layersRef.current.radarOverlay);
        layersRef.current.radarOverlay = null;
      }
      if (!showRadarOverlay) return;

      const frame = data.frames[activeLeadIdx] ?? data.frames[0];
      if (!frame?.overlay_data_uri) return;

      const bounds: [[number, number], [number, number]] = data.bbox;
      const overlay = L.imageOverlay(frame.overlay_data_uri, bounds, {
        opacity,
        interactive: false,
        zIndex: 300,
      });
      overlay.on("add", () => {
        const el = overlay.getElement();
        if (el) el.style.imageRendering = "pixelated";
      });
      overlay.addTo(map);
      layersRef.current.radarOverlay = overlay;
    }
    syncOverlay();
    return () => {
      active = false;
    };
  }, [data, activeLeadIdx, showRadarOverlay, opacity]);

  // Render the 5 IMD DWR Radar coverage rings & clickable station pins
  useEffect(() => {
    let active = true;
    async function syncRings() {
      const map = mapInstanceRef.current;
      const grp = layersRef.current.ringsGroup;
      if (!map || !grp || !data) return;
      const L = (await import("leaflet")).default;
      if (!active) return;

      grp.clearLayers();
      if (!showRadarRings) return;

      data.radars.forEach((r) => {
        const col = RADAR_RING_COLORS[r.id] || "#38bdf8";
        L.circle([r.lat, r.lon], {
          radius: r.range_km * 1000,
          color: col,
          weight: r.id === "kkl_ext" ? 1.0 : 1.3,
          opacity: r.id === "kkl_ext" ? 0.45 : 0.75,
          dashArray: r.id === "plk" ? "4 4" : "6 6",
          fillColor: col,
          fillOpacity: 0.02,
        })
          .bindTooltip(`${r.name} (${r.range_km} km)`, { sticky: false })
          .addTo(grp);

        const pin = L.circleMarker([r.lat, r.lon], {
          radius: 6,
          color: "#ffffff",
          weight: 2,
          fillColor: col,
          fillOpacity: 1,
        }).addTo(grp);

        pin.bindPopup(
          `<div style="min-width:200px;font-family:sans-serif;color:#0f172a">
            <div style="font-weight:700;font-size:13px;margin-bottom:4px">${r.name}</div>
            <div style="font-size:11px;color:#334155"><b>Band:</b> ${r.band} · <b>Range:</b> ${r.range_km} km</div>
            <div style="font-size:11px;color:#334155"><b>Coverage:</b> ${r.coverage_area}</div>
            <div style="font-size:11px;color:#0284c7;margin-top:4px"><b>Last Frame:</b> ${r.last_frame_ist}</div>
          </div>`
        );
      });
    }
    syncRings();
    return () => {
      active = false;
    };
  }, [data, showRadarRings]);

  // Render Storm Cells + Projected Trajectories (+30/+60/+90 min)
  useEffect(() => {
    let active = true;
    async function syncTracks() {
      const map = mapInstanceRef.current;
      const grp = layersRef.current.tracksGroup;
      if (!map || !grp || !data) return;
      const L = (await import("leaflet")).default;
      if (!active) return;

      grp.clearLayers();
      if (!showStormTracks) return;

      const activeLeadMin = data.frames[activeLeadIdx]?.lead_min ?? 0;

      data.cells.forEach((c) => {
        const coreCol =
          c.max_dbz >= 55
            ? "#fde047"
            : c.max_dbz >= 48
              ? "#f97316"
              : c.max_dbz >= 41
                ? "#ec4899"
                : "#a855f7";
        const coords = c.trajectory.map((pt) => [pt.lat, pt.lon] as [number, number]);

        if (coords.length > 1) {
          L.polyline(coords, {
            color: coreCol,
            weight: 2.4,
            dashArray: "5 4",
            opacity: 0.85,
          }).addTo(grp);
        }

        // Trajectory future dots (+30, +60, +90 min)
        c.trajectory.slice(1).forEach((pt) => {
          const isHighlighted = pt.lead_min === activeLeadMin;
          L.circleMarker([pt.lat, pt.lon], {
            radius: isHighlighted ? 6.5 : 3.5,
            color: isHighlighted ? "#ffffff" : coreCol,
            weight: isHighlighted ? 2 : 1.5,
            fillColor: isHighlighted ? coreCol : "#0f172a",
            fillOpacity: 0.85,
          })
            .bindTooltip(`+${pt.lead_min}m (${pt.clock_ist} IST)`, { direction: "top" })
            .addTo(grp);
        });

        // Translucent core halo (never obscures radar band below)
        const core = L.circleMarker([c.lat, c.lon], {
          radius: Math.min(13, Math.max(7, c.max_dbz / 5)),
          color: "#ffffff",
          weight: 2,
          opacity: 0.75,
          fillColor: coreCol,
          fillOpacity: 0.35,
        }).addTo(grp);

        // Directional chevron vector pointer + speed pill when cell motion is resolved
        if (c.bearing_deg !== null && c.speed_kmh >= 2) {
          const arrowMarker = L.marker([c.lat, c.lon], {
            interactive: false,
            icon: L.divIcon({
              className: "",
              iconSize: [28, 28],
              iconAnchor: [14, 14],
              html: buildChevronVectorHtml(c.bearing_deg, coreCol, c.speed_kmh, c.toward),
            }),
          });
          arrowMarker.addTo(grp);
        }

        core.bindPopup(
          `<div style="min-width:210px;font-family:sans-serif;color:#0f172a">
            <div style="font-weight:800;font-size:13px">${c.id} · Near ${c.nearest_district}</div>
            <div style="font-size:12px;margin-top:4px">
              <b>Peak Intensity:</b> ${c.max_dbz} dBZ (~${c.rain_rate_mmph} mm/h, ${c.intensity})<br/>
              <b>Motion Vector:</b> ${c.speed_kmh > 0 ? `${c.speed_kmh} km/h toward ${c.toward}` : "Quasi-stationary"}<br/>
              <b>Cell Footprint:</b> ${c.area_km2} km²
            </div>
            <div style="font-size:11px;color:#0369a1;margin-top:6px;border-top:1px solid #e2e8f0;padding-top:4px">
              <b>Track:</b> ${c.trajectory.map((t) => `${t.lead_min === 0 ? "Now" : `+${t.lead_min}m`} (${t.clock_ist})`).join(" → ")}
            </div>
          </div>`
        );
        core.on("click", () => setSelectedCell(c));
      });
    }
    syncTracks();
    return () => {
      active = false;
    };
  }, [data, showStormTracks, activeLeadIdx]);

  // Render haloed District Impact & ETA Callout Pills
  useEffect(() => {
    let active = true;
    async function syncImpacts() {
      const grp = layersRef.current.impactsGroup;
      if (!grp || !data) return;
      const L = (await import("leaflet")).default;
      if (!active) return;

      grp.clearLayers();
      if (!showDistrictImpacts || !data.district_impacts?.length) return;

      data.district_impacts.slice(0, 8).forEach((imp) => {
        const badgeCol =
          imp.peak_dbz >= 48
            ? "#f97316"
            : imp.peak_dbz >= 41
              ? "#ec4899"
              : imp.peak_dbz >= 34
                ? "#a855f7"
                : "#38bdf8";
        const isDark = basemapStyle === "dark";
        const bg = isDark ? "rgba(15, 23, 42, 0.88)" : "rgba(255, 255, 255, 0.92)";
        const fg = isDark ? "#f8fafc" : "#0f172a";
        const sub = isDark ? "#cbd5e1" : "#334155";
        L.marker([imp.lat, imp.lon], {
          icon: L.divIcon({
            className: "",
            iconSize: [0, 0],
            html: `<div style="transform:translate(-50%,-50%);white-space:nowrap;padding:3px 8px;border-radius:999px;background:${bg};border:1.5px solid ${badgeCol};box-shadow:0 2px 8px rgba(0,0,0,0.35);font-family:sans-serif;">
              <div style="display:flex;align-items:center;gap:5px;font-size:11px;font-weight:800;color:${fg};line-height:1.15;">
                <span style="width:7px;height:7px;border-radius:999px;background:${badgeCol};display:inline-block;"></span>
                ${imp.district} · ${imp.severity}
              </div>
              <div style="font-size:9.5px;font-weight:700;color:${sub};font-family:ui-monospace,monospace;text-align:center;margin-top:1px;">
                ${imp.eta_window_ist} IST
              </div>
            </div>`,
          }),
        })
          .bindTooltip(`${imp.district}: Peak ~${imp.peak_dbz} dBZ (${imp.severity}) · ${imp.eta_window_ist} IST`)
          .addTo(grp);
      });
    }
    syncImpacts();
    return () => {
      active = false;
    };
  }, [data, showDistrictImpacts, basemapStyle]);

  // Render Surface Stations layer
  useEffect(() => {
    let active = true;
    async function syncStations() {
      const grp = layersRef.current.stationsGroup;
      if (!grp || !mapInstanceRef.current) return;
      const L = (await import("leaflet")).default;
      if (!active) return;

      grp.clearLayers();
      if (!showStations || !stations.length) return;

      stations.forEach((s) => {
        const rain = s.latest_reading?.rainfall_mm ?? 0;
        const isPws = s.source === "ambient";
        const col = rain > 0.2 ? "#38bdf8" : isPws ? "#10b981" : "#94a3b8";
        L.circleMarker([s.lat, s.lon], {
          radius: 4.5,
          color: "#0f172a",
          weight: 1.5,
          fillColor: col,
          fillOpacity: 0.9,
        })
          .bindTooltip(
            `${s.name}: ${s.latest_reading?.temp_c?.toFixed(1) ?? "—"}°C, ${rain.toFixed(1)} mm`,
            { direction: "top" }
          )
          .addTo(grp);
      });
    }
    syncStations();
    return () => {
      active = false;
    };
  }, [stations, showStations]);

  // Render searched Pincode pin if provided
  useEffect(() => {
    let active = true;
    async function syncPin() {
      const map = mapInstanceRef.current;
      const grp = layersRef.current.pinGroup;
      if (!map || !grp) return;
      const L = (await import("leaflet")).default;
      if (!active) return;

      grp.clearLayers();
      if (!pinnedLocation) return;

      L.circleMarker([pinnedLocation.lat, pinnedLocation.lon], {
        radius: 9,
        color: "#ffffff",
        weight: 2.5,
        fillColor: "#ec4899",
        fillOpacity: 0.95,
      })
        .bindPopup(`<b>Pinned Pincode</b><br/>${pinnedLocation.label}`)
        .addTo(grp)
        .openPopup();
      map.flyTo([pinnedLocation.lat, pinnedLocation.lon], 9, { duration: 0.8 });
    }
    syncPin();
    return () => {
      active = false;
    };
  }, [pinnedLocation]);

  const currentFrame = data?.frames[activeLeadIdx] ?? data?.frames[0];

  return (
    <div id="live-radar" className="glass-card border border-teal/30 overflow-hidden mb-8">
      {/* ── Header Bar ── */}
      <div className="bg-gradient-to-r from-deep-blue/80 via-surface to-deep-blue/60 border-b border-border-subtle p-4 sm:p-5 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-accent-green/15 border border-accent-green/40 text-[11px] font-bold text-accent-green">
              <span className="h-2 w-2 rounded-full bg-accent-green pulse-live" />
              6-CHANNEL IMD DWR MOSAIC (0–500 KM)
            </span>
            <h2 className="text-lg sm:text-xl font-bold text-text-primary tracking-tight">
              Tamil Nadu &amp; Puducherry Live Radar &amp; Storm Motion Tracker
            </h2>
          </div>
          <p className="text-xs text-text-secondary mt-1">
            Fuses Chennai Pallikaranai X-DWR, Sriharikota, Karaikal (0–250 km + 500 km Offshore Ring), Kochi &amp; Thiruvananthapuram · Projections +30 to +120 min · Tab-aware 10-min refresh
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span className="px-3 py-1.5 rounded-xl bg-surface/80 border border-border-subtle text-xs text-text-secondary font-mono">
            {data ? `${data.radar_time_ist} (${Math.round(data.age_min)}m ago)` : "Loading radar..."}
          </span>

          {/* Engine toggle */}
          <div className="flex rounded-xl overflow-hidden border border-border-subtle bg-surface/80 text-xs">
            <button
              type="button"
              onClick={() => setEngine("optical_flow")}
              className={`px-3 py-1.5 font-semibold transition-colors flex items-center gap-1 ${
                engine === "optical_flow" ? "bg-teal text-white" : "text-text-secondary hover:text-text-primary"
              }`}
            >
              <Wind className="h-3.5 w-3.5" /> Optical Flow
            </button>
            <button
              type="button"
              onClick={() => setEngine("transatunet")}
              className={`px-3 py-1.5 font-semibold transition-colors flex items-center gap-1 ${
                engine === "transatunet" ? "bg-accent-purple text-white" : "text-text-secondary hover:text-text-primary"
              }`}
            >
              <Brain className="h-3.5 w-3.5" /> TransAtU-Net
            </button>
          </div>

          <button
            type="button"
            onClick={() => loadRadarData(true)}
            disabled={refreshing || loading}
            className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-teal/20 border border-teal/40 text-teal hover:bg-teal hover:text-white text-xs font-semibold transition-all disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            {refreshing ? "Fetching IMD..." : "Fetch Live Radars"}
          </button>
        </div>
      </div>

      {/* ── Main Interactive Workspace: Map (Left 8) + Controls & Cells (Right 4) ── */}
      <div className="grid grid-cols-1 lg:grid-cols-12">
        {/* LEFT: Leaflet Map + Playback Scrubber */}
        <div className="lg:col-span-8 flex flex-col bg-[#060f1d]">
          {/* Playback Timeline Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 bg-surface/80 border-b border-border-subtle">
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setIsPlaying((p) => !p)}
                className="flex items-center gap-1.5 px-3 py-1 rounded-lg bg-teal text-white text-xs font-bold hover:bg-teal/90 transition-colors"
              >
                {isPlaying ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
                {isPlaying ? "Pause" : "Animate"}
              </button>
              <div className="flex flex-wrap items-center gap-1">
                {(data?.frames ?? []).map((f, idx) => (
                  <button
                    key={f.lead_min}
                    type="button"
                    onClick={() => {
                      setIsPlaying(false);
                      setActiveLeadIdx(idx);
                    }}
                    className={`px-2.5 py-1 rounded-lg text-xs font-semibold transition-all ${
                      activeLeadIdx === idx
                        ? "bg-accent-rain text-slate-950 shadow-sm"
                        : "bg-white/5 text-text-secondary hover:text-text-primary hover:bg-white/10"
                    }`}
                  >
                    {f.label} <span className="opacity-75 font-mono text-[10px]">({f.clock_ist})</span>
                  </button>
                ))}
              </div>
            </div>

            <div className="flex items-center gap-2 text-xs text-text-secondary">
              <Eye className="h-3.5 w-3.5 text-teal" />
              <input
                type="range"
                min={0.25}
                max={1.0}
                step={0.05}
                value={opacity}
                onChange={(e) => setOpacity(parseFloat(e.target.value))}
                className="w-20 accent-teal cursor-pointer"
                title="Radar echo opacity"
              />
              <button
                type="button"
                onClick={() => setBasemapStyle((s) => (s === "dark" ? "atlas" : "dark"))}
                className="px-2.5 py-1 rounded-lg bg-white/5 border border-border-subtle hover:bg-white/10 text-[11px] font-medium"
              >
                {basemapStyle === "dark" ? "Dark Radar" : "Light Atlas"}
              </button>
            </div>
          </div>

          {/* Map Container */}
          <div className="relative h-[520px] w-full">
            <div ref={mapContainerRef} className="h-full w-full z-0" />

            {loading && (
              <div className="absolute inset-0 z-10 bg-surface/75 backdrop-blur-sm flex items-center justify-center">
                <div className="flex items-center gap-2.5 text-sm text-text-primary font-semibold">
                  <RefreshCw className="h-5 w-5 animate-spin text-teal" />
                  Loading 6-channel radar mosaic &amp; storm tracks...
                </div>
              </div>
            )}

            {error && (
              <div className="absolute top-3 left-14 right-3 z-20 p-3 rounded-xl bg-red-500/15 border border-red-500/40 text-xs text-red-200 flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            {/* Floating Active Frame Badge */}
            {currentFrame && (
              <div className="absolute bottom-3 left-3 z-10 px-3 py-1.5 rounded-xl bg-surface/90 border border-border-subtle backdrop-blur-md text-xs text-text-primary flex items-center gap-2 pointer-events-none">
                <Radio className="h-3.5 w-3.5 text-accent-rain" />
                <span>
                  Frame: <strong>{currentFrame.label}</strong> ({currentFrame.clock_ist} IST) · Peak{" "}
                  <strong>{currentFrame.max_dbz} dBZ</strong>
                </span>
              </div>
            )}
          </div>

          {/* Reflectivity dBZ Colorbar Legend */}
          <div className="px-4 py-2.5 bg-surface/90 border-t border-border-subtle flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="font-bold text-[11px] uppercase tracking-wider text-text-primary">
              Reflectivity (dBZ):
            </span>
            <div className="flex flex-wrap items-center gap-3">
              {DBZ_LEGEND.map((item) => (
                <div key={item.label} className="flex items-center gap-1.5">
                  <span
                    className="w-3 h-3 rounded-sm inline-block border border-white/20"
                    style={{ backgroundColor: item.color }}
                  />
                  <span className="text-[11px] text-text-secondary font-mono">
                    {item.label} <span className="opacity-70">({item.desc})</span>
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* RIGHT: Layer Toggles, Active Storm Cells & 6-Channel Radar Network */}
        <div className="lg:col-span-4 bg-surface border-t lg:border-t-0 lg:border-l border-border-subtle p-4 sm:p-5 flex flex-col gap-5 max-h-[640px] overflow-y-auto">
          {/* Layer Controls */}
          <div className="p-3.5 rounded-xl bg-surface-card border border-border-subtle space-y-2.5">
            <div className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-teal">
              <Layers className="h-3.5 w-3.5" /> Radar Map Layers
            </div>
            <div className="grid grid-cols-1 gap-2 text-xs text-text-primary">
              <label className="flex items-center justify-between cursor-pointer">
                <span>Live 6-Channel Echo Composite</span>
                <input
                  type="checkbox"
                  checked={showRadarOverlay}
                  onChange={(e) => setShowRadarOverlay(e.target.checked)}
                  className="accent-teal"
                />
              </label>
              <label className="flex items-center justify-between cursor-pointer">
                <span>TN &amp; PY District Borders</span>
                <input
                  type="checkbox"
                  checked={showDistrictBorders}
                  onChange={(e) => setShowDistrictBorders(e.target.checked)}
                  className="accent-teal"
                />
              </label>
              <label className="flex items-center justify-between cursor-pointer">
                <span>District Impact &amp; ETA Callouts</span>
                <input
                  type="checkbox"
                  checked={showDistrictImpacts}
                  onChange={(e) => setShowDistrictImpacts(e.target.checked)}
                  className="accent-teal"
                />
              </label>
              <label className="flex items-center justify-between cursor-pointer">
                <span>IMD DWR Range Rings (6 Channels)</span>
                <input
                  type="checkbox"
                  checked={showRadarRings}
                  onChange={(e) => setShowRadarRings(e.target.checked)}
                  className="accent-teal"
                />
              </label>
              <label className="flex items-center justify-between cursor-pointer">
                <span>Storm Cell Tracks (+30/+60/+90m)</span>
                <input
                  type="checkbox"
                  checked={showStormTracks}
                  onChange={(e) => setShowStormTracks(e.target.checked)}
                  className="accent-teal"
                />
              </label>
              <label className="flex items-center justify-between cursor-pointer">
                <span>Surface Weather Stations ({stations.length})</span>
                <input
                  type="checkbox"
                  checked={showStations}
                  onChange={(e) => setShowStations(e.target.checked)}
                  className="accent-teal"
                />
              </label>
            </div>
            {data && !data.motion_ok && (
              <p className="text-[11px] text-amber-300/90 bg-amber-500/10 border border-amber-500/30 rounded-lg p-2">
                Single radar scan loaded; collect 2+ frames 10 min apart via{" "}
                <code>python rainnow.py radar-collect</code> for live optical-flow motion vectors.
              </p>
            )}
          </div>

          {/* District Impact & Downwind ETA Summary */}
          {data?.district_impacts && data.district_impacts.length > 0 && (
            <div className="space-y-2">
              <div className="text-xs font-bold uppercase tracking-wider text-text-primary flex items-center justify-between">
                <span>District Rain Callouts ({data.district_impacts.length})</span>
                <span className="text-[10px] font-mono text-teal">0–120m</span>
              </div>
              <div className="grid grid-cols-1 gap-1.5 max-h-40 overflow-y-auto pr-1">
                {data.district_impacts.map((imp) => (
                  <button
                    key={imp.district}
                    type="button"
                    onClick={() => mapInstanceRef.current?.flyTo([imp.lat, imp.lon], 9, { duration: 0.5 })}
                    className="w-full text-left px-2.5 py-1.5 rounded-lg bg-surface-card border border-border-subtle hover:border-teal/50 transition-colors flex items-center justify-between text-xs"
                  >
                    <div>
                      <span className="font-bold text-text-primary">{imp.district}</span>
                      <span className="text-text-secondary"> · {imp.severity}</span>
                    </div>
                    <span className="font-mono text-[11px] text-teal font-semibold">
                      {imp.eta_window_ist}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* Tracked Storm Cells */}
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold uppercase tracking-wider text-text-primary flex items-center gap-1.5">
                <Navigation className="h-3.5 w-3.5 text-accent-warn" />
                Active Storm Cells ({data?.cells.length ?? 0})
              </span>
              <span className="text-[11px] text-text-secondary">Click to inspect</span>
            </div>

            {data && data.cells.length > 0 ? (
              <div className="space-y-2 max-h-52 overflow-y-auto pr-1">
                {data.cells.map((cell) => {
                  const isSel = selectedCell?.id === cell.id;
                  return (
                    <button
                      key={cell.id}
                      type="button"
                      onClick={() => {
                        setSelectedCell(cell);
                        mapInstanceRef.current?.flyTo([cell.lat, cell.lon], 8, { duration: 0.6 });
                      }}
                      className={`w-full text-left p-2.5 rounded-xl border transition-all text-xs ${
                        isSel
                          ? "bg-teal/15 border-teal text-text-primary"
                          : "bg-surface-card border-border-subtle text-text-secondary hover:border-teal/50"
                      }`}
                    >
                      <div className="flex items-center justify-between font-bold text-text-primary">
                        <span>
                          {cell.id} · Near {cell.nearest_district}
                        </span>
                        <span className="text-accent-warn font-mono">{cell.max_dbz} dBZ</span>
                      </div>
                      <div className="mt-1 flex items-center justify-between text-[11px]">
                        <span>
                          ~{cell.rain_rate_mmph} mm/h ({cell.intensity})
                        </span>
                        <span className="font-mono text-accent-rain">
                          {cell.speed_kmh > 0 ? `${cell.speed_kmh} km/h → ${cell.toward}` : "Stationary"}
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>
            ) : (
              <div className="p-3 rounded-xl bg-surface-card border border-border-subtle text-xs text-text-secondary">
                No intense convective cores (&ge;30 dBZ) currently detected across Tamil Nadu &amp; Puducherry.
              </div>
            )}
          </div>

          {/* 6-Channel IMD Network Cards (Click to view raw IMD DWR image) */}
          <div className="space-y-2">
            <div className="text-xs font-bold uppercase tracking-wider text-text-primary flex items-center gap-1.5">
              <ImageIcon className="h-3.5 w-3.5 text-teal" />
              6-Channel State Coverage (Inspect Raw Feed)
            </div>
            <div className="space-y-1.5">
              {(data?.radars ?? []).map((r) => (
                <button
                  key={r.id}
                  type="button"
                  onClick={() => setPreviewRadar(r)}
                  className="w-full text-left px-3 py-2 rounded-xl bg-surface-card border border-border-subtle hover:border-teal/60 transition-all flex items-center justify-between gap-2 text-xs"
                >
                  <div className="min-w-0">
                    <div className="font-semibold text-text-primary truncate flex items-center gap-1.5">
                      <span
                        className="h-2 w-2 rounded-full shrink-0"
                        style={{ backgroundColor: RADAR_RING_COLORS[r.id] || "#38bdf8" }}
                      />
                      {r.name}
                    </div>
                    <div className="text-[10px] text-text-secondary truncate">{r.coverage_area}</div>
                  </div>
                  <span className="shrink-0 text-[10px] font-mono px-2 py-0.5 rounded bg-white/5 text-teal">
                    {r.range_km} km
                  </span>
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>

      {/* Raw IMD DWR Frame Preview Modal */}
      {previewRadar && (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => setPreviewRadar(null)}
        >
          <div
            className="bg-surface border border-teal/40 rounded-2xl max-w-2xl w-full overflow-hidden shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between px-4 py-3 border-b border-border-subtle">
              <div>
                <div className="text-sm font-bold text-text-primary">{previewRadar.name}</div>
                <div className="text-xs text-text-secondary">
                  {previewRadar.band} · {previewRadar.range_km} km range · {previewRadar.last_frame_ist}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setPreviewRadar(null)}
                className="p-1.5 rounded-lg bg-white/5 hover:bg-white/15 text-text-secondary"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="p-4 bg-[#060f1d] flex flex-col items-center">
              <img
                src={`${API_BASE}${previewRadar.raw_url}?t=${encodeURIComponent(previewRadar.last_frame_ist)}`}
                alt={previewRadar.name}
                className="max-h-[460px] w-auto rounded-lg border border-border-subtle"
              />
              <p className="text-[11px] text-text-secondary mt-2 flex items-center gap-1">
                <MapPin className="h-3 w-3 text-teal" /> Coverage: {previewRadar.coverage_area}
              </p>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
