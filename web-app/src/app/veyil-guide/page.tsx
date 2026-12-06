"use client";

import { useEffect, useState } from "react";
import {
  MapPin,
  Sun,
  CloudRain,
  Wind,
  Droplets,
  Clock,
  HelpCircle,
  RefreshCw,
  CheckCircle2,
  AlertTriangle,
  XCircle,
  X,
} from "lucide-react";
import { fetchClothesDryingCheck } from "@/lib/api";
import type { ClothesDryingResponse } from "@/lib/types";

const STORAGE_KEY_PIN = "nowcast_tn_saved_pin";

export default function VeyilGuidePage() {
  const [pin, setPin] = useState<string>("605009");
  const [showScience, setShowScience] = useState<boolean>(false);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ClothesDryingResponse | null>(null);

  useEffect(() => {
    const saved = typeof window !== "undefined" ? localStorage.getItem(STORAGE_KEY_PIN) : null;
    const initPin = saved && /^6[0-4]\d{4}$/.test(saved) ? saved : "605009";
    setPin(initPin);
    runCheck({ pin: initPin });
  }, []);

  async function runCheck(opts: { pin?: string; lat?: number; lon?: number }) {
    setLoading(true);
    setError(null);
    if (opts.pin && /^6[0-4]\d{4}$/.test(opts.pin) && typeof window !== "undefined") {
      localStorage.setItem(STORAGE_KEY_PIN, opts.pin);
    }
    try {
      const res = await fetchClothesDryingCheck(opts);
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to compute solar drying index");
    } finally {
      setLoading(false);
    }
  }

  function handleGps() {
    if (!navigator.geolocation) {
      setError("Geolocation is not supported by this browser.");
      return;
    }
    setLoading(true);
    navigator.geolocation.getCurrentPosition(
      (pos) => runCheck({ lat: pos.coords.latitude, lon: pos.coords.longitude }),
      () => {
        setLoading(false);
        setError("Location permission denied. Enter any Tamil Nadu / Puducherry PIN code.");
      },
      { timeout: 10000 }
    );
  }

  const verdictStyles =
    result?.status === "yes"
      ? "bg-emerald-500/15 border-emerald-400/50 text-emerald-100"
      : result?.status === "caution"
      ? "bg-amber-500/15 border-amber-400/50 text-amber-100"
      : "bg-red-500/15 border-red-400/50 text-red-100";

  return (
    <div className="min-h-screen py-8 px-4 sm:px-6 lg:px-8 max-w-4xl mx-auto">
      <div className="rounded-3xl border border-amber-500/35 bg-gradient-to-b from-[#1e150a] via-[#171109] to-[#0f0c07] overflow-hidden shadow-2xl">
        {/* ── Header ── */}
        <div className="flex items-center justify-between px-6 pt-6 pb-3 border-b border-amber-500/20">
          <div>
            <span className="text-[11px] font-bold uppercase tracking-wider text-amber-400">
              வெயில் &amp; உலர் நிலை · Outdoor Solar &amp; Breeze Index
            </span>
            <h1 className="text-xl sm:text-2xl font-extrabold text-white mt-0.5">
              Veyil Guide — Outdoor Drying &amp; Evaporation Check
            </h1>
          </div>
          <button
            type="button"
            onClick={() => setShowScience((v) => !v)}
            className="h-9 w-9 rounded-full bg-amber-500/15 hover:bg-amber-500/30 border border-amber-400/40 flex items-center justify-center text-amber-300 transition-colors"
            title="Atmospheric Evaporation Physics"
          >
            {showScience ? <X className="h-4 w-4" /> : <HelpCircle className="h-4 w-4" />}
          </button>
        </div>

        {/* ── Hero: Solar + Breeze Vector Illustration & Tamil Title ── */}
        <div className="px-6 py-6 text-center space-y-4">
          <svg
            viewBox="0 0 360 110"
            className="w-full max-w-sm mx-auto"
            aria-label="Solar radiation and breeze drying graphic"
          >
            {/* Sunburst Rays */}
            <circle cx="95" cy="48" r="24" fill="#f59e0b" />
            <circle cx="95" cy="48" r="34" fill="#f59e0b" opacity="0.22" />
            <g stroke="#fbbf24" strokeWidth="2.5" strokeLinecap="round">
              <line x1="95" y1="8" x2="95" y2="17" />
              <line x1="95" y1="79" x2="95" y2="88" />
              <line x1="55" y1="48" x2="64" y2="48" />
              <line x1="126" y1="48" x2="135" y2="48" />
              <line x1="67" y1="20" x2="73" y2="26" />
              <line x1="117" y1="70" x2="123" y2="76" />
              <line x1="123" y1="20" x2="117" y2="26" />
              <line x1="73" y1="70" x2="67" y2="76" />
            </g>
            {/* Terrace Breeze Waves */}
            <path d="M 155 38 Q 205 26, 255 38 T 330 34" fill="none" stroke="#38bdf8" strokeWidth="3" strokeLinecap="round" />
            <path d="M 165 56 Q 215 44, 265 56 T 340 52" fill="none" stroke="#34d399" strokeWidth="3" strokeLinecap="round" />
            <path d="M 150 74 Q 200 62, 250 74 T 320 70" fill="none" stroke="#fbbf24" strokeWidth="2.5" strokeLinecap="round" opacity="0.7" />
          </svg>

          <div>
            <h2 className="text-2xl sm:text-3xl font-extrabold text-amber-100">
              இன்று வெயிலில் காயவைக்கலாமா?
            </h2>
            <p className="text-xs sm:text-sm text-amber-200/75 mt-1">
              Real-time Saturation Vapor Pressure Deficit (VPD), solar heat, wind speed &amp; 90-min radar rain check.
            </p>
          </div>
        </div>

        {showScience && (
          <div className="mx-6 mb-5 p-4 rounded-2xl bg-amber-950/40 border border-amber-500/30 text-xs text-amber-100/85 space-y-1.5 leading-relaxed">
            <strong className="text-amber-300 block">Boundary-Layer Drying Physics</strong>
            <p>
              Computes hourly Saturation Vapor Pressure Deficit (<em>VPD = e<sub>s</sub>(T) &times; (1 - RH/100)</em>), aerodynamic wind speed, solar shortwave flux, ECMWF IFS/AIFS 3-hour precipitation, and live 6-channel IMD radar echo arrival risk for any Tamil Nadu or Puducherry PIN code.
            </p>
          </div>
        )}

        {/* ── Live Verdict & Hourly Solar/VPD Breakdown ── */}
        <div className="px-6 pb-6 space-y-5">
          {loading && (
            <div className="p-5 rounded-2xl bg-white/5 border border-amber-500/20 flex items-center justify-center gap-2.5 text-sm text-amber-200">
              <RefreshCw className="h-4 w-4 animate-spin text-amber-400" />
              Calculating VPD drying rate, ECMWF forecast &amp; live radar risk...
            </div>
          )}

          {error && (
            <div className="p-4 rounded-xl bg-red-500/15 border border-red-400/40 text-xs text-red-200 flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {result && !loading && (
            <div className="space-y-4">
              <div className={`p-5 rounded-2xl border ${verdictStyles} space-y-2.5`}>
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <div className="text-xs font-mono opacity-85 flex items-center gap-1">
                      <MapPin className="h-3.5 w-3.5" />
                      {result.location.pincode ? `${result.location.pincode} · ` : ""}
                      {result.location.name} ({result.location.district})
                    </div>
                    <h3 className="text-xl sm:text-2xl font-extrabold text-white mt-1">
                      {result.verdict_ta}
                    </h3>
                    <div className="text-sm font-semibold text-white/90">{result.verdict_en}</div>
                  </div>
                  {result.status === "yes" ? (
                    <CheckCircle2 className="h-8 w-8 text-emerald-400 shrink-0" />
                  ) : result.status === "caution" ? (
                    <AlertTriangle className="h-8 w-8 text-amber-400 shrink-0" />
                  ) : (
                    <XCircle className="h-8 w-8 text-red-400 shrink-0" />
                  )}
                </div>

                <p className="text-xs sm:text-sm text-white/85 leading-relaxed">{result.summary}</p>

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 pt-2 text-xs">
                  <div className="bg-black/30 p-2.5 rounded-xl">
                    <span className="text-[10px] opacity-75 block">Est. Drying Time</span>
                    <strong className="text-white">{result.est_drying_hours}</strong>
                  </div>
                  <div className="bg-black/30 p-2.5 rounded-xl">
                    <span className="text-[10px] opacity-75 block">VPD Evaporation Score</span>
                    <strong className="text-amber-300">{result.metrics.avg_score} / 100</strong>
                  </div>
                  <div className="bg-black/30 p-2.5 rounded-xl">
                    <span className="text-[10px] opacity-75 block">Avg Humidity</span>
                    <strong className="text-white">{result.metrics.avg_rh_pct}%</strong>
                  </div>
                  <div className="bg-black/30 p-2.5 rounded-xl">
                    <span className="text-[10px] opacity-75 block">ECMWF Next 3h</span>
                    <strong className="text-white">{result.metrics.ecmwf_3h_mm} mm</strong>
                  </div>
                </div>
              </div>

              {/* Hourly Drying Window Grid */}
              <div className="p-4 rounded-2xl bg-white/[0.03] border border-amber-500/20 space-y-3">
                <div className="text-xs font-bold uppercase tracking-wider text-amber-200 flex items-center gap-1.5">
                  <Clock className="h-3.5 w-3.5 text-amber-400" />
                  Next 10-Hour Solar, Breeze &amp; Rain Timeline
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
                  {result.hourly_windows.map((w, idx) => (
                    <div
                      key={idx}
                      className={`p-2.5 rounded-xl border text-xs ${
                        w.safe_to_dry ? "bg-white/[0.03] border-amber-500/20" : "bg-red-500/15 border-red-400/40"
                      }`}
                    >
                      <div className="font-bold text-white flex items-center justify-between">
                        <span>{w.time_ist}</span>
                        {w.rain_prob_pct >= 30 ? (
                          <CloudRain className="h-3.5 w-3.5 text-sky-400" />
                        ) : (
                          <Sun className="h-3.5 w-3.5 text-amber-400" />
                        )}
                      </div>
                      <div className="text-[11px] text-amber-100/80 mt-1 space-y-0.5 font-mono">
                        <div>{w.temp_c}°C · {w.rh_pct}% RH</div>
                        <div className="flex items-center gap-1">
                          <Wind className="h-3 w-3" /> {w.wind_kmh} km/h · VPD {w.vpd_kpa}
                        </div>
                        <div className="flex items-center gap-1 text-sky-300">
                          <Droplets className="h-3 w-3" /> {w.rain_prob_pct}% ({w.precip_mm}mm)
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>

        {/* ── Bottom Pincode Input Strip ── */}
        <div className="bg-[#0d0a06] border-t border-amber-500/20 px-6 py-5 space-y-3">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              runCheck({ pin: pin.trim() });
            }}
            className="flex flex-wrap items-center justify-center gap-3"
          >
            <button
              type="button"
              onClick={handleGps}
              className="h-12 w-12 rounded-2xl bg-[#1e150a] hover:bg-amber-500/25 border border-amber-500/40 flex items-center justify-center text-amber-300 transition-colors"
              title="Use My GPS Location"
            >
              <MapPin className="h-5 w-5" />
            </button>

            <div className="flex-1 min-w-[180px] max-w-xs bg-[#1e150a] border border-amber-500/40 rounded-2xl px-4 py-2">
              <div className="text-[10px] font-bold uppercase tracking-wider text-amber-300/75">
                PIN CODE (TN / PY)
              </div>
              <input
                type="text"
                maxLength={6}
                value={pin}
                onChange={(e) => setPin(e.target.value)}
                placeholder="605009"
                className="w-full bg-transparent text-base font-mono font-bold text-white focus:outline-none"
              />
            </div>

            <button
              type="submit"
              disabled={loading}
              className="px-6 py-3.5 rounded-2xl bg-amber-400 hover:bg-amber-300 text-slate-950 font-extrabold text-sm shadow-lg transition-all disabled:opacity-50"
            >
              Check Drying Conditions
            </button>
          </form>

          <p className="text-[11px] text-center text-amber-200/55">
            Powered by 6-channel IMD DWR radar, ECMWF Open Data (IFS &amp; AIFS), Open-Meteo boundary-layer radiation, and India Post PIN data (GeoNames &amp; DataMeet).
          </p>
        </div>
      </div>
    </div>
  );
}
