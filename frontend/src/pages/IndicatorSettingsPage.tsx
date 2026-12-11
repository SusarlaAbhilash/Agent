import React, { useEffect, useState } from "react";
import { api } from "../api";

export const IndicatorSettingsPage: React.FC = () => {
  const [cfg, setCfg] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // TradingView RSI Parity Validation state
  const [parityTf, setParityTf] = useState<"1m" | "5m">("1m");
  const [parityResult, setParityResult] = useState<any>(null);
  const [parityLoading, setParityLoading] = useState(false);

  useEffect(() => {
    api.getIndicatorSettings().then(setCfg).catch((e) => setError(e.message));
  }, []);

  const save = async () => {
    setError(null);
    setMsg(null);
    try {
      const updated = await api.updateIndicatorSettings({
        chartprime_lookback: cfg.chartprime_lookback,
        chartprime_vol_len: cfg.chartprime_vol_len,
        chartprime_box_width: cfg.chartprime_box_width,
        luxalgo_left_bars: cfg.luxalgo_left_bars,
        luxalgo_right_bars: cfg.luxalgo_right_bars,
        luxalgo_volume_thresh: cfg.luxalgo_volume_thresh,
        luxalgo_show_breaks: cfg.luxalgo_show_breaks,
        toggles_json: cfg.toggles_json,
      });
      setCfg(updated);
      setMsg("Indicator settings & chart toggles saved.");
    } catch (e: any) {
      setError(e.message);
    }
  };

  const runRsiParity = async () => {
    setParityLoading(true);
    setError(null);
    try {
      const res = await api.validateRsiParity({ timeframe: parityTf });
      setParityResult(res);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setParityLoading(false);
    }
  };

  if (!cfg) return <div className="p-4 text-xs text-slate-400">Loading indicator settings...</div>;

  const setToggle = (scope: "live" | "backtest", chart: "nifty" | "ce" | "pe", ind: "chartprime" | "luxalgo", val: boolean) => {
    setCfg({
      ...cfg,
      toggles_json: {
        ...cfg.toggles_json,
        [scope]: {
          ...cfg.toggles_json[scope],
          [chart]: {
            ...cfg.toggles_json[scope][chart],
            [ind]: val,
          },
        },
      },
    });
  };

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* ChartPrime High Volume Boxes */}
        <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <div>
            <h2 className="text-sm font-bold text-emerald-500">
              Indicator 1: ChartPrime High Volume Boxes
            </h2>
            <p className="text-[11px] text-slate-500">
              Visual overlay only (does not alter built-in RSI strategy). License: MPL 2.0
            </p>
          </div>

          <div className="grid grid-cols-3 gap-3 text-xs">
            <div>
              <label className="mb-1 block text-[11px] font-semibold">Lookback Period</label>
              <input
                type="number"
                min={1}
                value={cfg.chartprime_lookback}
                onChange={(e) => setCfg({ ...cfg, chartprime_lookback: Number(e.target.value) })}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-950"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold">Delta Vol Filter Len</label>
              <input
                type="number"
                min={1}
                value={cfg.chartprime_vol_len}
                onChange={(e) => setCfg({ ...cfg, chartprime_vol_len: Number(e.target.value) })}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-950"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold">Adjust Box Width</label>
              <input
                type="number"
                step={0.1}
                min={0}
                value={cfg.chartprime_box_width}
                onChange={(e) => setCfg({ ...cfg, chartprime_box_width: Number(e.target.value) })}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-950"
              />
            </div>
          </div>

          <div className="rounded border border-slate-200 bg-slate-50 p-2 text-[11px] text-slate-600 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-400">
            {cfg.licenses?.chartprime}
          </div>
        </div>

        {/* LuxAlgo S/R Levels with Breaks */}
        <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <div>
            <h2 className="text-sm font-bold text-blue-400">
              Indicator 2: LuxAlgo Support &amp; Resistance Levels with Breaks
            </h2>
            <p className="text-[11px] text-slate-500">
              Visual overlay only (does not alter built-in RSI strategy). License: CC BY-NC-SA 4.0
            </p>
          </div>

          <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
            <div>
              <label className="mb-1 block text-[11px] font-semibold">Left Bars</label>
              <input
                type="number"
                min={1}
                value={cfg.luxalgo_left_bars}
                onChange={(e) => setCfg({ ...cfg, luxalgo_left_bars: Number(e.target.value) })}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-950"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold">Right Bars</label>
              <input
                type="number"
                min={1}
                value={cfg.luxalgo_right_bars}
                onChange={(e) => setCfg({ ...cfg, luxalgo_right_bars: Number(e.target.value) })}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-950"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold">Vol Threshold</label>
              <input
                type="number"
                value={cfg.luxalgo_volume_thresh}
                onChange={(e) => setCfg({ ...cfg, luxalgo_volume_thresh: Number(e.target.value) })}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-950"
              />
            </div>
            <label className="flex items-center gap-2 pt-5 font-semibold">
              <input
                type="checkbox"
                checked={cfg.luxalgo_show_breaks}
                onChange={(e) => setCfg({ ...cfg, luxalgo_show_breaks: e.target.checked })}
              />
              Show Breaks
            </label>
          </div>

          <div className="rounded border border-amber-500/30 bg-amber-500/10 p-2 text-[11px] text-amber-700 dark:text-amber-300">
            {cfg.licenses?.luxalgo}
          </div>
        </div>
      </div>

      {/* Per-Chart Independent Toggle Matrix */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <h3 className="mb-2 text-xs font-bold uppercase text-slate-500">
          Per-Chart Overlay Toggles (Persisted Across Refresh)
        </h3>
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {(["live", "backtest"] as const).map((scope) => (
            <div key={scope} className="rounded border border-slate-200 p-3 dark:border-slate-800">
              <div className="mb-2 text-xs font-bold uppercase">{scope} Charts</div>
              <div className="space-y-2 text-xs">
                {(["nifty", "ce", "pe"] as const).map((chart) => (
                  <div key={chart} className="flex items-center justify-between">
                    <span className="font-mono font-semibold uppercase">{chart}</span>
                    <div className="flex gap-4">
                      <label className="flex items-center gap-1.5">
                        <input
                          type="checkbox"
                          checked={cfg.toggles_json?.[scope]?.[chart]?.chartprime ?? true}
                          onChange={(e) => setToggle(scope, chart, "chartprime", e.target.checked)}
                        />
                        ChartPrime
                      </label>
                      <label className="flex items-center gap-1.5">
                        <input
                          type="checkbox"
                          checked={cfg.toggles_json?.[scope]?.[chart]?.luxalgo ?? true}
                          onChange={(e) => setToggle(scope, chart, "luxalgo", e.target.checked)}
                        />
                        LuxAlgo
                      </label>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>

        <div className="mt-4 flex items-center gap-3">
          <button
            onClick={save}
            className="rounded bg-sky-600 px-4 py-1.5 text-xs font-bold text-white hover:bg-sky-700"
          >
            Save Indicator Settings
          </button>
          {msg && <span className="text-xs font-semibold text-emerald-500">{msg}</span>}
          {error && <span className="text-xs font-semibold text-rose-500">{error}</span>}
        </div>
      </div>

      {/* TradingView RSI(14) Parity Validation (Section 4) */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-bold">TradingView RSI(14) Parity Validation</h3>
            <p className="text-xs text-slate-500">
              Compares application Wilder RMA RSI(14) against TradingView <code>ta.rsi(close, 14)</code> across imported candles, overnight gaps, and 30/60 crossings.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <select
              value={parityTf}
              onChange={(e) => setParityTf(e.target.value as "1m" | "5m")}
              className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs dark:border-slate-700 dark:bg-slate-950"
            >
              <option value="1m">1m Candles</option>
              <option value="5m">Generated 5m Candles</option>
            </select>
            <button
              onClick={runRsiParity}
              disabled={parityLoading}
              className="rounded bg-emerald-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-emerald-700"
            >
              {parityLoading ? "Validating..." : "Run TradingView Parity Check"}
            </button>
          </div>
        </div>

        {parityResult && (
          <div className="mt-3 space-y-3">
            <div className="flex flex-wrap gap-3 font-mono text-xs">
              <span
                className={`rounded px-2 py-0.5 font-bold ${
                  parityResult.status === "PASS"
                    ? "bg-emerald-500/20 text-emerald-500"
                    : "bg-rose-500/20 text-rose-500"
                }`}
              >
                PARITY: {parityResult.status}
              </span>
              <span>Bars: {parityResult.total_bars}</span>
              <span>First Valid Bar: {parityResult.first_valid_app_index} (TV: {parityResult.first_valid_tv_index})</span>
              <span>Mismatches: {parityResult.mismatches}</span>
              <span>Max Diff: {parityResult.max_difference ?? 0}</span>
              <span>30/60 Crossings Match: {parityResult.crossings_30_match && parityResult.crossings_60_match ? "PASS" : "FAIL"}</span>
              <span>Overnight Continuity: {parityResult.overnight_continuity_ok ? "PASS" : "FAIL"}</span>
            </div>

            <div className="max-h-60 overflow-auto rounded border border-slate-200 dark:border-slate-800">
              <table className="w-full text-left font-mono text-[11px]">
                <thead className="bg-slate-50 text-slate-500 dark:bg-slate-950">
                  <tr>
                    <th className="px-2 py-1">Timestamp</th>
                    <th className="px-2 py-1">Close</th>
                    <th className="px-2 py-1">TradingView RSI</th>
                    <th className="px-2 py-1">App RSI</th>
                    <th className="px-2 py-1">Diff</th>
                    <th className="px-2 py-1">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {parityResult.rows.slice(-40).reverse().map((r: any) => (
                    <tr key={r.index}>
                      <td className="px-2 py-1">{r.timestamp}</td>
                      <td className="px-2 py-1">{Number(r.close).toFixed(2)}</td>
                      <td className="px-2 py-1">{r.tv_value != null ? Number(r.tv_value).toFixed(6) : "na"}</td>
                      <td className="px-2 py-1">{r.app_value != null ? Number(r.app_value).toFixed(6) : "na"}</td>
                      <td className="px-2 py-1">{r.difference != null ? Number(r.difference).toExponential(2) : "—"}</td>
                      <td className="px-2 py-1 font-bold text-emerald-500">{r.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
