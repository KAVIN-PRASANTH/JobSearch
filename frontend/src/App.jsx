import React, { useCallback, useEffect, useRef, useState } from "react";

const STATUS_STYLES = {
  new: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  saved: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  drafted: "bg-violet-500/15 text-violet-300 border-violet-500/30",
  applied: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  ignored: "bg-slate-700/40 text-slate-400 border-slate-600/30",
  interview: "bg-fuchsia-500/15 text-fuchsia-300 border-fuchsia-500/30",
  rejected: "bg-rose-500/15 text-rose-300 border-rose-500/30",
};

function ScoreBadge({ score }) {
  if (score === null || score === undefined) {
    return (
      <span className="rounded-full border border-slate-700 bg-slate-800 px-2.5 py-0.5 text-xs text-slate-300">
        Pending AI
      </span>
    );
  }
  const cls =
    score >= 90
      ? "border-emerald-500/40 bg-emerald-500/20 text-emerald-300"
      : score >= 80
      ? "border-cyan-500/40 bg-cyan-500/20 text-cyan-300"
      : score >= 65
      ? "border-amber-500/40 bg-amber-500/20 text-amber-300"
      : "border-slate-600/40 bg-slate-800 text-slate-400";
  return (
    <span className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${cls}`}>
      {score}%
    </span>
  );
}

export default function App() {
  const [activeTab, setActiveTab] = useState("jobs");
  const [discoveryView, setDiscoveryView] = useState("table");
  const [overview, setOverview] = useState(null);
  const [sources, setSources] = useState([]);
  const [jobs, setJobs] = useState([]);
  const [totalJobs, setTotalJobs] = useState(0);
  const [region, setRegion] = useState("india");
  const [regionCounts, setRegionCounts] = useState({ india: 0, abroad: 0 });
  const [search, setSearch] = useState("");
  const [relevantOnly, setRelevantOnly] = useState(true);
  const [includeUndated, setIncludeUndated] = useState(true);
  const [statusFilter, setStatusFilter] = useState("");
  const [dateFilter, setDateFilter] = useState("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [visitedFilter, setVisitedFilter] = useState("");
  const [sortBy, setSortBy] = useState("priority");
  const [availableDates, setAvailableDates] = useState([]);
  const [dateCounts, setDateCounts] = useState({});
  const [serverToday, setServerToday] = useState("");
  const [extraDates, setExtraDates] = useState([]);
  const [loadingPrevDay, setLoadingPrevDay] = useState(false);
  const [sseConnected, setSseConnected] = useState(false);
  const [availableSources, setAvailableSources] = useState([]);
  const [selectedJob, setSelectedJob] = useState(null);
  const [busyAction, setBusyAction] = useState("");
  const [banner, setBanner] = useState(null);
  const [initialLoading, setInitialLoading] = useState(true);
  const [apiError, setApiError] = useState("");
  const [soundEnabled, setSoundEnabled] = useState(
    () => typeof window === "undefined" || window.localStorage.getItem("jh_sound_enabled") !== "false"
  );
  const [soundLevel, setSoundLevel] = useState(() => {
    if (typeof window === "undefined") return 1.0;
    const saved = Number(window.localStorage.getItem("jh_sound_level"));
    return Number.isFinite(saved) && saved > 0 && saved <= 1 ? saved : 1.0;
  });
  const optimisticVisitedRef = useRef({});
  const serverTodayRef = useRef("");
  const audioCtxRef = useRef(null);
  const initializedJobsRef = useRef(false);
  const knownJobIdsRef = useRef(new Set());
  const prevRelevantTotalRef = useRef(null);
  const prevFilterSigRef = useRef("");
  const loadAbortRef = useRef(null);
  const inFlightRef = useRef(false);
  const requestSeqRef = useRef(0);
  const soundEnabledRef = useRef(soundEnabled);
  soundEnabledRef.current = soundEnabled;
  const soundLevelRef = useRef(soundLevel);
  soundLevelRef.current = soundLevel;

  const ensureAudioContext = useCallback(() => {
    if (typeof window === "undefined") return null;
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return null;
    if (!audioCtxRef.current) {
      audioCtxRef.current = new AudioCtx();
    }
    if (audioCtxRef.current.state === "suspended") {
      audioCtxRef.current.resume().catch(() => {});
    }
    return audioCtxRef.current;
  }, []);

  const playNewJobChime = useCallback(async () => {
    try {
      const ctx = ensureAudioContext();
      if (!ctx) return;
      if (ctx.state === "suspended") {
        await ctx.resume();
      }
      const vol = Math.max(0.1, Math.min(1.0, soundLevelRef.current));
      const compressor = ctx.createDynamicsCompressor();
      compressor.threshold.setValueAtTime(-12, ctx.currentTime);
      compressor.ratio.setValueAtTime(6, ctx.currentTime);
      const masterGain = ctx.createGain();
      masterGain.gain.setValueAtTime(vol, ctx.currentTime);
      compressor.connect(masterGain);
      masterGain.connect(ctx.destination);

      const now = ctx.currentTime;
      // Full-strength dual-chime arpeggio scoped only to this browser tab's Web Audio output.
      const pattern = [
        [587.33, 0.0],
        [783.99, 0.09],
        [1046.5, 0.18],
        [783.99, 0.36],
        [1046.5, 0.45],
      ];
      pattern.forEach(([freq, offset]) => {
        const oscMain = ctx.createOscillator();
        const oscHarmonic = ctx.createOscillator();
        const noteGain = ctx.createGain();
        const start = now + offset;
        oscMain.type = "triangle";
        oscMain.frequency.setValueAtTime(freq, start);
        oscHarmonic.type = "sine";
        oscHarmonic.frequency.setValueAtTime(freq * 2, start);

        noteGain.gain.setValueAtTime(0.0001, start);
        noteGain.gain.exponentialRampToValueAtTime(0.85, start + 0.015);
        noteGain.gain.exponentialRampToValueAtTime(0.0001, start + 0.32);

        oscMain.connect(noteGain);
        oscHarmonic.connect(noteGain);
        noteGain.connect(compressor);
        oscMain.start(start);
        oscHarmonic.start(start);
        oscMain.stop(start + 0.34);
        oscHarmonic.stop(start + 0.34);
      });
    } catch {
      // Ignore browser autoplay restrictions if user has not interacted yet.
    }
  }, [ensureAudioContext]);

  useEffect(() => {
    const unlock = () => {
      ensureAudioContext();
    };
    window.addEventListener("pointerdown", unlock, { passive: true });
    window.addEventListener("keydown", unlock, { passive: true });
    return () => {
      window.removeEventListener("pointerdown", unlock);
      window.removeEventListener("keydown", unlock);
    };
  }, [ensureAudioContext]);

  const toggleSound = () => {
    const next = !soundEnabled;
    setSoundEnabled(next);
    if (typeof window !== "undefined") {
      window.localStorage.setItem("jh_sound_enabled", String(next));
    }
    if (next) {
      playNewJobChime();
    }
  };

  const changeSoundLevel = (val) => {
    const num = Number(val);
    setSoundLevel(num);
    soundLevelRef.current = num;
    if (typeof window !== "undefined") {
      window.localStorage.setItem("jh_sound_level", String(num));
    }
    if (soundEnabled) {
      playNewJobChime();
    }
  };

  const extraDatesKey = extraDates.join(",");

  const loadData = useCallback(async ({ skipIfBusy = false } = {}) => {
    if (skipIfBusy && inFlightRef.current) {
      return;
    }
    if (loadAbortRef.current) {
      loadAbortRef.current.abort();
    }
    const controller = new AbortController();
    loadAbortRef.current = controller;
    const reqId = ++requestSeqRef.current;
    inFlightRef.current = true;

    try {
      const filterSig = JSON.stringify([
        region,
        relevantOnly,
        includeUndated,
        search.trim(),
        statusFilter,
        dateFilter,
        extraDatesKey,
        sourceFilter,
        visitedFilter,
        sortBy,
      ]);
      const params = new URLSearchParams({
        region,
        relevant_only: String(relevantOnly),
        include_undated: String(includeUndated),
        sort: sortBy,
        limit: extraDatesKey ? "500" : "200",
      });
      if (search.trim()) params.set("search", search.trim());
      if (statusFilter) params.set("status", statusFilter);
      if (dateFilter) {
        params.set("discovered_date", dateFilter);
      } else if (extraDatesKey) {
        const todayVal = serverTodayRef.current || new Date().toLocaleDateString("en-CA");
        params.set("discovered_dates", `${todayVal},${extraDatesKey}`);
      } else {
        params.set("today_only", "true");
      }
      if (sourceFilter) params.set("source", sourceFilter);
      if (visitedFilter) params.set("visited", visitedFilter);

      const jobsPromise = fetch(`/api/jobs?${params.toString()}`, {
        signal: controller.signal,
      }).then(async (jobsRes) => {
        if (!jobsRes.ok) {
          throw new Error(`Jobs API returned HTTP ${jobsRes.status}`);
        }
        const jData = await jobsRes.json();
        if (reqId !== requestSeqRef.current) return;
        const curTotalRel = jData.region_counts?.[region] ?? null;
        const mergedItems = (jData.items || []).map((item) => {
          const optAt = optimisticVisitedRef.current[item.job_id];
          if (item.visited) {
            delete optimisticVisitedRef.current[item.job_id];
            return item;
          }
          if (optAt) {
            return { ...item, visited: true, visited_at: item.visited_at || optAt, is_recent: false };
          }
          return item;
        });

        if (!initializedJobsRef.current) {
          knownJobIdsRef.current = new Set(mergedItems.map((i) => i.job_id));
          prevRelevantTotalRef.current = curTotalRel;
          prevFilterSigRef.current = filterSig;
          initializedJobsRef.current = true;
        } else if (filterSig !== prevFilterSigRef.current) {
          mergedItems.forEach((i) => knownJobIdsRef.current.add(i.job_id));
          prevFilterSigRef.current = filterSig;
          if (curTotalRel !== null) prevRelevantTotalRef.current = curTotalRel;
        } else {
          const newlyAdded = mergedItems.filter(
            (item) => !knownJobIdsRef.current.has(item.job_id)
          );
          const relIncreased =
            prevRelevantTotalRef.current !== null &&
            curTotalRel !== null &&
            curTotalRel > prevRelevantTotalRef.current;

          mergedItems.forEach((i) => knownJobIdsRef.current.add(i.job_id));
          if (curTotalRel !== null) prevRelevantTotalRef.current = curTotalRel;

          if (newlyAdded.length > 0 || relIncreased) {
            if (soundEnabledRef.current) {
              playNewJobChime();
            }
            if (newlyAdded.length > 0) {
              setBanner({
                type: "success",
                text: `${newlyAdded.length} new matching job${newlyAdded.length === 1 ? "" : "s"} added to dashboard.`,
              });
            }
          }
        }

        setJobs(mergedItems);
        setTotalJobs(jData.total || 0);
        setAvailableDates(jData.available_dates || []);
        if (jData.date_counts) {
          setDateCounts(jData.date_counts);
        }
        if (jData.today_date) {
          serverTodayRef.current = jData.today_date;
          setServerToday(jData.today_date);
        }
        setAvailableSources(jData.available_sources || []);
        if (jData.region_counts) {
          setRegionCounts(jData.region_counts);
        }
      });

      const ovPromise = fetch(`/api/system/overview?region=${encodeURIComponent(region)}`, {
        signal: controller.signal,
      }).then(async (ovRes) => {
        if (!ovRes.ok) {
          throw new Error(`Overview API returned HTTP ${ovRes.status}`);
        }
        const ovData = await ovRes.json();
        if (reqId !== requestSeqRef.current) return;
        setOverview(ovData);
      });

      const srcPromise = fetch("/api/sources", { signal: controller.signal }).then(
        async (srcRes) => {
          if (!srcRes.ok) {
            throw new Error(`Sources API returned HTTP ${srcRes.status}`);
          }
          const sData = await srcRes.json();
          if (reqId !== requestSeqRef.current) return;
          setSources(sData.platforms || []);
        }
      );

      const results = await Promise.allSettled([jobsPromise, ovPromise, srcPromise]);
      if (reqId !== requestSeqRef.current) return;

      const failed = results.find(
        (r) => r.status === "rejected" && r.reason?.name !== "AbortError"
      );
      if (failed) {
        const msg = failed.reason?.message || "Local API request failed";
        setApiError(msg);
        setBanner({ type: "error", text: `Failed to connect to local API: ${msg}` });
      } else {
        setApiError("");
        setBanner((prev) => (prev?.type === "error" ? null : prev));
      }
    } catch (err) {
      if (err?.name !== "AbortError" && reqId === requestSeqRef.current) {
        setApiError(err.message);
        setBanner({ type: "error", text: `Failed to connect to local API: ${err.message}` });
      }
    } finally {
      if (reqId === requestSeqRef.current) {
        inFlightRef.current = false;
        setInitialLoading(false);
        setLoadingPrevDay(false);
      }
    }
  }, [
    region,
    relevantOnly,
    includeUndated,
    search,
    statusFilter,
    dateFilter,
    extraDatesKey,
    sourceFilter,
    visitedFilter,
    sortBy,
    playNewJobChime,
  ]);

  const loadDataRef = useRef(loadData);
  loadDataRef.current = loadData;

  useEffect(() => {
    loadData();
    const timer = setInterval(() => {
      loadData({ skipIfBusy: true });
    }, 30000);
    return () => {
      clearInterval(timer);
      if (loadAbortRef.current) {
        loadAbortRef.current.abort();
      }
    };
  }, [loadData]);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.EventSource === "undefined") {
      return undefined;
    }
    let debounceTimer = null;
    const source = new EventSource("/api/system/events");
    source.onopen = () => setSseConnected(true);
    source.onerror = () => setSseConnected(false);
    source.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg?.type === "connected") {
          setSseConnected(true);
          return;
        }
        if (msg?.type === "new_job") {
          if (debounceTimer) clearTimeout(debounceTimer);
          debounceTimer = setTimeout(() => {
            loadDataRef.current();
          }, 350);
        }
      } catch {
        // ignore keepalive/non-JSON comments
      }
    };
    return () => {
      if (debounceTimer) clearTimeout(debounceTimer);
      source.close();
      setSseConnected(false);
    };
  }, []);

  const openDetail = async (jobId) => {
    const res = await fetch(`/api/jobs/${jobId}`);
    if (res.ok) {
      setSelectedJob(await res.json());
    }
  };

  const runSystemAction = async (endpoint, label) => {
    setBusyAction(label);
    setBanner(null);
    try {
      const res = await fetch(endpoint, { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "Action failed");
      }
      if (data?.status === "running" || data?.status === "paused") {
        setOverview((prev) => (prev ? { ...prev, status: data.status } : prev));
      }
      setBanner({ type: "success", text: `${label} completed.` });
      await loadData();
    } catch (err) {
      setBanner({ type: "error", text: err.message });
    } finally {
      setBusyAction("");
    }
  };

  const markVisited = async (jobId) => {
    const nowIso = new Date().toISOString();
    optimisticVisitedRef.current[jobId] = nowIso;
    setJobs((prev) =>
      prev.map((j) =>
        j.job_id === jobId
          ? { ...j, visited: true, visited_at: j.visited_at || nowIso, is_recent: false }
          : j
      )
    );
    setSelectedJob((prev) =>
      prev?.job?.job_id === jobId
        ? {
            ...prev,
            application: {
              ...(prev.application || {}),
              visited_at: prev.application?.visited_at || nowIso,
            },
          }
        : prev
    );
    try {
      const res = await fetch(`/api/jobs/${jobId}/visit`, {
        method: "POST",
        keepalive: true,
      });
      if (res.ok) {
        await loadData();
      }
    } catch {
      // Optimistic highlight already preserves visited visual state.
    }
  };

  const updateStatus = async (jobId, status) => {
    const res = await fetch(`/api/jobs/${jobId}/status`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status }),
    });
    if (res.ok) {
      await loadData();
      if (selectedJob?.job?.job_id === jobId) {
        await openDetail(jobId);
      }
    }
  };

  const prepareDraft = async (jobId) => {
    setBusyAction("Generating application package...");
    setBanner(null);
    try {
      const res = await fetch(`/api/jobs/${jobId}/prepare`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ questions: [] }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed to generate draft");
      setBanner({ type: "success", text: "Generated cover letter and application answers." });
      await openDetail(jobId);
      await loadData();
    } catch (err) {
      setBanner({ type: "error", text: err.message });
    } finally {
      setBusyAction("");
    }
  };

  const maxWeekly = Math.max(
    1,
    ...(overview?.weekly_counts || []).map((d) => d.count)
  );
  const integrations = overview?.integrations || {};
  const todayKey = serverToday || new Date().toLocaleDateString("en-CA");
  const shownDatesSet = new Set(dateFilter ? [dateFilter] : [todayKey, ...extraDates]);
  const nextPrevDate = dateFilter
    ? null
    : availableDates.find((d) => !shownDatesSet.has(d) && d <= todayKey) || null;
  const remainingOlderCount = dateFilter
    ? 0
    : availableDates.filter((d) => !shownDatesSet.has(d) && d <= todayKey).length;

  const systemStatus = overview?.status;
  const statusBadge =
    systemStatus === "running"
      ? { label: "Running", cls: "bg-emerald-500/15 text-emerald-300" }
      : systemStatus === "paused"
      ? { label: "Paused", cls: "bg-amber-500/15 text-amber-300" }
      : apiError
      ? { label: "Disconnected", cls: "bg-rose-500/15 text-rose-300" }
      : { label: "Connecting...", cls: "bg-slate-700/60 text-slate-300" };

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800/80 bg-slate-900/70 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-cyan-500/20 font-bold text-cyan-300">
              JH
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-lg font-semibold tracking-tight">Job Hunter Dashboard</h1>
                <span
                  className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${statusBadge.cls}`}
                >
                  {statusBadge.label}
                </span>
                {sseConnected && (
                  <span
                    title="Instant Server-Sent Events push active (<1s alerts)"
                    className="rounded-full border border-cyan-500/30 bg-cyan-500/10 px-2 py-0.5 text-[11px] font-medium text-cyan-300"
                  >
                    Live Stream
                  </span>
                )}
              </div>
              <p className="text-xs text-slate-400">
                Local AI Job Discovery · JSON/JSONL Storage · WhatsApp Alerts
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={toggleSound}
              title="Play a full-volume chime inside this tab whenever new jobs arrive"
              className={`rounded-lg border px-3 py-1.5 text-sm font-medium transition ${
                soundEnabled
                  ? "border-cyan-500/40 bg-cyan-500/15 text-cyan-200 hover:bg-cyan-500/25"
                  : "border-slate-700 bg-slate-800 text-slate-400 hover:bg-slate-700"
              }`}
            >
              {soundEnabled ? "Sound: Full" : "Sound: Muted"}
            </button>
            <select
              value={String(soundLevel)}
              onChange={(e) => changeSoundLevel(e.target.value)}
              title="Site-only chime volume (does not change other sites or system volume)"
              className="rounded-lg border border-slate-700 bg-slate-800 px-2 py-1.5 text-xs text-slate-200"
            >
              <option value="1">Site Vol: 100% Max</option>
              <option value="0.5">Site Vol: 50%</option>
              <option value="0.2">Site Vol: 20%</option>
            </select>
            <button
              type="button"
              onClick={playNewJobChime}
              title="Test new-job notification sound and unlock browser audio"
              className="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-700"
            >
              Test Sound
            </button>
            <button
              onClick={() => runSystemAction("/api/system/run-now", "Collection cycle")}
              disabled={Boolean(busyAction)}
              className="rounded-lg bg-cyan-600 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-cyan-500 disabled:opacity-50"
            >
              Run Collection Now
            </button>
            <button
              onClick={() => runSystemAction("/api/system/discover", "Company discovery")}
              disabled={Boolean(busyAction)}
              className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-sm text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              Discover Companies
            </button>
            {overview?.status === "running" ? (
              <button
                onClick={() => runSystemAction("/api/system/pause", "Pause")}
                className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-1.5 text-sm text-amber-300 hover:bg-amber-500/20"
              >
                Pause
              </button>
            ) : overview?.status === "paused" ? (
              <button
                onClick={() => runSystemAction("/api/system/resume", "Resume")}
                className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-1.5 text-sm text-emerald-300 hover:bg-emerald-500/20"
              >
                Resume
              </button>
            ) : null}
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 px-6 py-6">
        {banner && (
          <div
            className={`rounded-lg border px-4 py-2.5 text-sm ${
              banner.type === "error"
                ? "border-rose-500/30 bg-rose-500/10 text-rose-200"
                : "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
            }`}
          >
            {banner.text}
          </div>
        )}

        {busyAction && (
          <div className="rounded-lg border border-cyan-500/30 bg-cyan-500/10 px-4 py-2 text-sm text-cyan-200">
            Running: {busyAction}...
          </div>
        )}

        {/* Primary Top-Level Navigation Tabs */}
        <nav className="flex flex-wrap items-center gap-2 border-b border-slate-800 pb-3">
          {[
            {
              id: "jobs",
              label: "Job Listings",
              count: region === "abroad" ? regionCounts.abroad : regionCounts.india,
            },
            {
              id: "analytics",
              label: "Discovery & Source Health",
              count: (overview?.daily_summary || []).length,
            },
          ].map((tab) => {
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={`flex items-center gap-2 rounded-lg border px-4 py-2 text-sm font-semibold transition ${
                  isActive
                    ? "border-cyan-400/70 bg-cyan-500/20 text-cyan-100 shadow-sm"
                    : "border-slate-700 bg-slate-900/70 text-slate-300 hover:border-slate-600 hover:bg-slate-800"
                }`}
              >
                <span>{tab.label}</span>
                <span
                  className={`rounded-full px-2 py-0.5 text-xs tabular-nums ${
                    isActive ? "bg-cyan-400/25 text-cyan-100" : "bg-slate-800 text-slate-300"
                  }`}
                >
                  {tab.count ?? 0}
                </span>
              </button>
            );
          })}
        </nav>

        {activeTab === "analytics" ? (
          <div className="space-y-6">
            {/* Integration Readiness & Search Engine Telemetry */}
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="text-slate-400">Integrations:</span>
              {[
                ["NVIDIA AI", integrations.nvidia_configured],
                [`WhatsApp (${integrations.whatsapp_provider || "meta"})`, integrations.whatsapp_configured],
                ["Email Alerts (IMAP)", integrations.email_alerts_configured],
                ["Resume PDF", integrations.resume_pdf_present],
                ["Candidate Profile", integrations.candidate_profile_present],
              ].map(([label, ok]) => (
                <span
                  key={label}
                  className={`rounded-md border px-2.5 py-1 ${
                    ok
                      ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                      : "border-slate-700 bg-slate-900 text-slate-400"
                  }`}
                >
                  {label}: {ok ? "Ready" : "Pending Config"}
                </span>
              ))}
              {overview?.search_metrics && (
                <span className="rounded-md border border-cyan-500/30 bg-cyan-500/10 px-2.5 py-1 text-cyan-200">
                  Deep Search: {overview.total_runs || 0} runs · Last cycle{" "}
                  {overview.search_metrics.raw_collected} raw /{" "}
                  {overview.search_metrics.new_unique} unique (
                  {overview.search_metrics.duration_seconds}s)
                </span>
              )}
            </div>

            {/* KPI Grid */}
            <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {[
                ["Companies Monitored", overview?.companies_monitored ?? 0, "Active ATS & custom boards"],
                ["Jobs Discovered Today", overview?.jobs_discovered_today ?? 0, `${overview?.total_jobs ?? 0} total stored`],
                [
                  region === "abroad" ? "Relevant Abroad Jobs" : "Relevant India Jobs",
                  (overview?.relevant_jobs ?? 0) + (overview?.undated_new_jobs ?? 0),
                  `${overview?.evaluated_jobs ?? 0} AI-evaluated${
                    overview?.undated_new_jobs ? ` · ${overview.undated_new_jobs} undated ATS new` : ""
                  }`,
                ],
                ["Applications Submitted", overview?.applications_submitted ?? 0, "Human-approved submissions"],
              ].map(([title, value, subtitle]) => (
                <div
                  key={title}
                  className="rounded-xl border border-slate-800 bg-slate-900/60 p-4"
                >
                  <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
                    {title}
                  </p>
                  <p className="mt-2 text-3xl font-bold text-slate-50">{value}</p>
                  <p className="mt-1 text-xs text-slate-400">{subtitle}</p>
                </div>
              ))}
            </section>

            {/* Weekly Chart + Source Health Table */}
            <section className="grid grid-cols-1 gap-6 lg:grid-cols-3">
              <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5 lg:col-span-2">
                <h2 className="text-sm font-semibold text-slate-200">
                  Jobs Discovered This Week
                </h2>
                <div className="mt-6 flex h-44 items-end gap-4">
                  {(overview?.weekly_counts || []).map((d) => {
                    const heightPct = Math.max(6, Math.round((d.count / maxWeekly) * 100));
                    return (
                      <div key={d.date} className="flex flex-1 flex-col items-center gap-2">
                        <span className="text-xs text-slate-400">{d.count}</span>
                        <div className="flex h-32 w-full items-end rounded bg-slate-800/50 px-2 pb-1">
                          <div
                            style={{ height: `${heightPct}%` }}
                            className="w-full rounded bg-gradient-to-t from-cyan-600 to-sky-400 transition-all"
                          />
                        </div>
                        <span className="text-xs font-medium text-slate-400">{d.day}</span>
                      </div>
                    );
                  })}
                </div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
                <h2 className="text-sm font-semibold text-slate-200">Source Health</h2>
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-slate-800 uppercase text-slate-400">
                      <tr>
                        <th className="py-2 pr-3">Platform</th>
                        <th className="py-2 pr-3 text-right">Fetched</th>
                        <th className="py-2 text-right">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70">
                      {sources.map((src) => (
                        <tr key={src.platform} className="hover:bg-slate-800/30">
                          <td className="py-2 pr-3 font-medium capitalize text-slate-200">
                            {src.platform.replace("_", " ")}
                          </td>
                          <td className="py-2 pr-3 text-right tabular-nums text-slate-400">
                            {src.jobs_fetched}
                          </td>
                          <td className="py-2 text-right">
                            <span
                              className={`inline-block rounded-full px-2 py-0.5 font-medium ${
                                src.status === "Active"
                                  ? "bg-emerald-500/15 text-emerald-300"
                                  : src.status === "Unconfigured"
                                  ? "bg-slate-800 text-slate-400"
                                  : "bg-amber-500/15 text-amber-300"
                              }`}
                            >
                              {src.status}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </section>

            {/* Separate Day-by-Day Discovery Table / Grid */}
            {(overview?.daily_summary || []).length > 0 && (
              <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-sm font-semibold text-slate-200">
                      Day-by-Day Discovery
                    </h2>
                    <p className="text-xs text-slate-400">
                      Click any day to open its matching jobs in the Job Listings tab.
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950/70 p-0.5 text-xs">
                      <button
                        type="button"
                        onClick={() => setDiscoveryView("table")}
                        className={`rounded-md px-2.5 py-1 font-medium transition ${
                          discoveryView === "table"
                            ? "bg-cyan-500/20 text-cyan-200"
                            : "text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        Table
                      </button>
                      <button
                        type="button"
                        onClick={() => setDiscoveryView("grid")}
                        className={`rounded-md px-2.5 py-1 font-medium transition ${
                          discoveryView === "grid"
                            ? "bg-cyan-500/20 text-cyan-200"
                            : "text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        Grid
                      </button>
                    </div>
                  </div>
                </div>

                {discoveryView === "table" ? (
                  <div className="mt-4 overflow-x-auto">
                    <table className="w-full text-left text-sm">
                      <thead className="border-b border-slate-800 text-xs uppercase text-slate-400">
                        <tr>
                          <th className="py-2.5 pl-3 pr-4">Date</th>
                          <th className="py-2.5 pr-4">Day</th>
                          <th className="py-2.5 pr-4 text-right">Eligible</th>
                          <th className="py-2.5 pr-4 text-right">Total Discovered</th>
                          <th className="py-2.5 pr-4">Portal Breakdown</th>
                          <th className="py-2.5 pr-3 text-right">Action</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/70">
                        {(overview?.daily_summary || []).map((dayCard) => {
                          const selected = dateFilter === dayCard.date;
                          return (
                            <tr
                              key={dayCard.date}
                              onClick={() => {
                                setDateFilter(dayCard.date);
                                setExtraDates([]);
                                setActiveTab("jobs");
                              }}
                              className={`cursor-pointer transition ${
                                selected ? "bg-cyan-950/30" : "hover:bg-slate-800/40"
                              }`}
                            >
                              <td className="py-3 pl-3 pr-4 font-semibold tabular-nums text-slate-100">
                                {dayCard.date}
                              </td>
                              <td className="py-3 pr-4">
                                <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
                                  {dayCard.day}
                                </span>
                              </td>
                              <td className="py-3 pr-4 text-right text-base font-bold tabular-nums text-cyan-300">
                                {dayCard.relevant_count}
                              </td>
                              <td className="py-3 pr-4 text-right tabular-nums text-slate-300">
                                {dayCard.total_discovered}
                              </td>
                              <td className="py-3 pr-4">
                                <div className="flex flex-wrap gap-1">
                                  {(dayCard.portals || []).map((p) => (
                                    <span
                                      key={p.portal}
                                      className="rounded border border-slate-800 bg-slate-950/70 px-1.5 py-0.5 text-[11px] text-slate-300"
                                    >
                                      {p.portal}: {p.count}
                                    </span>
                                  ))}
                                  {(dayCard.portals || []).length === 0 && (
                                    <span className="text-[11px] text-slate-500">
                                      No eligible matches
                                    </span>
                                  )}
                                </div>
                              </td>
                              <td className="py-3 pr-3 text-right">
                                <span className="rounded border border-cyan-500/40 bg-cyan-500/10 px-2.5 py-1 text-xs font-medium text-cyan-300">
                                  View Jobs →
                                </span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                    {(overview?.daily_summary || []).map((dayCard) => {
                      const selected = dateFilter === dayCard.date;
                      return (
                        <button
                          key={dayCard.date}
                          type="button"
                          onClick={() => {
                            setDateFilter(dayCard.date);
                            setExtraDates([]);
                            setActiveTab("jobs");
                          }}
                          className={`rounded-xl border p-4 text-left transition ${
                            selected
                              ? "border-cyan-500 bg-cyan-950/30 ring-1 ring-cyan-500/40"
                              : "border-slate-800 bg-slate-950/60 hover:border-slate-700 hover:bg-slate-900"
                          }`}
                        >
                          <div className="flex items-center justify-between">
                            <span className="text-sm font-semibold tabular-nums text-slate-100">
                              {dayCard.date}
                            </span>
                            <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-400">
                              {dayCard.day}
                            </span>
                          </div>
                          <div className="mt-2 flex items-baseline gap-2">
                            <span className="text-2xl font-bold text-cyan-300">
                              {dayCard.relevant_count}
                            </span>
                            <span className="text-xs text-slate-400">
                              eligible / {dayCard.total_discovered} total
                            </span>
                          </div>
                          <div className="mt-3 flex flex-wrap gap-1">
                            {(dayCard.portals || []).map((p) => (
                              <span
                                key={p.portal}
                                className="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 text-[11px] text-slate-300"
                              >
                                {p.portal}: {p.count}
                              </span>
                            ))}
                            {(dayCard.portals || []).length === 0 && (
                              <span className="text-[11px] text-slate-500">
                                No eligible matches
                              </span>
                            )}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}
              </section>
            )}
          </div>
        ) : (
          <div className="space-y-6">
            {/* Region Switcher (India vs Abroad & Global Remote) */}
            <section className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-3">
              <div className="flex flex-wrap items-center gap-2">
                {[
                  {
                    id: "india",
                    label: "India Jobs",
                    count: regionCounts.india,
                    hint: "Bengaluru, Chennai, Coimbatore, Tamil Nadu & India Remote (0–2.5 yrs)",
                  },
                  {
                    id: "abroad",
                    label: "Abroad & Global Remote",
                    count: regionCounts.abroad,
                    hint: "Remote roles only (non-India): Global Remote listed first, then country-restricted remote 0–2.5 yrs roles",
                  },
                ].map((tab) => {
                  const active = region === tab.id;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => {
                        if (region !== tab.id) {
                          setRegion(tab.id);
                          setDateFilter("");
                          setExtraDates([]);
                          setSourceFilter("");
                        }
                      }}
                      title={tab.hint}
                      className={`flex items-center gap-2 rounded-lg border px-4 py-2 text-sm font-semibold transition ${
                        active
                          ? "border-cyan-400/70 bg-cyan-500/20 text-cyan-100 shadow-sm"
                          : "border-slate-700 bg-slate-950/70 text-slate-300 hover:border-slate-600 hover:bg-slate-800"
                      }`}
                    >
                      <span>{tab.label}</span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-xs tabular-nums ${
                          active
                            ? "bg-cyan-400/25 text-cyan-100"
                            : "bg-slate-800 text-slate-300"
                        }`}
                      >
                        {tab.count ?? 0}
                      </span>
                    </button>
                  );
                })}
                {dateFilter && (
                  <button
                    type="button"
                    onClick={() => {
                      setDateFilter("");
                      setExtraDates([]);
                    }}
                    className="rounded-lg border border-cyan-500/40 bg-cyan-500/10 px-3 py-2 text-xs font-medium text-cyan-200 hover:bg-cyan-500/20"
                  >
                    Day: {dateFilter} · Back to Today
                  </button>
                )}
              </div>
              <p className="text-xs text-slate-400">
                {region === "abroad"
                  ? "Abroad shows Remote-only roles (<= 2.5 yrs) aligned with your resume: Global Remote first, then Country Remote."
                  : "Showing India locations (Onsite, Hybrid & Remote India); strict <= 2.5 yrs mandatory experience enforced."}
              </p>
            </section>

            {/* Jobs Filter Header & Separate Day-by-Day Job Grids */}
            <section className="space-y-4">
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-sm font-semibold text-slate-200">
                  {region === "abroad"
                    ? "Abroad Remote Jobs"
                    : "India Matching & Discovered Jobs"}{" "}
                  ({totalJobs}
                  {!dateFilter &&
                  (region === "abroad" ? regionCounts.abroad : regionCounts.india) > totalJobs
                    ? ` today · ${region === "abroad" ? regionCounts.abroad : regionCounts.india} total`
                    : ""}
                  )
                </h2>
                <p className="text-xs text-slate-400">
                  Shows Today first for fast loading — use Load Day Before at the bottom to inspect older days.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="text"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search title, company, city, site..."
                  className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
                />
                <select
                  value={sortBy}
                  onChange={(e) => setSortBy(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-slate-200"
                >
                  <option value="priority">Order: Priority</option>
                  <option value="newest">Order: Newest Added</option>
                </select>
                <select
                  value={visitedFilter}
                  onChange={(e) => setVisitedFilter(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-slate-200"
                >
                  <option value="">All (Visited & New)</option>
                  <option value="unvisited">Unvisited Only</option>
                  <option value="visited">Visited Only</option>
                </select>
                <select
                  value={sourceFilter}
                  onChange={(e) => setSourceFilter(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-slate-200"
                >
                  <option value="">All Portals</option>
                  {availableSources.map((src) => (
                    <option key={src.value} value={src.value}>
                      {src.label}
                    </option>
                  ))}
                </select>
                <select
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-slate-200"
                >
                  <option value="">All Statuses</option>
                  <option value="new">New</option>
                  <option value="saved">Saved</option>
                  <option value="drafted">Drafted</option>
                  <option value="applied">Applied</option>
                  <option value="ignored">Ignored</option>
                </select>
                <select
                  value={dateFilter}
                  onChange={(e) => {
                    setDateFilter(e.target.value);
                    setExtraDates([]);
                  }}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-slate-200"
                >
                  <option value="">Today (Default)</option>
                  {availableDates.map((d) => (
                    <option key={d} value={d}>
                      {d} ({dateCounts[d] ?? 0})
                    </option>
                  ))}
                </select>
                <label className="flex items-center gap-1.5 text-xs text-slate-300">
                  <input
                    type="checkbox"
                    checked={relevantOnly}
                    onChange={(e) => setRelevantOnly(e.target.checked)}
                    className="rounded border-slate-700 bg-slate-900"
                  />
                  Relevant only
                </label>
                <label className="flex items-center gap-1.5 text-xs text-slate-300" title="Show newly posted roles on ATS boards without post dates (e.g. Darwinbox, Rippling)">
                  <input
                    type="checkbox"
                    checked={includeUndated}
                    onChange={(e) => setIncludeUndated(e.target.checked)}
                    className="rounded border-slate-700 bg-slate-900"
                  />
                  Undated ATS new
                </label>
              </div>
            </div>
          </div>

          {jobs.length === 0 ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-8 text-center text-sm text-slate-400">
              {initialLoading
                ? "Loading matching jobs..."
                : !dateFilter && extraDates.length === 0
                ? `No matching jobs discovered today (${todayKey}) for the active filters.${
                    nextPrevDate ? " Click Load Day Before below to inspect previous days." : ""
                  }`
                : "No matching jobs found for the selected filter."}
            </div>
          ) : (
            Object.entries(
              jobs.reduce((acc, job) => {
                const key = job.discovered_date || "Unknown Date";
                if (!acc[key]) acc[key] = [];
                acc[key].push(job);
                return acc;
              }, {})
            ).map(([dayDate, dayJobs]) => {
              const visitedCount = dayJobs.filter(
                (j) => j.visited || optimisticVisitedRef.current[j.job_id]
              ).length;
              const unvisitedCount = dayJobs.length - visitedCount;
              return (
              <div
                key={dayDate}
                className="rounded-xl border border-slate-800 bg-slate-900/60 p-5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                  <div className="flex flex-wrap items-center gap-2.5">
                    <span className="rounded-lg border border-cyan-500/30 bg-cyan-500/10 px-2.5 py-1 text-xs font-semibold tabular-nums text-cyan-300">
                      {dayDate}
                    </span>
                    <span className="text-sm font-semibold text-slate-200">
                      {dayJobs.length} job{dayJobs.length === 1 ? "" : "s"} ·{" "}
                      {sortBy === "newest" ? "Newest Added First" : "Ordered by Priority"}
                    </span>
                    <span className="rounded border border-slate-700 bg-slate-950/70 px-2 py-0.5 text-[11px] text-slate-300">
                      {unvisitedCount} unvisited · {visitedCount} visited
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {Object.entries(
                      dayJobs.reduce((pAcc, j) => {
                        const label = j.portal_name || j.source;
                        pAcc[label] = (pAcc[label] || 0) + 1;
                        return pAcc;
                      }, {})
                    ).map(([pLabel, pCount]) => (
                      <span
                        key={pLabel}
                        className="rounded border border-slate-800 bg-slate-950/70 px-2 py-0.5 text-[11px] text-slate-300"
                      >
                        {pLabel}: {pCount}
                      </span>
                    ))}
                  </div>
                </div>

                <div className="mt-3 overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="border-b border-slate-800 text-xs uppercase text-slate-400">
                      <tr>
                        <th className="py-2.5 pl-3 pr-4">Role</th>
                        <th className="py-2.5 pr-4">Company</th>
                        <th className="py-2.5 pr-4">Location</th>
                        <th className="py-2.5 pr-4">Date</th>
                        <th className="py-2.5 pr-4">Portal & Site</th>
                        <th className="py-2.5 pr-4">Match / Priority</th>
                        <th className="py-2.5 pr-4">Status</th>
                        <th className="py-2.5 text-right">Actions</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70">
                      {dayJobs.map((job) => {
                        const isVisited = Boolean(
                          job.visited || optimisticVisitedRef.current[job.job_id]
                        );
                        const isRecentNew = Boolean(job.is_recent && !isVisited);
                        return (
                        <tr
                          key={job.job_id}
                          onClick={() => openDetail(job.job_id)}
                          className={
                            isVisited
                              ? "cursor-pointer bg-violet-500/15 transition hover:bg-violet-500/20"
                              : isRecentNew
                              ? "cursor-pointer bg-cyan-500/10 transition hover:bg-cyan-500/15"
                              : "cursor-pointer transition hover:bg-slate-800/40"
                          }
                        >
                          <td
                            className={`border-l-4 py-3 pl-3 pr-4 font-medium ${
                              isVisited
                                ? "border-l-violet-400 text-violet-200"
                                : isRecentNew
                                ? "border-l-cyan-400 text-slate-100"
                                : "border-l-transparent text-slate-100"
                            }`}
                          >
                            <div className="flex flex-wrap items-center gap-2">
                              <span>{job.title}</span>
                              {isVisited && (
                                <span className="rounded border border-violet-400/50 bg-violet-500/20 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-violet-200">
                                  ✓ Visited
                                </span>
                              )}
                              {isRecentNew && (
                                <span className="rounded border border-cyan-400/50 bg-cyan-500/20 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-cyan-200">
                                  New
                                </span>
                              )}
                              {job.abroad_scope && (
                                <span
                                  title={
                                    job.abroad_scope === "Global Remote"
                                      ? "Work-from-anywhere Global Remote role"
                                      : "Country-restricted Remote role (check location/work authorization)"
                                  }
                                  className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
                                    job.abroad_scope === "Global Remote"
                                      ? "border-emerald-400/50 bg-emerald-500/15 text-emerald-200"
                                      : "border-sky-400/40 bg-sky-500/15 text-sky-200"
                                  }`}
                                >
                                  {job.abroad_scope}
                                </span>
                              )}
                              {job.is_undated_new && (
                                <span
                                  title="Official ATS career page with no post date — newly detected ID after baseline"
                                  className="rounded border border-amber-400/50 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-200"
                                >
                                  ATS New ID
                                </span>
                              )}
                            </div>
                          </td>
                          <td className="py-3 pr-4 text-slate-300">{job.company}</td>
                          <td className="py-3 pr-4 text-slate-400">
                            {job.location || "-"}
                          </td>
                          <td className="py-3 pr-4 text-xs tabular-nums text-slate-300">
                            <div>{job.discovered_date || "-"}</div>
                            {job.discovered_time && (
                              <div className="text-[11px] text-slate-400">
                                {job.discovered_time}
                              </div>
                            )}
                          </td>
                          <td
                            className="py-3 pr-4"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <div className="flex flex-col gap-0.5">
                              <span className="text-xs font-medium text-slate-200">
                                {job.portal_name || job.source}
                              </span>
                              <a
                                href={job.job_url}
                                target="_blank"
                                rel="noreferrer"
                                className="text-[11px] text-cyan-300 hover:underline"
                              >
                                {job.discovered_site || job.source}
                              </a>
                            </div>
                          </td>
                          <td className="py-3 pr-4">
                            <div className="flex items-center gap-1.5">
                              <ScoreBadge score={job.match_score} />
                              {job.priority && (
                                <span className="text-[11px] uppercase tracking-wide text-slate-400">
                                  {job.priority}
                                </span>
                              )}
                            </div>
                          </td>
                          <td className="py-3 pr-4">
                            <div className="flex flex-col items-start gap-1">
                              <span
                                className={`rounded-full border px-2 py-0.5 text-xs capitalize ${
                                  STATUS_STYLES[job.application_status] ||
                                  STATUS_STYLES.new
                                }`}
                              >
                                {job.application_status}
                              </span>
                              {isVisited && job.application_status !== "applied" && (
                                <span className="text-[10px] text-violet-300">
                                  Already visited
                                </span>
                              )}
                            </div>
                          </td>
                          <td
                            className="py-3 text-right"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <div className="inline-flex gap-1.5">
                              <a
                                href={job.apply_url || job.job_url}
                                target="_blank"
                                rel="noreferrer"
                                onClick={() => markVisited(job.job_id)}
                                onAuxClick={(e) => {
                                  if (e.button === 1) markVisited(job.job_id);
                                }}
                                title={
                                  isVisited
                                    ? "Already visited — click to reopen"
                                    : "Open application link & mark row visited"
                                }
                                className={
                                  isVisited
                                    ? "rounded border border-violet-400/50 bg-violet-500/20 px-2 py-1 text-xs font-medium text-violet-200 hover:bg-violet-500/30"
                                    : "rounded border border-cyan-500/40 bg-cyan-500/10 px-2 py-1 text-xs text-cyan-300 hover:bg-cyan-500/20"
                                }
                              >
                                {isVisited ? "Visited ↗" : "Apply"}
                              </a>
                              <button
                                onClick={() => updateStatus(job.job_id, "saved")}
                                className="rounded border border-slate-700 px-2 py-1 text-xs text-slate-300 hover:bg-slate-800"
                              >
                                Save
                              </button>
                              <button
                                onClick={() => updateStatus(job.job_id, "applied")}
                                className="rounded border border-emerald-500/30 px-2 py-1 text-xs text-emerald-300 hover:bg-emerald-500/10"
                              >
                                Applied
                              </button>
                            </div>
                          </td>
                        </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
              );
            })
          )}

          {!dateFilter && (nextPrevDate || extraDates.length > 0) && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/60 px-5 py-4">
              <div className="text-xs text-slate-400">
                Loaded:{" "}
                <span className="font-medium text-slate-200">
                  {[todayKey, ...extraDates].join(", ")}
                </span>
                {remainingOlderCount > 0 && (
                  <span>
                    {" "}
                    · {remainingOlderCount} earlier day{remainingOlderCount === 1 ? "" : "s"} available
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {extraDates.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setExtraDates([])}
                    className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
                  >
                    Back to Today Only
                  </button>
                )}
                {nextPrevDate && (
                  <button
                    type="button"
                    disabled={loadingPrevDay}
                    onClick={() => {
                      setLoadingPrevDay(true);
                      setExtraDates((prev) =>
                        prev.includes(nextPrevDate) ? prev : [...prev, nextPrevDate]
                      );
                    }}
                    className="rounded-lg border border-cyan-500/40 bg-cyan-500/15 px-4 py-2 text-xs font-semibold text-cyan-200 transition hover:bg-cyan-500/25 disabled:opacity-60"
                  >
                    {loadingPrevDay
                      ? `Loading ${nextPrevDate}...`
                      : `Load Day Before (${nextPrevDate} · ${dateCounts[nextPrevDate] ?? 0} job${
                          (dateCounts[nextPrevDate] ?? 0) === 1 ? "" : "s"
                        })`}
                  </button>
                )}
              </div>
            </div>
          )}
        </section>
        </div>
        )}
      </main>

      {/* Job Detail Drawer */}
      {selectedJob && (
        <div className="fixed inset-0 z-50 flex justify-end bg-black/60 backdrop-blur-sm">
          <div className="h-full w-full max-w-2xl overflow-y-auto border-l border-slate-800 bg-slate-900 p-6">
            <div className="flex items-start justify-between gap-4">
              <div>
                <h2 className="text-xl font-bold text-white">
                  {selectedJob.job.title}
                </h2>
                <p className="text-sm text-slate-300">
                  {selectedJob.job.company} · {selectedJob.job.location || "Unspecified"}
                </p>
                <p className="mt-1 text-xs text-slate-400">
                  Discovered: {String(selectedJob.job.first_seen_at || "").slice(0, 10) || "-"} · Portal: {selectedJob.job.source}
                  {(selectedJob.application?.visited_at || selectedJob.application?.status === "applied") && " · ✓ Visited"}
                </p>
              </div>
              <button
                onClick={() => setSelectedJob(null)}
                className="rounded-lg border border-slate-700 px-3 py-1 text-sm text-slate-300 hover:bg-slate-800"
              >
                Close
              </button>
            </div>

            <div className="mt-4 flex flex-wrap gap-2">
              <a
                href={selectedJob.job.apply_url || selectedJob.job.job_url}
                target="_blank"
                rel="noreferrer"
                onClick={() => markVisited(selectedJob.job.job_id)}
                onAuxClick={(e) => {
                  if (e.button === 1) markVisited(selectedJob.job.job_id);
                }}
                className={
                  selectedJob.application?.visited_at || selectedJob.application?.status === "applied"
                    ? "rounded-lg border border-violet-400/50 bg-violet-600/30 px-4 py-2 text-sm font-medium text-violet-100 hover:bg-violet-600/40"
                    : "rounded-lg bg-cyan-600 px-4 py-2 text-sm font-medium text-white hover:bg-cyan-500"
                }
              >
                {selectedJob.application?.visited_at || selectedJob.application?.status === "applied"
                  ? "Reopen Apply Link (Visited ✓)"
                  : "Open Official Apply Link"}
              </a>
              <button
                onClick={() => prepareDraft(selectedJob.job.job_id)}
                className="rounded-lg border border-violet-500/40 bg-violet-500/15 px-3.5 py-2 text-sm text-violet-200 hover:bg-violet-500/25"
              >
                Generate Cover Letter & Answers
              </button>
              <button
                onClick={() => updateStatus(selectedJob.job.job_id, "applied")}
                className="rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3.5 py-2 text-sm text-emerald-200"
              >
                Mark Applied
              </button>
            </div>

            {selectedJob.evaluation && (
              <div className="mt-5 rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase text-slate-400">
                    NVIDIA AI Evaluation
                  </span>
                  <ScoreBadge score={selectedJob.evaluation.match_score} />
                </div>
                <p className="text-sm text-slate-200">{selectedJob.evaluation.reason}</p>
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {selectedJob.evaluation.matched_skills.map((s) => (
                    <span
                      key={s}
                      className="rounded bg-emerald-500/15 px-2 py-0.5 text-xs text-emerald-300"
                    >
                      + {s}
                    </span>
                  ))}
                  {selectedJob.evaluation.missing_skills.map((s) => (
                    <span
                      key={s}
                      className="rounded bg-amber-500/15 px-2 py-0.5 text-xs text-amber-300"
                    >
                      - {s}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {selectedJob.application?.cover_letter && (
              <div className="mt-5 rounded-xl border border-violet-500/30 bg-violet-950/20 p-4 space-y-3">
                <h3 className="text-xs font-semibold uppercase text-violet-300">
                  Generated Cover Letter & Answers (Human Review Required)
                </h3>
                <p className="whitespace-pre-wrap text-sm text-slate-200">
                  {selectedJob.application.cover_letter}
                </p>
                {(selectedJob.application.answers || []).map((qa, idx) => (
                  <div key={idx} className="border-t border-slate-800 pt-2">
                    <p className="text-xs font-medium text-slate-400">{qa.question}</p>
                    <p className="mt-1 text-sm text-slate-200">{qa.answer}</p>
                  </div>
                ))}
              </div>
            )}

            <div className="mt-5">
              <h3 className="text-xs font-semibold uppercase text-slate-400">
                Job Description
              </h3>
              <pre className="mt-2 whitespace-pre-wrap font-sans text-sm leading-relaxed text-slate-300">
                {selectedJob.job.description || "No full description stored for this source."}
              </pre>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

