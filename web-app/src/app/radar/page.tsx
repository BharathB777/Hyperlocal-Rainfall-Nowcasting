"use client";

import { useEffect, useState } from "react";
import LiveRadarMap from "@/components/LiveRadarMap";
import PincodeLookup from "@/components/PincodeLookup";
import { fetchStationsClient } from "@/lib/api";
import type { Station } from "@/lib/types";
import { Radio, Compass, ShieldAlert } from "lucide-react";

export default function RadarPage() {
  const [stations, setStations] = useState<Station[]>([]);
  const [pinnedLocation, setPinnedLocation] = useState<{ lat: number; lon: number; label: string } | null>(null);

  useEffect(() => {
    fetchStationsClient()
      .then(setStations)
      .catch((err) => console.error("Failed to fetch stations for radar map:", err));
  }, []);

  return (
    <div className="min-h-screen py-8 px-4 sm:px-6 lg:px-8 max-w-7xl mx-auto">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 mb-6">
        <div>
          <div className="flex items-center gap-2 mb-1">
            <Radio className="h-5 w-5 text-accent-rain pulse-live" />
            <h1 className="text-2xl font-bold text-text-primary tracking-tight">
              Live Multi-Radar &amp; Storm Track Nowcast
            </h1>
          </div>
          <p className="text-sm text-text-secondary">
            Real-time 6-channel IMD DWR mosaic covering Tamil Nadu &amp; Puducherry with optical-flow &amp; TransAtU-Net motion tracks
          </p>
        </div>

        <div className="flex items-center gap-3 text-xs text-text-secondary bg-white/[0.04] border border-border-subtle px-3.5 py-2 rounded-xl">
          <Compass className="h-4 w-4 text-teal" />
          <span>Domain: 7.8°N–13.8°N, 76.0°E–80.5°E (TN, PY &amp; Bordering DWRs)</span>
        </div>
      </div>

      <LiveRadarMap stations={stations} pinnedLocation={pinnedLocation} />
      <PincodeLookup onLocate={setPinnedLocation} />

      <div className="glass-card p-4 border border-border-subtle flex items-start gap-3 text-xs text-text-secondary">
        <ShieldAlert className="h-4 w-4 text-accent-warn shrink-0 mt-0.5" />
        <p className="leading-relaxed">
          <strong className="text-text-primary">Technical Note:</strong> This interactive view fuses 6 IMD DWR channels: Chennai Pallikaranai X-DWR (85 km), Sriharikota (240 km), Karaikal Short-Range (250 km), Karaikal Extended 500 km Offshore Bay of Bengal (250–500 km outer ring), Kochi (250 km, covering Coimbatore &amp; Western TN), and Thiruvananthapuram (240 km, covering Southern TN). Cell speed and heading vectors require at least two consecutive 10-minute radar composites; operational official warnings are issued by IMD.
        </p>
      </div>
    </div>
  );
}
