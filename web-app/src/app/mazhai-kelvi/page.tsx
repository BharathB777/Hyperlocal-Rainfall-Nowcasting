"use client";

import { useEffect, useState } from "react";
import {
  HelpCircle,
  MapPin,
  Droplets,
  Thermometer,
  Send,
  Compass,
  Clock,
  RefreshCw,
  AlertCircle,
  Sparkles,
  X,
} from "lucide-react";
import { askNowcastQuestion } from "@/lib/api";
import type { AskNowcastResponse } from "@/lib/types";

const STORAGE_KEY_PIN = "nowcast_tn_saved_pin";

export default function MazhaiKelviPage() {
  const [pin, setPin] = useState<string>("605009");
  const [gpsCoords, setGpsCoords] = useState<{ lat: number; lon: number } | null>(null);
  const [useGps, setUseGps] = useState<boolean>(false);
  const [questionText, setQuestionText] = useState<string>("");
  const [showMethod, setShowMethod] = useState<boolean>(false);

  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<AskNowcastResponse | null>(null);

  useEffect(() => {
    const saved = typeof window !== "undefined" ? localStorage.getItem(STORAGE_KEY_PIN) : null;
    const initPin = saved && /^6[0-4]\d{4}$/.test(saved) ? saved : "605009";
    setPin(initPin);
    runQuery({ pin: initPin, intent: "rain", window: "next3h", q: `Rain next 3 hours for ${initPin}` });
  }, []);

  async function runQuery(opts: {
    q?: string;
    pin?: string;
    lat?: number;
    lon?: number;
    intent?: string;
    window?: string;
  }) {
    setLoading(true);
    setError(null);
    const activePin = opts.pin ?? pin;
    if (activePin && /^6[0-4]\d{4}$/.test(activePin) && typeof window !== "undefined") {
      localStorage.setItem(STORAGE_KEY_PIN, activePin);
    }
    try {
      const res = await askNowcastQuestion({
        q: opts.q,
        pin: useGps && gpsCoords && !opts.pin ? undefined : activePin,
        lat: useGps && gpsCoords ? gpsCoords.lat : opts.lat,
        lon: useGps && gpsCoords ? gpsCoords.lon : opts.lon,
        intent: opts.intent,
        window: opts.window,
      });
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load weather brief");
    } finally {
      setLoading(false);
    }
  }

  function handleUseMyLocation() {
    if (!navigator.geolocation) {
      setError("Geolocation is not supported by this browser.");
      return;
    }
    setLoading(true);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const coords = { lat: pos.coords.latitude, lon: pos.coords.longitude };
        setGpsCoords(coords);
        setUseGps(true);
        runQuery({
          q: "Rain next 3 hours at my location",
          lat: coords.lat,
          lon: coords.lon,
          intent: "rain",
          window: "next3h",
        });
      },
      () => {
        setLoading(false);
        setError("GPS access declined — enter any 6-digit TN/Puducherry PIN code.");
      },
      { timeout: 10000 }
    );
  }

  return (
    <div className="min-h-screen py-8 px-4 sm:px-6 lg:px-8 max-w-6xl mx-auto space-y-6">
      {/* ── Top Banner ── */}
      <div className="glass-card border border-teal/35 p-5 sm:p-6 flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold uppercase tracking-wider bg-teal/20 text-teal border border-teal/40">
              மழை கேள்வி · TN &amp; PY
            </span>
            <h1 className="text-2xl sm:text-3xl font-extrabold text-text-primary tracking-tight">
              Mazhai Kelvi — Hyperlocal Rain &amp; Consensus Desk
            </h1>
          </div>
          <p className="text-xs sm:text-sm text-text-secondary mt-1">
            Deterministic weather lookup across 2,054 India Post PIN codes fusing 6-channel IMD radar (0–90m), ECMWF IFS+AIFS GRIB2 &amp; 51-member coastal ensembles.
          </p>
        </div>

        <button
          type="button"
          onClick={() => setShowMethod((v) => !v)}
          className="self-start md:self-center flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white/5 hover:bg-teal/20 border border-border-subtle text-xs font-semibold text-teal transition-colors"
        >
          {showMethod ? <X className="h-4 w-4" /> : <HelpCircle className="h-4 w-4" />}
          Methodology
        </button>
      </div>

      {showMethod && (
        <div className="glass-card border border-teal/40 p-5 text-xs text-text-secondary space-y-2.5 leading-relaxed">
          <div className="text-sm font-bold text-text-primary">How Mazhai Kelvi Computes Verified Answers</div>
          <p>
            Unlike generic conversational chatbots, Mazhai Kelvi runs strict rules directly over our operational meteorological datasets—never inventing forecasts:
          </p>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-1">
            <div className="p-3 rounded-xl bg-surface/70 border border-border-subtle">
              <strong className="text-teal block mb-1">1. Immediate Radar Window (0–90 min)</strong>
              Uses our 6-channel IMD DWR composite (Chennai Pallikaranai, Sriharikota, Karaikal 0–500 km, Kochi, Thiruvananthapuram) advected via optical flow, then blends ECMWF GRIB2 up to 180 min.
            </div>
            <div className="p-3 rounded-xl bg-surface/70 border border-border-subtle">
              <strong className="text-teal block mb-1">2. Multi-Model Voting (1–7 Days)</strong>
              Checks 7 streams (ECMWF IFS/AIFS GRIB2, GFS, ICON, GEM, ECMWF ENS Mean) at both the PIN center and 25 km radius. Majority &ge;15 mm = Rain likely; &ge;5 mm = Showers likely.
            </div>
            <div className="p-3 rounded-xl bg-surface/70 border border-border-subtle">
              <strong className="text-accent-purple block mb-1">3. Bay Low-Pressure Ensemble Count</strong>
              Inspects 51 ECMWF ENS runs for sea-level pressure &le;1005 hPa within 300 km of the coast across the next 7 days (Not expected &rarr; Very likely).
            </div>
            <div className="p-3 rounded-xl bg-surface/70 border border-border-subtle">
              <strong className="text-accent-rain block mb-1">4. Local PIN Storage &amp; Privacy</strong>
              Your preferred PIN code stays in your browser&apos;s localStorage. Live GPS queries use coordinates transiently without database tracking.
            </div>
          </div>
        </div>
      )}

      {/* ── Two-Column Command Desk Layout ── */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* LEFT PANE: Prompt Studio + Quick Presets (Col 1-5) */}
        <div className="lg:col-span-5 glass-card border border-border-subtle p-5 space-y-5 h-fit">
          <div>
            <span className="text-[11px] font-bold uppercase tracking-wider text-teal block mb-2">
              1. Choose Location (PIN or GPS)
            </span>
            <div className="flex gap-2">
              <input
                type="text"
                maxLength={6}
                value={pin}
                onChange={(e) => {
                  setUseGps(false);
                  setPin(e.target.value);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && /^6[0-4]\d{4}$/.test(pin.trim())) {
                    runQuery({ pin: pin.trim(), intent: "rain", window: "today" });
                  }
                }}
                placeholder="PIN (e.g. 605009)"
                className="flex-1 px-3.5 py-2 rounded-xl bg-surface border border-teal/40 text-sm font-mono font-bold text-text-primary focus:outline-none focus:border-teal"
              />
              <button
                type="button"
                onClick={handleUseMyLocation}
                className={`px-3.5 py-2 rounded-xl border text-xs font-semibold flex items-center gap-1.5 transition-colors ${
                  useGps
                    ? "bg-teal text-white border-teal"
                    : "bg-surface border-border-subtle text-text-secondary hover:text-teal hover:border-teal/40"
                }`}
              >
                <MapPin className="h-4 w-4" />
                My GPS
              </button>
            </div>
          </div>

          <div>
            <span className="text-[11px] font-bold uppercase tracking-wider text-teal block mb-2">
              2. Quick Query Shortcuts
            </span>
            <div className="space-y-2.5">
              <div className="grid grid-cols-3 gap-2">
                <button
                  type="button"
                  onClick={() => runQuery({ intent: "rain", window: "next3h", q: "Rain next 3 hours" })}
                  className="py-2 px-2 rounded-xl bg-accent-rain/15 hover:bg-accent-rain/25 border border-accent-rain/30 text-accent-rain font-bold text-xs transition-colors"
                >
                  Next 3h Rain
                </button>
                <button
                  type="button"
                  onClick={() => runQuery({ intent: "rain", window: "today", q: "Rain today" })}
                  className="py-2 px-2 rounded-xl bg-teal/15 hover:bg-teal/25 border border-teal/30 text-teal font-bold text-xs transition-colors"
                >
                  Today Rain
                </button>
                <button
                  type="button"
                  onClick={() => runQuery({ intent: "rain", window: "next7d", q: "Rain next 7 days" })}
                  className="py-2 px-2 rounded-xl bg-teal/15 hover:bg-teal/25 border border-teal/30 text-teal font-bold text-xs transition-colors"
                >
                  7-Day Rain
                </button>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => runQuery({ intent: "temperature", window: "today", q: "Temperature today" })}
                  className="py-2 px-3 rounded-xl bg-accent-temp/15 hover:bg-accent-temp/25 border border-accent-temp/30 text-accent-temp font-bold text-xs flex items-center justify-center gap-1.5"
                >
                  <Thermometer className="h-3.5 w-3.5" /> Today Temp
                </button>
                <button
                  type="button"
                  onClick={() => runQuery({ intent: "temperature", window: "next7d", q: "Temperature next 7 days" })}
                  className="py-2 px-3 rounded-xl bg-accent-temp/15 hover:bg-accent-temp/25 border border-accent-temp/30 text-accent-temp font-bold text-xs flex items-center justify-center gap-1.5"
                >
                  <Thermometer className="h-3.5 w-3.5" /> 7-Day Temp
                </button>
              </div>

              <button
                type="button"
                onClick={() => runQuery({ intent: "coastal_low", q: "Any low pressure near coast?" })}
                className="w-full py-2.5 px-3 rounded-xl bg-accent-purple/15 hover:bg-accent-purple/25 border border-accent-purple/35 text-accent-purple font-bold text-xs flex items-center justify-center gap-1.5"
              >
                <Compass className="h-4 w-4" /> Bay of Bengal Coastal Low Watch (51 ENS Runs)
              </button>
            </div>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (questionText.trim()) runQuery({ q: questionText.trim() });
            }}
            className="space-y-2 pt-2 border-t border-border-subtle"
          >
            <span className="text-[11px] font-bold uppercase tracking-wider text-text-secondary block">
              3. Or Ask Any Custom Question
            </span>
            <div className="flex gap-2">
              <input
                type="text"
                value={questionText}
                onChange={(e) => setQuestionText(e.target.value)}
                placeholder='e.g. "600042 tomorrow", "Madurai Sunday"'
                className="flex-1 px-3 py-2 rounded-xl bg-surface border border-border-subtle text-xs text-text-primary placeholder:text-text-secondary focus:outline-none focus:border-teal"
              />
              <button
                type="submit"
                disabled={loading}
                className="px-4 py-2 rounded-xl bg-teal hover:bg-teal/90 text-white text-xs font-bold flex items-center gap-1.5"
              >
                <Send className="h-3.5 w-3.5" /> Ask
              </button>
            </div>
          </form>
        </div>

        {/* RIGHT PANE: Consensus Report Card (Col 6-12) */}
        <div className="lg:col-span-7 space-y-4">
          {loading && (
            <div className="glass-card p-8 border border-border-subtle flex items-center justify-center gap-3 text-sm text-teal">
              <RefreshCw className="h-5 w-5 animate-spin" />
              Evaluating 6-radar mosaic, ECMWF GRIB2 &amp; multi-model agreement...
            </div>
          )}

          {error && (
            <div className="p-4 rounded-xl bg-red-500/10 border border-red-500/30 text-xs text-red-300 flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {result && !loading && (
            <>
              <div className="glass-card p-6 border border-teal/40 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-[11px] font-bold uppercase tracking-wider px-3 py-1 rounded-full bg-teal/20 text-teal border border-teal/35 flex items-center gap-1.5">
                    <Sparkles className="h-3 w-3" /> {result.verdict_badge}
                  </span>
                  <span className="text-xs text-text-secondary font-mono">
                    {result.location.pincode ? `${result.location.pincode} · ` : ""}
                    {result.location.name} ({result.location.lat}°N, {result.location.lon}°E)
                  </span>
                </div>

                <h2 className="text-xl font-bold text-text-primary">{result.headline}</h2>
                <p className="text-sm text-text-secondary leading-relaxed">{result.answer}</p>
                <div className="text-[11px] text-text-secondary/75 font-mono pt-1">
                  Updated: {result.prepared_at_ist}
                </div>
              </div>

              {result.models_breakdown && result.models_breakdown.length > 0 && (
                <div className="glass-card p-5 border border-border-subtle space-y-3">
                  <div className="text-xs font-bold uppercase tracking-wider text-text-primary flex items-center gap-1.5">
                    <Droplets className="h-3.5 w-3.5 text-accent-rain" /> NWP Model Agreement Breakdown
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 text-xs">
                    {result.models_breakdown.map((m) => (
                      <div
                        key={m.model}
                        className={`p-2.5 rounded-xl border ${
                          m.mm >= 5 ? "bg-teal/15 border-teal/40" : "bg-surface/70 border-border-subtle"
                        }`}
                      >
                        <div className="text-[10px] text-text-secondary truncate">{m.model}</div>
                        <div className="text-sm font-bold text-text-primary font-mono mt-0.5">{m.mm.toFixed(1)} mm</div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {result.daily_breakdown && result.daily_breakdown.length > 1 && (
                <div className="glass-card p-5 border border-border-subtle space-y-2.5">
                  <div className="text-xs font-bold uppercase tracking-wider text-text-primary">7-Day Daily Matrix</div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                    {result.daily_breakdown.map((d, i) => (
                      <div key={i} className="flex items-center justify-between px-3 py-2 rounded-xl bg-surface/70 border border-border-subtle font-mono">
                        <span className="text-text-secondary">{d.date}</span>
                        {"tmax_avg" in d ? (
                          <span className="text-text-primary">
                            <span className="text-amber-400">{d.tmax_avg}°</span> / <span className="text-sky-400">{d.tmin_avg}°C</span>
                          </span>
                        ) : (
                          <span className="text-text-primary">{d.min_mm}–{d.max_mm} mm ({d.wet_models}/{d.total_models} &ge;5mm)</span>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {result.timeline && result.timeline.length > 0 && (
                <div className="glass-card p-5 border border-border-subtle space-y-2.5">
                  <div className="text-xs font-bold uppercase tracking-wider text-teal flex items-center gap-1.5">
                    <Clock className="h-3.5 w-3.5" /> 90-Minute Radar Extrapolation Timeline
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {result.timeline.map((t) => (
                      <div key={t.minutes} className="px-3 py-1.5 rounded-xl bg-surface/80 border border-border-subtle text-xs font-mono">
                        <span className="text-text-secondary">{t.clock_IST} IST: </span>
                        <strong className="text-text-primary">{t.rate_mmph} mm/h</strong>{" "}
                        <span className="text-teal">({Math.round(t.prob * 100)}%)</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {result.checkpoints && result.checkpoints.length > 0 && (
                <div className="glass-card p-5 border border-border-subtle space-y-2.5">
                  <div className="text-xs font-bold uppercase tracking-wider text-accent-purple flex items-center gap-1.5">
                    <Compass className="h-3.5 w-3.5" /> 51-Member ECMWF ENS Coastal Zones (&le;300 km)
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                    {result.checkpoints.map((cp) => (
                      <div key={cp.zone} className="p-2.5 rounded-xl bg-surface/70 border border-border-subtle flex items-center justify-between">
                        <div>
                          <div className="font-semibold text-text-primary">{cp.zone}</div>
                          <div className="text-[10px] text-text-secondary font-mono">Min MSLP: {cp.lowest_mslp_hpa} hPa</div>
                        </div>
                        <span className="font-mono font-bold text-accent-purple">{cp.members_with_low} runs</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
