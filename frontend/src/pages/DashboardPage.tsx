import React, { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { CandleRsiChartPanel } from "../components/CandleRsiChartPanel";
import { ChartSyncHub } from "../components/ChartSyncContext";
import { PositionsPanel } from "../components/PositionsPanel";
import type { IndicatorTogglesMap, ThemeMode } from "../types";

interface Props {
  theme: ThemeMode;
}

const DEFAULT_TOGGLES: IndicatorTogglesMap["live"] = {
  nifty: { chartprime: true, luxalgo: true },
  ce: { chartprime: true, luxalgo: true },
  pe: { chartprime: true, luxalgo: true },
};

export const DashboardPage: React.FC<Props> = ({ theme }) => {
  const [timeframe, setTimeframe] = useState<"1m" | "5m">("1m");
  const [syncCharts, setSyncCharts] = useState(true);
  const [snapshot, setSnapshot] = useState<any>(null);
  const [dates, setDates] = useState<string[]>([]);
  const [replayDate, setReplayDate] = useState<string>("");
  const [toggles, setToggles] = useState<IndicatorTogglesMap["live"]>(DEFAULT_TOGGLES);
  const [fullToggles, setFullToggles] = useState<IndicatorTogglesMap | null>(null);
  const [error, setError] = useState<string | null>(null);

  const syncHub = useMemo(() => new ChartSyncHub(), []);
  useEffect(() => {
    syncHub.syncEnabled = syncCharts;
  }, [syncCharts, syncHub]);

  const loadSnapshot = async (tf: "1m" | "5m") => {
    try {
      const data = await api.getDashboard(tf);
      setSnapshot(data);
    } catch (e: any) {
      setError(e.message);
    }
  };

  useEffect(() => {
    loadSnapshot(timeframe);
    api
      .getHistoricalDates()
      .then((d) => {
        setDates(d);
        if (d.length > 0 && !replayDate) setReplayDate(d[0]);
      })
      .catch(() => {});
    api
      .getIndicatorSettings()
      .then((s) => {
        if (s?.toggles_json?.live) {
          setFullToggles(s.toggles_json);
          setToggles(s.toggles_json.live);
        }
      })
      .catch(() => {});
  }, []);

  const persistToggles = async (nextLive: IndicatorTogglesMap["live"]) => {
    setToggles(nextLive);
    const updated: IndicatorTogglesMap = {
      live: nextLive,
      backtest: fullToggles?.backtest || DEFAULT_TOGGLES,
    };
    setFullToggles(updated);
    try {
      await api.updateIndicatorSettings({ toggles_json: updated });
    } catch {
      // Non-fatal
    }
  };

  const applyToAll = (indicator: "chartprime" | "luxalgo", val: boolean) => {
    persistToggles({
      nifty: { ...toggles.nifty, [indicator]: val },
      ce: { ...toggles.ce, [indicator]: val },
      pe: { ...toggles.pe, [indicator]: val },
    });
  };

  useEffect(() => {
    loadSnapshot(timeframe);
    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${window.location.host}/ws/live`);
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "live_update" && msg.data) {
          setSnapshot(msg.data);
        }
      } catch {
        // Ignore malformed WS frame
      }
    };
    const poll = setInterval(() => loadSnapshot(timeframe), 3000);
    return () => {
      clearInterval(poll);
      ws.close();
    };
  }, [timeframe]);

  const handleTimeframeChange = async (tf: "1m" | "5m") => {
    setTimeframe(tf);
    try {
      await api.updateSettings({ timeframe: tf });
      await loadSnapshot(tf);
    } catch (e: any) {
      setError(e.message);
    }
  };

  const handleStartReplay = async () => {
    if (!replayDate) return;
    setError(null);
    try {
      await api.startReplay(replayDate, 100);
      await loadSnapshot(timeframe);
    } catch (e: any) {
      setError(e.message);
    }
  };

  const handleStopStream = async () => {
    try {
      await api.stopStream();
      await loadSnapshot(timeframe);
    } catch (e: any) {
      setError(e.message);
    }
  };

  const nifty = snapshot?.nifty;
  const ce = snapshot?.selected_ce;
  const pe = snapshot?.selected_pe;
  const niftyLast = nifty?.candles?.[nifty.candles.length - 1];
  const ceLast = ce?.candles?.[ce.candles.length - 1];
  const peLast = pe?.candles?.[pe.candles.length - 1];

  return (
    <div className="space-y-4">
      {/* Control Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white px-4 py-2.5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1 rounded-md bg-slate-100 p-1 dark:bg-slate-800">
            <button
              onClick={() => handleTimeframeChange("1m")}
              className={`rounded px-3 py-1 text-xs font-semibold ${
                timeframe === "1m"
                  ? "bg-sky-600 text-white"
                  : "text-slate-600 dark:text-slate-300"
              }`}
            >
              1 Minute
            </button>
            <button
              onClick={() => handleTimeframeChange("5m")}
              className={`rounded px-3 py-1 text-xs font-semibold ${
                timeframe === "5m"
                  ? "bg-sky-600 text-white"
                  : "text-slate-600 dark:text-slate-300"
              }`}
            >
              5 Minutes
            </button>
          </div>

          <button
            onClick={() => setSyncCharts((v) => !v)}
            className={`rounded-md border px-3 py-1.5 text-xs font-semibold ${
              syncCharts
                ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                : "border-slate-300 bg-slate-100 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
            }`}
          >
            Sync Charts: {syncCharts ? "ON" : "OFF"}
          </button>

          <button
            onClick={() => applyToAll("chartprime", !(toggles.nifty.chartprime && toggles.ce.chartprime && toggles.pe.chartprime))}
            className="rounded border border-emerald-500/40 px-2.5 py-1 text-[11px] font-semibold text-emerald-500 hover:bg-emerald-500/10"
          >
            All ChartPrime: {toggles.nifty.chartprime && toggles.ce.chartprime && toggles.pe.chartprime ? "ON" : "MIX/OFF"}
          </button>
          <button
            onClick={() => applyToAll("luxalgo", !(toggles.nifty.luxalgo && toggles.ce.luxalgo && toggles.pe.luxalgo))}
            className="rounded border border-blue-500/40 px-2.5 py-1 text-[11px] font-semibold text-blue-400 hover:bg-blue-500/10"
          >
            All LuxAlgo: {toggles.nifty.luxalgo && toggles.ce.luxalgo && toggles.pe.luxalgo ? "ON" : "MIX/OFF"}
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={replayDate}
            onChange={(e) => setReplayDate(e.target.value)}
            className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs dark:border-slate-700 dark:bg-slate-950"
          >
            <option value="">Select Paper Replay Date...</option>
            {dates.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>
          {!snapshot?.stream_running ? (
            <button
              onClick={handleStartReplay}
              disabled={!replayDate}
              className="rounded bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-40"
            >
              Start Paper Stream
            </button>
          ) : (
            <button
              onClick={handleStopStream}
              className="rounded bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-700"
            >
              Stop Stream ({snapshot.stream_mode})
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="rounded border border-rose-500/40 bg-rose-500/10 px-4 py-2 text-xs text-rose-500">
          {error}
        </div>
      )}

      {/* Three side-by-side Live Charts: NIFTY, CE, PE */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <CandleRsiChartPanel
          chartId="live_nifty"
          title="Chart 1: NIFTY 50 Spot"
          subtitle="NSE_INDEX|Nifty 50"
          badges={[
            { label: "Spot", value: niftyLast ? niftyLast.close.toFixed(2) : "—" },
            { label: "RSI", value: niftyLast?.rsi != null ? niftyLast.rsi.toFixed(2) : "—" },
          ]}
          candles={nifty?.candles || []}
          overlays={nifty?.overlays}
          showChartPrime={toggles.nifty.chartprime}
          showLuxAlgo={toggles.nifty.luxalgo}
          onToggleChartPrime={(v) => persistToggles({ ...toggles, nifty: { ...toggles.nifty, chartprime: v } })}
          onToggleLuxAlgo={(v) => persistToggles({ ...toggles, nifty: { ...toggles.nifty, luxalgo: v } })}
          theme={theme}
          syncHub={syncHub}
        />

        <CandleRsiChartPanel
          chartId="live_ce"
          title={`Chart 2: Selected CE ${ce ? `(${ce.strike_price} CE)` : ""}`}
          subtitle={ce ? `${ce.trading_symbol} | ${ce.instrument_key}` : "Awaiting contract selection (>= ₹130)"}
          badges={
            ce
              ? [
                  { label: "Exp", value: ce.expiry },
                  { label: "Lot", value: String(ce.lot_size) },
                  { label: "LTP", value: `₹${(ceLast?.close ?? ce.current_premium).toFixed(2)}`, tone: "green" },
                  { label: "RSI", value: ceLast?.rsi != null ? ceLast.rsi.toFixed(2) : "—" },
                ]
              : []
          }
          candles={ce?.candles || []}
          overlays={ce?.overlays}
          showChartPrime={toggles.ce.chartprime}
          showLuxAlgo={toggles.ce.luxalgo}
          onToggleChartPrime={(v) => persistToggles({ ...toggles, ce: { ...toggles.ce, chartprime: v } })}
          onToggleLuxAlgo={(v) => persistToggles({ ...toggles, ce: { ...toggles.ce, luxalgo: v } })}
          theme={theme}
          syncHub={syncHub}
        />

        <CandleRsiChartPanel
          chartId="live_pe"
          title={`Chart 3: Selected PE ${pe ? `(${pe.strike_price} PE)` : ""}`}
          subtitle={pe ? `${pe.trading_symbol} | ${pe.instrument_key}` : "Awaiting contract selection (>= ₹130)"}
          badges={
            pe
              ? [
                  { label: "Exp", value: pe.expiry },
                  { label: "Lot", value: String(pe.lot_size) },
                  { label: "LTP", value: `₹${(peLast?.close ?? pe.current_premium).toFixed(2)}`, tone: "red" },
                  { label: "RSI", value: peLast?.rsi != null ? peLast.rsi.toFixed(2) : "—" },
                ]
              : []
          }
          candles={pe?.candles || []}
          overlays={pe?.overlays}
          showChartPrime={toggles.pe.chartprime}
          showLuxAlgo={toggles.pe.luxalgo}
          onToggleChartPrime={(v) => persistToggles({ ...toggles, pe: { ...toggles.pe, chartprime: v } })}
          onToggleLuxAlgo={(v) => persistToggles({ ...toggles, pe: { ...toggles.pe, luxalgo: v } })}
          theme={theme}
          syncHub={syncHub}
        />
      </div>

      {/* Positions below Live Charts */}
      <PositionsPanel compact />
    </div>
  );
};
