"use client";

import { useEffect, useRef, useState } from "react";
import { fetchBlogFeed, publishBlogPost, syncBlogFeed } from "@/lib/api";
import type { BlogFeedResponse, BlogPostItem } from "@/lib/types";
import { formatDateTime, timeAgo } from "@/lib/types";
import {
  Calendar,
  User,
  Sparkles,
  CloudRain,
  TrendingUp,
  AlertCircle,
  RefreshCw,
  Send,
  ExternalLink,
  Plus,
  X,
  Radio,
  Rss,
} from "lucide-react";

declare global {
  interface Window {
    twttr?: { widgets?: { load: (el?: HTMLElement | null) => void } };
  }
}

export default function BlogPage() {
  const [feed, setFeed] = useState<BlogFeedResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [syncing, setSyncing] = useState<boolean>(false);
  const [syncMsg, setSyncMsg] = useState<string | null>(null);
  const [sourceFilter, setSourceFilter] = useState<string>("all");

  const [showComposer, setShowComposer] = useState<boolean>(false);
  const [newTitle, setNewTitle] = useState<string>("");
  const [newContent, setNewContent] = useState<string>("");
  const [publishing, setPublishing] = useState<boolean>(false);

  const xWidgetRef = useRef<HTMLDivElement | null>(null);

  async function loadFeed() {
    setLoading(true);
    try {
      const res = await fetchBlogFeed();
      setFeed(res);
    } catch (err) {
      console.error("Failed to fetch blog feed:", err);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadFeed();
  }, []);

  // Load official X (Twitter) embed script gracefully for logged-in browsers
  useEffect(() => {
    if (typeof window === "undefined") return;
    if (window.twttr?.widgets) {
      window.twttr.widgets.load(xWidgetRef.current);
      return;
    }
    const existing = document.getElementById("x-widgets-js");
    if (!existing) {
      const script = document.createElement("script");
      script.id = "x-widgets-js";
      script.src = "https://platform.twitter.com/widgets.js";
      script.async = true;
      script.onload = () => window.twttr?.widgets?.load(xWidgetRef.current);
      document.body.appendChild(script);
    }
  }, [feed?.feed_status.x_username]);

  async function handleSyncNow() {
    setSyncing(true);
    setSyncMsg(null);
    try {
      const res = await syncBlogFeed();
      await loadFeed();
      setSyncMsg(
        res.errors.length
          ? `Synced with note: ${res.errors[0]}`
          : `Synced live feeds (${res.inserted} new post${res.inserted === 1 ? "" : "s"} added).`
      );
    } catch (err) {
      setSyncMsg(err instanceof Error ? err.message : "Sync failed");
    } finally {
      setSyncing(false);
    }
  }

  async function handlePublish(e: React.FormEvent) {
    e.preventDefault();
    if (!newTitle.trim() || !newContent.trim()) return;
    setPublishing(true);
    try {
      await publishBlogPost({ title: newTitle.trim(), content: newContent.trim(), source: "manual" });
      setNewTitle("");
      setNewContent("");
      setShowComposer(false);
      await loadFeed();
    } catch (err) {
      setSyncMsg(err instanceof Error ? err.message : "Publish failed");
    } finally {
      setPublishing(false);
    }
  }

  const synopsis = feed?.live_synopsis;
  const status = feed?.feed_status;
  const posts = (feed?.posts ?? []).filter((p) => (sourceFilter === "all" ? true : p.source === sourceFilter));

  const sourceBadge = (src: BlogPostItem["source"]) => {
    if (src === "x") return { label: "X · @BharathB2006", cls: "bg-sky-500/15 text-sky-300 border-sky-400/40" };
    if (src === "facebook") return { label: "Pondicherry Weatherman · FB", cls: "bg-blue-500/15 text-blue-300 border-blue-400/40" };
    if (src === "rss") return { label: "Social RSS", cls: "bg-emerald-500/15 text-emerald-300 border-emerald-400/40" };
    if (src === "ecmwf_auto") return { label: "ECMWF Auto-Dispatch", cls: "bg-teal/15 text-teal border-teal/40" };
    return { label: "Author Post", cls: "bg-purple-500/15 text-purple-300 border-purple-400/40" };
  };

  function parsePostBody(raw: string): { text: string; imageUrl?: string; sourceUrl?: string } {
    let imageUrl: string | undefined;
    let sourceUrl: string | undefined;
    const kept: string[] = [];
    for (const line of raw.split("\n")) {
      const t = line.trim();
      if (t.startsWith("Image: ")) {
        imageUrl = t.slice(7).trim();
      } else if (t.startsWith("Source: ")) {
        sourceUrl = t.slice(8).trim();
      } else {
        kept.push(line);
      }
    }
    return { text: kept.join("\n").trim(), imageUrl, sourceUrl };
  }

  return (
    <div className="min-h-screen py-10 px-4 sm:px-6 lg:px-8 max-w-6xl mx-auto space-y-12">
      {/* ── Live Synoptic Blog Header ── */}
      <div className="space-y-4 border-b border-border-subtle pb-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-teal/15 border border-teal/30 text-teal text-xs font-bold uppercase tracking-wider">
            <Sparkles className="h-3.5 w-3.5" />
            Live Weather Bulletins &amp; Author Feed
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handleSyncNow}
              disabled={syncing}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white/5 hover:bg-teal/20 border border-border-subtle text-xs font-semibold text-teal transition-colors disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${syncing ? "animate-spin" : ""}`} />
              {syncing ? "Syncing..." : "Sync Feeds Now"}
            </button>
            <button
              type="button"
              onClick={() => setShowComposer((v) => !v)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-teal text-white hover:bg-teal/90 text-xs font-bold transition-colors"
            >
              {showComposer ? <X className="h-3.5 w-3.5" /> : <Plus className="h-3.5 w-3.5" />}
              Post Update
            </button>
          </div>
        </div>

        <h1 className="text-3xl sm:text-5xl font-black text-text-primary tracking-tight leading-tight">
          {synopsis?.headline ?? "Tamil Nadu & Puducherry Live Monsoon Bulletin"}
        </h1>

        <div className="flex flex-wrap items-center gap-4 text-xs text-text-secondary pt-1">
          <div className="flex items-center gap-1.5 font-medium text-text-primary">
            <User className="h-4 w-4 text-teal" />
            <span>Bharath B (@BharathB2006)</span>
          </div>
          <span>•</span>
          <div className="flex items-center gap-1.5">
            <Calendar className="h-4 w-4 text-text-secondary" />
            <span>{synopsis?.date_label ?? "Today"}</span>
          </div>
          <span>•</span>
          <div className="flex items-center gap-1.5 text-accent-rain font-semibold">
            <CloudRain className="h-4 w-4" />
            <span>{synopsis?.run_label ?? "ECMWF IFS + AIFS-Single"}</span>
          </div>
        </div>

        {syncMsg && (
          <div className="p-3 rounded-xl bg-teal/10 border border-teal/30 text-xs text-teal">
            {syncMsg}
          </div>
        )}

        {showComposer && (
          <form onSubmit={handlePublish} className="glass-card border border-teal/40 p-5 space-y-3">
            <div className="text-xs font-bold uppercase tracking-wider text-teal">
              Publish Direct Bulletin to Blog
            </div>
            <input
              type="text"
              required
              value={newTitle}
              onChange={(e) => setNewTitle(e.target.value)}
              placeholder="Headline (e.g. Evening Coastal Convergence Watch for Puducherry & Chennai)"
              className="w-full px-3.5 py-2 rounded-xl bg-surface border border-border-subtle text-sm text-text-primary focus:outline-none focus:border-teal"
            />
            <textarea
              required
              rows={3}
              value={newContent}
              onChange={(e) => setNewContent(e.target.value)}
              placeholder="Write your field observation, X/Facebook update, or regional rain alert..."
              className="w-full px-3.5 py-2 rounded-xl bg-surface border border-border-subtle text-sm text-text-primary focus:outline-none focus:border-teal"
            />
            <div className="flex justify-end">
              <button
                type="submit"
                disabled={publishing}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-teal text-white text-xs font-bold hover:bg-teal/90 disabled:opacity-50"
              >
                <Send className="h-3.5 w-3.5" />
                {publishing ? "Publishing..." : "Publish to Blog"}
              </button>
            </div>
          </form>
        )}
      </div>

      {/* ── Live Auto-Generated ECMWF Synopsis + 4-Zone Breakdown ── */}
      <article className="space-y-8 text-text-secondary leading-relaxed">
        <div className="p-6 rounded-2xl bg-surface-card border border-teal/30 space-y-3">
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <h2 className="text-lg font-bold text-text-primary flex items-center gap-2">
              <TrendingUp className="h-5 w-5 text-teal" />
              Automated Synoptic Setup (Live ECMWF IFS &amp; AIFS GRIB2)
            </h2>
            <span className="text-[11px] font-mono text-teal bg-teal/10 px-2.5 py-0.5 rounded-full border border-teal/30">
              Auto-refreshes every 00Z / 06Z / 12Z / 18Z cycle
            </span>
          </div>
          <p className="text-sm text-text-primary/90">
            {synopsis?.synopsis ?? "Fetching latest ECMWF IFS & AIFS regional summary..."}
          </p>
        </div>

        <div className="p-5 rounded-2xl bg-white/[0.02] border border-border-subtle space-y-3">
          <h3 className="text-sm font-bold text-text-primary flex items-center gap-2">
            <AlertCircle className="h-4 w-4 text-accent-rain" />
            Live 24-Hour Regional Rainfall Consensus Across TN &amp; Puducherry
          </h3>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {(synopsis?.regions ?? []).map((reg) => (
              <div key={reg.zone} className="p-3.5 rounded-xl bg-surface/70 border border-border-subtle space-y-1">
                <div className="flex items-center justify-between gap-2 text-xs">
                  <strong className="text-text-primary">{reg.zone}</strong>
                  <span className="font-mono font-bold text-teal">{reg.range_mm}</span>
                </div>
                <p className="text-xs text-text-secondary">{reg.summary}</p>
              </div>
            ))}
          </div>
        </div>
      </article>

      {/* ── Automated Social Feed & Dispatches (X @BharathB2006 / FB / ECMWF) ── */}
      <div className="pt-8 border-t border-border-subtle grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Left: Persisted Automated Feed Timeline (Col 1-8) */}
        <div className="lg:col-span-8 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h3 className="text-xl font-bold text-text-primary flex items-center gap-2">
              <Rss className="h-5 w-5 text-teal" />
              Automated Bulletins &amp; Social Posts ({posts.length})
            </h3>
            <div className="flex flex-wrap gap-1.5">
              {[
                { k: "all", l: "All" },
                { k: "x", l: "X" },
                { k: "facebook", l: "Facebook" },
                { k: "ecmwf_auto", l: "ECMWF Auto" },
                { k: "manual", l: "Author" },
              ].map((tab) => (
                <button
                  key={tab.k}
                  type="button"
                  onClick={() => setSourceFilter(tab.k)}
                  className={`px-2.5 py-1 rounded-lg text-[11px] font-semibold border transition-colors ${
                    sourceFilter === tab.k
                      ? "bg-teal/20 border-teal text-teal"
                      : "bg-white/5 border-border-subtle text-text-secondary hover:text-text-primary"
                  }`}
                >
                  {tab.l}
                </button>
              ))}
            </div>
          </div>

          {loading ? (
            <div className="glass-card p-6 text-xs text-text-secondary flex items-center gap-2">
              <RefreshCw className="h-4 w-4 animate-spin text-teal" />
              Loading automated bulletins &amp; social feed...
            </div>
          ) : posts.length > 0 ? (
            <div className="space-y-3">
              {posts.map((post) => {
                const badge = sourceBadge(post.source);
                const parsed = parsePostBody(post.content);
                return (
                  <div key={post.id} className="glass-card p-5 border border-border-subtle space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className={`text-[10px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full border ${badge.cls}`}>
                        {badge.label}
                      </span>
                      <span className="text-[11px] text-text-secondary font-mono">
                        {formatDateTime(post.published_at)} ({timeAgo(post.published_at)})
                      </span>
                    </div>
                    <h4 className="text-base font-bold text-text-primary">{post.title}</h4>
                    <p className="text-xs sm:text-sm text-text-secondary whitespace-pre-line leading-relaxed">
                      {parsed.text}
                    </p>
                    {parsed.imageUrl && (
                      <div className="overflow-hidden rounded-xl border border-border-subtle bg-surface/60">
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img
                          src={parsed.imageUrl}
                          alt={post.title}
                          className="max-h-80 w-full object-cover"
                          onError={(e) => {
                            e.currentTarget.style.display = "none";
                          }}
                        />
                      </div>
                    )}
                    {parsed.sourceUrl && (
                      <a
                        href={parsed.sourceUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1.5 text-xs font-semibold text-teal hover:underline"
                      >
                        View Original Post <ExternalLink className="h-3.5 w-3.5" />
                      </a>
                    )}
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="glass-card p-6 text-xs text-text-secondary">
              No posts matching this filter yet.
            </div>
          )}
        </div>

        {/* Right: Official X Embed Widget + Social Bridge Setup Status (Col 9-12) */}
        <div className="lg:col-span-4 space-y-4">
          <div className="glass-card border border-sky-400/30 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold uppercase tracking-wider text-sky-300 flex items-center gap-1.5">
                <Radio className="h-3.5 w-3.5" />
                Live X Feed · @BharathB2006
              </span>
              <a
                href={status?.x_profile_url ?? "https://x.com/BharathB2006"}
                target="_blank"
                rel="noopener noreferrer"
                className="text-[11px] text-sky-300 hover:underline flex items-center gap-1"
              >
                Open X <ExternalLink className="h-3 w-3" />
              </a>
            </div>

            <div ref={xWidgetRef} className="rounded-xl overflow-hidden bg-surface/60 min-h-[260px] p-2">
              <a
                className="twitter-timeline"
                data-theme="dark"
                data-height="360"
                data-chrome="noheader nofooter noborders transparent"
                href={status?.x_profile_url ?? "https://x.com/BharathB2006"}
              >
                Loading X timeline for @BharathB2006...
              </a>
            </div>

            <div className="p-3 rounded-xl bg-surface/80 border border-border-subtle space-y-2 text-[11px] text-text-secondary leading-relaxed">
              <div className="font-bold text-text-primary">10-Min Auto-Sync Status</div>
              <div className="space-y-1 font-mono text-[10px]">
                <div>ECMWF GRIB2 Auto-Bulletin: <span className="text-accent-green">ACTIVE</span></div>
                <div>
                  RSS Bridge (<code>SOCIAL_RSS_URL</code>):{" "}
                  <span className={status?.rss_configured ? "text-accent-green" : "text-amber-300"}>
                    {status?.rss_configured ? "CONNECTED" : "NOT SET"}
                  </span>
                </div>
                <div>
                  X API v2 (<code>X_BEARER_TOKEN</code>):{" "}
                  <span className={status?.x_api_configured ? "text-accent-green" : "text-amber-300"}>
                    {status?.x_api_configured ? "CONNECTED" : "NOT SET"}
                  </span>
                </div>
                <div>
                  FB Graph (<code>FB_PAGE_ACCESS_TOKEN</code>):{" "}
                  <span className={status?.fb_api_configured ? "text-accent-green" : "text-amber-300"}>
                    {status?.fb_api_configured ? "CONNECTED" : "NOT SET"}
                  </span>
                </div>
              </div>
              {!status?.rss_configured && !status?.x_api_configured && !status?.fb_api_configured && (
                <p>
                  Note: X and Facebook block unauthenticated server scraping (HTTP 429/400). To sync every new post into the database automatically, connect a free RSS bridge (RSS.app / Zapier) to <code>@BharathB2006</code> and add <code>SOCIAL_RSS_URL=...</code> (or an X/FB token) to <code>backend/.env</code>.
                </p>
              )}
              <div className="pt-1 flex gap-2">
                <a
                  href={status?.fb_profile_url ?? "https://www.facebook.com/balabharath2006"}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 text-blue-300 hover:underline"
                >
                  Facebook Page <ExternalLink className="h-3 w-3" />
                </a>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
