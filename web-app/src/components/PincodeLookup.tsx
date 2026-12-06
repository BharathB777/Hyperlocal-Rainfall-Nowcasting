"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { MapPin, Search, CloudRain, Thermometer, Droplets, Clock, Loader2, AlertCircle, ArrowRight, MessageSquare, Sun } from "lucide-react";
import { fetchPincodeNowcast } from "@/lib/api";
import type { PincodeNowcastResponse } from "@/lib/types";

const STORAGE_KEY_PIN = "nowcast_tn_saved_pin";

const QUICK_PINS = [
  { pin: "605001", label: "Puducherry" },
  { pin: "600001", label: "Chennai" },
  { pin: "641001", label: "Coimbatore" },
  { pin: "625001", label: "Madurai" },
  { pin: "609602", label: "Karaikal" },
];

interface PincodeLookupProps {
  onLocate?: (loc: { lat: number; lon: number; label: string }) => void;
}

export default function PincodeLookup({ onLocate }: PincodeLookupProps = {}) {
  const [pin, setPin] = useState("605009");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<PincodeNowcastResponse | null>(null);

  useEffect(() => {
    const saved = typeof window !== "undefined" ? localStorage.getItem(STORAGE_KEY_PIN) : null;
    if (saved && /^6[0-4]\d{4}$/.test(saved)) {
      setPin(saved);
    }
  }, []);

  async function handleLookup(targetPin?: string) {
    const query = (targetPin ?? pin).trim();
    if (!/^6[0-4]\d{4}$/.test(query)) {
      setError("Enter a valid Tamil Nadu / Puducherry pincode (600001–643999).");
      return;
    }
    setPin(query);
    if (typeof window !== "undefined") {
      localStorage.setItem(STORAGE_KEY_PIN, query);
    }
    setLoading(true);
    setError(null);
    try {
      const data = await fetchPincodeNowcast(query);
      setResult(data);
      onLocate?.({
        lat: data.lat,
        lon: data.lon,
        label: `${data.pincode} — ${data.place} (${data.district || "TN/PY"})`,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to fetch pincode radar check");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="glass-card p-6 mb-8 border border-teal/30">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 mb-4">
        <div>
          <div className="flex items-center gap-2">
            <MapPin className="h-5 w-5 text-accent-rain" />
            <h2 className="text-lg font-bold text-text-primary">
              Pin Location on Radar &amp; 0–90m Echo Check (2,054 TN &amp; PY Pincodes)
            </h2>
          </div>
          <p className="text-xs text-text-secondary mt-0.5">
            Drop a PIN marker onto the live 6-channel IMD DWR mosaic to inspect approaching storm echoes &amp; surface weather
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {QUICK_PINS.map((q) => (
            <button
              key={q.pin}
              type="button"
              onClick={() => handleLookup(q.pin)}
              className="px-2.5 py-1 rounded-lg text-[11px] font-semibold bg-white/5 hover:bg-teal/20 text-text-secondary hover:text-teal border border-border-subtle transition-colors"
            >
              {q.pin} ({q.label})
            </button>
          ))}
        </div>
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          handleLookup();
        }}
        className="flex gap-2"
      >
        <div className="relative flex-1 max-w-xs">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-text-secondary" />
          <input
            type="text"
            maxLength={6}
            value={pin}
            onChange={(e) => setPin(e.target.value)}
            placeholder="Enter 6-digit pincode (e.g. 605001)"
            className="w-full pl-9 pr-3 py-2 rounded-xl bg-surface/80 border border-border-subtle text-sm text-text-primary focus:outline-none focus:border-teal"
          />
        </div>
          <button
            type="submit"
            disabled={loading}
            className="px-4 py-2 rounded-xl bg-teal hover:bg-teal/90 text-white text-sm font-semibold flex items-center gap-2 transition-all disabled:opacity-50"
          >
            {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <MapPin className="h-4 w-4" />}
            Pin on Radar
          </button>
      </form>

      {error && (
        <div className="mt-4 p-3 rounded-xl bg-red-500/10 border border-red-500/30 text-xs text-red-300 flex items-center gap-2">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {result && (
        <div className="mt-5 grid grid-cols-1 lg:grid-cols-3 gap-4">
          <div className="p-4 rounded-xl bg-surface/70 border border-border-subtle space-y-1.5">
            <div className="text-[11px] font-bold uppercase tracking-wider text-teal">
              Location &amp; 0–3h Radar Nowcast
            </div>
            <div className="text-base font-bold text-text-primary">
              {result.pincode} — {result.place}
            </div>
            <div className="text-xs text-text-secondary">
              District: {result.district || "Tamil Nadu / PY"} ({result.lat.toFixed(3)}°N, {result.lon.toFixed(3)}°E)
            </div>
            <p className="text-xs text-accent-rain pt-1 font-medium leading-relaxed">
              {result.nowcast_0_3h.summary}
            </p>
          </div>

          <div className="p-4 rounded-xl bg-surface/70 border border-border-subtle space-y-2">
            <div className="text-[11px] font-bold uppercase tracking-wider text-accent-green">
              Current Observation &amp; Next 3h
            </div>
            {result.observation ? (
              <div className="grid grid-cols-2 gap-2 text-xs">
                <div className="flex items-center gap-1.5 text-text-primary">
                  <Thermometer className="h-3.5 w-3.5 text-accent-temp" />
                  <span>Temp: <strong>{result.observation.temp_c}°C</strong></span>
                </div>
                <div className="flex items-center gap-1.5 text-text-primary">
                  <Droplets className="h-3.5 w-3.5 text-teal" />
                  <span>RH: <strong>{result.observation.rh}%</strong></span>
                </div>
                <div className="flex items-center gap-1.5 text-text-primary">
                  <CloudRain className="h-3.5 w-3.5 text-accent-rain" />
                  <span>Now: <strong>{result.observation.precip_now_mm} mm</strong></span>
                </div>
                <div className="flex items-center gap-1.5 text-text-primary">
                  <Clock className="h-3.5 w-3.5 text-accent-warn" />
                  <span>Next 3h: <strong>{result.observation.next3h_mm} mm</strong> ({result.observation.next3h_prob}%)</span>
                </div>
              </div>
            ) : (
              <p className="text-xs text-text-secondary">Live observation unavailable.</p>
            )}
          </div>

          <div className="p-4 rounded-xl bg-surface/70 border border-teal/30 flex flex-col justify-between gap-3">
            <div>
              <div className="text-[11px] font-bold uppercase tracking-wider text-teal mb-1">
                Need 7-Day Models or Drying Index?
              </div>
              <p className="text-xs text-text-secondary leading-relaxed">
                PIN <strong className="font-mono text-text-primary">{result.pincode}</strong> is saved—jump directly into multi-model ECMWF consensus or VPD drying hours.
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Link
                href="/mazhai-kelvi"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-teal/20 hover:bg-teal/30 border border-teal/40 text-xs font-semibold text-teal transition-colors"
              >
                <MessageSquare className="h-3.5 w-3.5" />
                Mazhai Kelvi
                <ArrowRight className="h-3.5 w-3.5" />
              </Link>
              <Link
                href="/veyil-guide"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amber-500/15 hover:bg-amber-500/25 border border-amber-400/40 text-xs font-semibold text-amber-300 transition-colors"
              >
                <Sun className="h-3.5 w-3.5" />
                Veyil Guide
              </Link>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
