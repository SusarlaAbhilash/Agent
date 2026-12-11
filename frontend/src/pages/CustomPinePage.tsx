import React, { useEffect, useRef, useState } from "react";
import {
  ColorType,
  CrosshairMode,
  createChart,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import { api } from "../api";
import type { ThemeMode } from "../types";

const DEFAULT_PINE_SAMPLE = `//@version=5
strategy("Custom PE RSI + EMA Strategy", overlay=true, default_qty_value=1, process_orders_on_close=true)
rsiLen = input.int(14, "RSI Length")
fastLen = input.int(9, "Fast EMA")
slowLen = input.int(21, "Slow EMA")

rsiVal = ta.rsi(close, rsiLen)
emaFast = ta.ema(close, fastLen)
emaSlow = ta.ema(close, slowLen)

plot(emaFast, title="Fast EMA")
plot(emaSlow, title="Slow EMA")

longCond = rsiVal[1] <= 30 and rsiVal > 30 and close > open and emaFast >= emaSlow
exitCond = rsiVal[1] < 60 and rsiVal >= 60

if longCond
    strategy.entry("Long", strategy.long)

if exitCond
    strategy.close("Long")
`;

const SingleChartViewer: React.FC<{
  section: any;
  theme: ThemeMode;
  showVisuals: boolean;
}> = ({ section, theme, showVisuals }) => {
  const ref = useRef<HTMLDivElement | null>(null);
  const [hovered, setHovered] = useState<any>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const isDark = theme === "dark";
    const chart = createChart(el, {
      width: el.clientWidth,
      height: 300,
      layout: {
        background: { type: ColorType.Solid, color: isDark ? "#0f172a" : "#ffffff" },
        textColor: isDark ? "#cbd5e1" : "#334155",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: isDark ? "#1e293b" : "#e2e8f0" },
        horzLines: { color: isDark ? "#1e293b" : "#e2e8f0" },
      },
      crosshair: { mode: CrosshairMode.Normal },
      timeScale: {
        timeVisible: true,
        secondsVisible: false,
        tickMarkFormatter: (t: Time) =>
          new Date(Number(t) * 1000).toLocaleTimeString("en-IN", {
            timeZone: "Asia/Kolkata",
            hour: "2-digit",
            minute: "2-digit",
            hour12: false,
          }),
      },
    });

    const cs = chart.addCandlestickSeries({
      upColor: "#16a34a",
      downColor: "#dc2626",
      borderUpColor: "#16a34a",
      borderDownColor: "#dc2626",
      wickUpColor: "#22c55e",
      wickDownColor: "#ef4444",
    });

    const candles = section.candles || [];
    const byEpoch = new Map<number, any>();
    candles.forEach((c: any) => byEpoch.set(c.epoch_sec, c));

    cs.setData(
      candles.map((c: any) => ({
        time: c.epoch_sec as UTCTimestamp,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      }))
    );

    const markers: SeriesMarker<Time>[] = (section.markers || []).map((m: any) => ({
      time: m.epoch_sec as UTCTimestamp,
      position: m.position,
      color: m.color,
      shape: m.shape,
      text: m.text,
    }));
    cs.setMarkers(markers);

    if (showVisuals && section.plots) {
      const palette = ["#38bdf8", "#f59e0b", "#a855f7", "#ec4899"];
      section.plots.forEach((p: any, idx: number) => {
        if (!p.data?.length) return;
        const ls = chart.addLineSeries({
          color: palette[idx % palette.length],
          lineWidth: 2,
          title: p.name,
        });
        ls.setData(p.data.map((pt: any) => ({ time: pt.epoch_sec as UTCTimestamp, value: pt.value })));
      });
    }

    chart.timeScale().fitContent();
    chart.subscribeCrosshairMove((param) => {
      if (param.time === undefined) {
        setHovered(null);
        return;
      }
      setHovered(byEpoch.get(Number(param.time)) || null);
    });

    const ro = new ResizeObserver(() => {
      if (el) chart.applyOptions({ width: el.clientWidth });
    });
    ro.observe(el);
    return () => {
      ro.disconnect();
      chart.remove();
    };
  }, [section, theme, showVisuals]);

  return (
    <div className="space-y-2">
      <div ref={ref} className="w-full rounded border border-slate-200 dark:border-slate-800" />
      <div className="rounded border border-slate-200 bg-white p-2.5 font-mono text-[11px] dark:border-slate-800 dark:bg-slate-900">
        {hovered ? (
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            <span>Time: {hovered.timestamp}</span>
            <span>OHLC: {hovered.open}/{hovered.high}/{hovered.low}/{hovered.close}</span>
            <span>Vol: {hovered.volume}</span>
            <span>Pos: {hovered.position_status}</span>
            <span>
              Vars: {Object.entries(hovered.indicators || {}).map(([k, v]) => `${k}=${String(v)}`).join(", ") || "—"}
            </span>
          </div>
        ) : (
          <span className="text-slate-400">Move crosshair over candle to inspect OHLCV, script indicators &amp; position status</span>
        )}
      </div>
    </div>
  );
};

export const CustomPinePage: React.FC<{ theme: ThemeMode }> = ({ theme }) => {
  const [scriptName, setScriptName] = useState("Custom Strategy 1");
  const [scriptId, setScriptId] = useState<string | null>(null);
  const [sourceText, setSourceText] = useState(DEFAULT_PINE_SAMPLE);
  const [savedScripts, setSavedScripts] = useState<any[]>([]);
  const [compileInfo, setCompileInfo] = useState<any>(null);
  const [compat, setCompat] = useState<any>(null);
  const [showCompat, setShowCompat] = useState(false);

  // Single-instrument selection (NIFTY | CE | PE)
  const [instrumentType, setInstrumentType] = useState<"NIFTY" | "CE" | "PE">("PE");
  const [dates, setDates] = useState<string[]>([]);
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [expiries, setExpiries] = useState<any[]>([]);
  const [expiry, setExpiry] = useState("");
  const [strikes, setStrikes] = useState<number[]>([]);
  const [strikePrice, setStrikePrice] = useState<number | "">("");
  const [timeframeMode, setTimeframeMode] = useState<"1m" | "5m" | "both">("both");
  const [lots, setLots] = useState(0);
  const [executionModel, setExecutionModel] = useState<"tradingview_default" | "signal_candle_close">("tradingview_default");
  const [charges, setCharges] = useState(20);
  const [slippage, setSlippage] = useState<number | null>(null);
  const [userInputs, setUserInputs] = useState<Record<string, any>>({});
  const [entrySignalName, setEntrySignalName] = useState("");
  const [exitSignalName, setExitSignalName] = useState("");
  const [showVisuals, setShowVisuals] = useState(true);

  const [result, setResult] = useState<any>(null);
  const [runs, setRuns] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadMeta = () => {
    api.listPineScripts().then(setSavedScripts).catch(() => {});
    api.getPineRuns().then(setRuns).catch(() => {});
    api.getPineCompatibility().then(setCompat).catch(() => {});
  };

  useEffect(() => {
    loadMeta();
    api.getHistoricalDates(true).then((d) => {
      setDates(d);
      if (d.length > 0) {
        setStartDate(d[d.length - 1]);
        setEndDate(d[0]);
      }
    });
  }, []);

  useEffect(() => {
    if (!startDate) return;
    api.getHistoricalExpiries(startDate).then((exps) => {
      setExpiries(exps);
      if (exps.length > 0) setExpiry(exps[0].expiry);
    });
  }, [startDate]);

  useEffect(() => {
    if (!startDate || !expiry || instrumentType === "NIFTY") return;
    api.getHistoricalStrikes(startDate, expiry).then((s) => {
      const list = instrumentType === "CE" ? s.ce_strikes : s.pe_strikes;
      setStrikes(list);
      if (list.length > 0) setStrikePrice(list[Math.floor(list.length / 2)]);
      else setStrikePrice("");
    });
  }, [startDate, expiry, instrumentType]);

  const handleCompile = async () => {
    setError(null);
    try {
      const res = await api.compilePine(sourceText);
      setCompileInfo(res);
      const defaults: Record<string, any> = {};
      (res.inputs || []).forEach((i: any) => {
        defaults[i.name] = userInputs[i.name] ?? i.default;
      });
      setUserInputs(defaults);
    } catch (e: any) {
      setError(e.message);
    }
  };

  const handleSave = async () => {
    setError(null);
    try {
      const saved = await api.savePineScript({
        name: scriptName,
        source_text: sourceText,
        script_id: scriptId,
      });
      setScriptId(saved.script_id);
      setCompileInfo(saved);
      loadMeta();
    } catch (e: any) {
      setError(e.message);
    }
  };

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    setSourceText(text);
    setScriptName(file.name.replace(/\.(pine|txt)$/i, ""));
    setScriptId(null);
  };

  const handleRun = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.runPineBacktest({
        script_name: scriptName,
        script_id: scriptId,
        source_text: sourceText,
        instrument_type: instrumentType,
        expiry: instrumentType === "NIFTY" ? null : expiry,
        strike_price: instrumentType === "NIFTY" ? null : Number(strikePrice),
        start_date: startDate,
        end_date: endDate || startDate,
        timeframe_mode: timeframeMode,
        user_inputs: userInputs,
        execution_settings: {
          lots,
          execution_model: executionModel,
          charges_per_order: charges,
          slippage,
          entry_signal_name: entrySignalName || null,
          exit_signal_name: exitSignalName || null,
        },
      });
      setResult(res);
      setScriptId(res.script?.script_id || scriptId);
      setCompileInfo(res.script);
      loadMeta();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  const handleExportCsv = async () => {
    try {
      const csv = await api.exportPineCsv({
        script_name: scriptName,
        script_id: scriptId,
        source_text: sourceText,
        instrument_type: instrumentType,
        expiry: instrumentType === "NIFTY" ? null : expiry,
        strike_price: instrumentType === "NIFTY" ? null : Number(strikePrice),
        start_date: startDate,
        end_date: endDate || startDate,
        timeframe_mode: timeframeMode,
        user_inputs: userInputs,
        execution_settings: { lots, execution_model: executionModel, charges_per_order: charges, slippage, entry_signal_name: entrySignalName || null, exit_signal_name: exitSignalName || null },
      });
      const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `custom_pine_${instrumentType}_${startDate}.csv`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e: any) {
      setError(e.message);
    }
  };

  return (
    <div className="space-y-4">
      {/* Top Toolbar */}
      <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold">Custom Pine Script Backtester (Isolated Single-Instrument Sandbox)</h2>
            <p className="text-xs text-slate-500">
              Test Pine v4/v5/v6 scripts on ONE selected chart (NIFTY Spot, CE, or PE). Never affects built-in RSI or live orders.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={() => setShowCompat((v) => !v)}
              className="rounded border border-slate-300 px-2.5 py-1 text-xs dark:border-slate-700"
            >
              {showCompat ? "Hide Compatibility List" : "Pine Compatibility List"}
            </button>
            <label className="cursor-pointer rounded border border-slate-300 px-2.5 py-1 text-xs font-semibold dark:border-slate-700">
              Upload .pine / .txt
              <input type="file" accept=".pine,.txt" onChange={handleUpload} className="hidden" />
            </label>
            <button
              onClick={() => {
                setSourceText(DEFAULT_PINE_SAMPLE);
                setScriptId(null);
                setCompileInfo(null);
                setResult(null);
              }}
              className="rounded border border-slate-300 px-2.5 py-1 text-xs dark:border-slate-700"
            >
              Reset
            </button>
          </div>
        </div>

        {showCompat && compat && (
          <div className="rounded border border-slate-200 bg-slate-50 p-3 font-mono text-[11px] dark:border-slate-800 dark:bg-slate-950">
            <div>Versions: {compat.versions.join(", ")} | Declarations: {compat.declarations.join(", ")}</div>
            <div>TA: {compat.ta_functions.join(", ")}</div>
            <div>Orders/Plots: {compat.outputs_and_orders.join(", ")}</div>
            <div className="text-amber-500">Explicitly Unsupported: {compat.unsupported_explicit.join(", ")}</div>
          </div>
        )}

        <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
          {/* Script Editor */}
          <div className="space-y-2 lg:col-span-2">
            <div className="flex flex-wrap items-center gap-2">
              <input
                value={scriptName}
                onChange={(e) => setScriptName(e.target.value)}
                placeholder="Script Name"
                className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs font-semibold dark:border-slate-700 dark:bg-slate-950"
              />
              <select
                value={scriptId || ""}
                onChange={(e) => {
                  const found = savedScripts.find((s) => s.script_id === e.target.value);
                  if (found) {
                    setScriptId(found.script_id);
                    setScriptName(found.name);
                    setSourceText(found.source_text);
                  }
                }}
                className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs dark:border-slate-700 dark:bg-slate-950"
              >
                <option value="">Load Saved Script...</option>
                {savedScripts.map((s) => (
                  <option key={s.script_id} value={s.script_id}>
                    {s.name} (v{s.pine_version} {s.script_type})
                  </option>
                ))}
              </select>
              {compileInfo && (
                <span
                  className={`rounded px-2 py-0.5 font-mono text-[11px] font-bold ${
                    compileInfo.compiled_ok
                      ? "bg-emerald-500/20 text-emerald-500"
                      : "bg-rose-500/20 text-rose-500"
                  }`}
                >
                  Pine v{compileInfo.pine_version} • {compileInfo.script_type.toUpperCase()} •{" "}
                  {compileInfo.compiled_ok ? "COMPILED" : "ERRORS"}
                </span>
              )}
            </div>

            <textarea
              value={sourceText}
              onChange={(e) => setSourceText(e.target.value)}
              rows={13}
              spellCheck={false}
              className="w-full rounded-lg border border-slate-300 bg-slate-950 p-3 font-mono text-xs text-slate-100 focus:outline-none dark:border-slate-700"
            />

            <div className="flex flex-wrap gap-2">
              <button
                onClick={handleCompile}
                className="rounded border border-sky-500 px-3 py-1.5 text-xs font-bold text-sky-500 hover:bg-sky-500/10"
              >
                Compile / Validate
              </button>
              <button
                onClick={handleSave}
                className="rounded border border-slate-300 px-3 py-1.5 text-xs font-semibold dark:border-slate-700"
              >
                Save Script
              </button>
              <button
                onClick={handleRun}
                disabled={loading || !startDate}
                className="rounded bg-sky-600 px-4 py-1.5 text-xs font-bold text-white hover:bg-sky-700 disabled:opacity-40"
              >
                {loading ? "Running..." : "Run Backtest"}
              </button>
              {result && (
                <button
                  onClick={handleExportCsv}
                  className="rounded border border-slate-300 px-3 py-1.5 text-xs font-semibold dark:border-slate-700"
                >
                  Export CSV
                </button>
              )}
            </div>
          </div>

          {/* Single-Instrument & Execution Selection Panel */}
          <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs dark:border-slate-800 dark:bg-slate-950">
            <div>
              <label className="mb-1 block text-[11px] font-bold uppercase text-slate-500">
                Instrument to Test (Single Chart)
              </label>
              <div className="grid grid-cols-3 gap-1">
                {(["NIFTY", "CE", "PE"] as const).map((t) => (
                  <button
                    key={t}
                    onClick={() => setInstrumentType(t)}
                    className={`rounded py-1.5 font-bold ${
                      instrumentType === t
                        ? "bg-sky-600 text-white"
                        : "bg-white text-slate-600 dark:bg-slate-900 dark:text-slate-300"
                    }`}
                  >
                    {t === "NIFTY" ? "NIFTY Spot" : t}
                  </button>
                ))}
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="mb-1 block text-[11px] font-semibold">Start Date</label>
                <select
                  value={startDate}
                  onChange={(e) => setStartDate(e.target.value)}
                  className="w-full rounded border border-slate-300 bg-white px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
                >
                  {dates.map((d) => (
                    <option key={d} value={d}>
                      {d}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-semibold">End Date</label>
                <select
                  value={endDate}
                  onChange={(e) => setEndDate(e.target.value)}
                  className="w-full rounded border border-slate-300 bg-white px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
                >
                  {dates.map((d) => (
                    <option key={d} value={d}>
                      {d}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            {instrumentType !== "NIFTY" && (
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="mb-1 block text-[11px] font-semibold">Historical Expiry</label>
                  <select
                    value={expiry}
                    onChange={(e) => setExpiry(e.target.value)}
                    className="w-full rounded border border-slate-300 bg-white px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
                  >
                    {expiries.map((ex) => (
                      <option key={ex.expiry} value={ex.expiry}>
                        {ex.expiry}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-semibold">{instrumentType} Strike</label>
                  <select
                    value={strikePrice}
                    onChange={(e) => setStrikePrice(Number(e.target.value))}
                    className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono dark:border-slate-700 dark:bg-slate-900"
                  >
                    {strikes.map((s) => (
                      <option key={s} value={s}>
                        {s} {instrumentType}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            )}

            <div className="grid grid-cols-3 gap-2">
              <div>
                <label className="mb-1 block text-[11px] font-semibold">Timeframe</label>
                <select
                  value={timeframeMode}
                  onChange={(e) => setTimeframeMode(e.target.value as any)}
                  className="w-full rounded border border-slate-300 bg-white px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
                >
                  <option value="1m">1 Minute</option>
                  <option value="5m">5 Minutes</option>
                  <option value="both">Both</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-semibold">Lots Override (0 = Script)</label>
                <input
                  type="number"
                  min={0}
                  value={lots}
                  onChange={(e) => setLots(Number(e.target.value))}
                  className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono dark:border-slate-700 dark:bg-slate-900"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-semibold">Charges/Ord</label>
                <input
                  type="number"
                  value={charges}
                  onChange={(e) => setCharges(Number(e.target.value))}
                  className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono dark:border-slate-700 dark:bg-slate-900"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="mb-1 block text-[11px] font-semibold">Fill Model</label>
                <select
                  value={executionModel}
                  onChange={(e) => setExecutionModel(e.target.value as any)}
                  className="w-full rounded border border-slate-300 bg-white px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
                >
                  <option value="tradingview_default">TV Default (Next Open / Close if flagged)</option>
                  <option value="signal_candle_close">Signal Candle Close</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-semibold">Slippage Override (pts)</label>
                <input
                  type="number"
                  step={0.05}
                  value={slippage ?? ""}
                  placeholder="Use script ticks"
                  onChange={(e) => setSlippage(e.target.value === "" ? null : Number(e.target.value))}
                  className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono dark:border-slate-700 dark:bg-slate-900"
                />
              </div>
            </div>

            {/* Dynamic Pine Inputs */}
            {compileInfo?.inputs?.length > 0 && (
              <div className="border-t border-slate-200 pt-2 dark:border-slate-800">
                <div className="mb-1 text-[11px] font-bold uppercase text-slate-500">Script Inputs</div>
                <div className="grid grid-cols-2 gap-2">
                  {compileInfo.inputs.map((inp: any) => (
                    <div key={inp.name}>
                      <label className="block text-[10px] text-slate-500">{inp.title || inp.name}</label>
                      <input
                        value={userInputs[inp.name] ?? inp.default ?? ""}
                        onChange={(e) =>
                          setUserInputs({
                            ...userInputs,
                            [inp.name]: typeof inp.default === "number" ? Number(e.target.value) : e.target.value,
                          })
                        }
                        className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono dark:border-slate-700 dark:bg-slate-900"
                      />
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Indicator() Signal Mapping */}
            {compileInfo?.script_type === "indicator" && (
              <div className="space-y-2 border-t border-slate-200 pt-2 dark:border-slate-800">
                <div className="text-[11px] font-bold text-amber-500">
                  Indicator Signal Mapping (Optional for P&amp;L)
                </div>
                <select
                  value={entrySignalName}
                  onChange={(e) => setEntrySignalName(e.target.value)}
                  className="w-full rounded border border-slate-300 bg-white px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
                >
                  <option value="">Select Entry Signal Output...</option>
                  {(compileInfo.signal_outputs || []).map((s: string) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </select>
                <select
                  value={exitSignalName}
                  onChange={(e) => setExitSignalName(e.target.value)}
                  className="w-full rounded border border-slate-300 bg-white px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
                >
                  <option value="">Select Exit Signal Output...</option>
                  {(compileInfo.signal_outputs || []).map((s: string) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>
        </div>

        {/* Compiler Diagnostics */}
        {compileInfo?.diagnostics?.length > 0 && (
          <div className="rounded border border-amber-500/30 bg-amber-500/10 p-2.5 font-mono text-[11px]">
            {compileInfo.diagnostics.map((d: any, i: number) => (
              <div
                key={i}
                className={d.severity === "error" ? "font-bold text-rose-500" : "text-amber-600 dark:text-amber-300"}
              >
                [{d.severity.toUpperCase()}] Line {d.line}, Col {d.column}: {d.message}
              </div>
            ))}
          </div>
        )}
      </div>

      {error && (
        <div className="rounded border border-rose-500/40 bg-rose-500/10 px-4 py-2 text-xs text-rose-500">
          {error}
        </div>
      )}

      {/* Single-Instrument Results (1m first, 5m second when Both) */}
      {result && (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white px-4 py-2 font-mono text-xs dark:border-slate-800 dark:bg-slate-900">
            <div className="flex flex-wrap gap-4">
              <span>Run: {result.run_id}</span>
              <span>Instrument: {result.instrument?.trading_symbol} ({result.instrument?.instrument_type})</span>
              {result.instrument?.expiry && <span>Expiry: {result.instrument.expiry}</span>}
              <span>Data: {result.source_data_version}</span>
            </div>
            <label className="flex items-center gap-1.5 font-sans font-semibold">
              <input
                type="checkbox"
                checked={showVisuals}
                onChange={(e) => setShowVisuals(e.target.checked)}
              />
              Script Plots ON/OFF
            </label>
          </div>

          {result.error && (
            <div className="rounded border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-500">
              {result.error}
            </div>
          )}

          {result.ordered_timeframes.map((tf: string) => {
            const sec = result.sections?.[tf];
            if (!sec) return null;
            const s = sec.summary;
            return (
              <div
                key={tf}
                className="space-y-4 rounded-xl border border-slate-200 bg-slate-50/70 p-4 dark:border-slate-800 dark:bg-slate-900/50"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-bold">
                    {tf === "1m"
                      ? `One-Minute Results — ${result.instrument?.trading_symbol}`
                      : `Five-Minute Results (Generated from 1m) — ${result.instrument?.trading_symbol}`}
                  </h3>
                  <span className="font-mono text-[11px] text-slate-500">
                    Fill Model: {sec.execution_assumptions?.execution_model || "—"} | Commission:{" "}
                    {sec.execution_assumptions?.commission_per_order ?? 0} | Slippage:{" "}
                    {sec.execution_assumptions?.slippage ?? 0}
                  </span>
                </div>

                <SingleChartViewer section={sec} theme={theme} showVisuals={showVisuals} />

                {sec.no_trade_banner && (
                  <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-700 dark:text-amber-300">
                    <div className="font-bold">{sec.no_trade_banner}</div>
                    <div>
                      Instrument: {result.instrument?.trading_symbol} | Strike:{" "}
                      {result.instrument?.strike_price ?? "Spot"} | Expiry:{" "}
                      {result.instrument?.expiry ?? "—"} | Timeframe: {tf} | Reason: {sec.no_trade_reason}
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
                  {[
                    ["Trades", s.total_trades],
                    ["Unresolved", s.unresolved_trades],
                    ["Win Rate", `${s.win_rate}%`],
                    ["Points", s.total_points.toFixed(2)],
                    ["Gross P&L", `₹${(s.gross_profit + s.gross_loss).toFixed(2)}`],
                    ["Charges", `₹${s.total_charges.toFixed(2)}`],
                    ["Net P&L", `₹${s.net_pnl.toFixed(2)}`],
                    ["Max DD", `₹${s.max_drawdown.toFixed(2)}`],
                  ].map(([k, v]) => (
                    <div
                      key={String(k)}
                      className="rounded border border-slate-200 bg-white px-2.5 py-1.5 dark:border-slate-800 dark:bg-slate-900"
                    >
                      <div className="text-[10px] text-slate-500">{k}</div>
                      <div className="font-mono text-xs font-bold">{v}</div>
                    </div>
                  ))}
                </div>

                <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
                  <table className="w-full text-left font-mono text-[11px]">
                    <thead className="bg-slate-50 text-slate-500 dark:bg-slate-950">
                      <tr>
                        <th className="px-2 py-1.5">#</th>
                        <th className="px-2 py-1.5">Instrument</th>
                        <th className="px-2 py-1.5">Entry Signal</th>
                        <th className="px-2 py-1.5">Entry Fill</th>
                        <th className="px-2 py-1.5">Entry Px</th>
                        <th className="px-2 py-1.5">Exit Signal</th>
                        <th className="px-2 py-1.5">Exit Fill</th>
                        <th className="px-2 py-1.5">Exit Px</th>
                        <th className="px-2 py-1.5">Qty</th>
                        <th className="px-2 py-1.5">Pts</th>
                        <th className="px-2 py-1.5">Net P&amp;L</th>
                        <th className="px-2 py-1.5">Hold</th>
                        <th className="px-2 py-1.5">Reasons</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                      {sec.trades.map((t: any) => (
                        <tr key={t.trade_number}>
                          <td className="px-2 py-1.5">{t.trade_number}</td>
                          <td className="px-2 py-1.5 font-sans">{t.trading_symbol}</td>
                          <td className="px-2 py-1.5">{t.entry_signal_candle}</td>
                          <td className="px-2 py-1.5">{t.entry_fill_time}</td>
                          <td className="px-2 py-1.5">{Number(t.entry_price).toFixed(2)}</td>
                          <td className="px-2 py-1.5">{t.exit_signal_candle ?? "—"}</td>
                          <td className="px-2 py-1.5">{t.exit_fill_time ?? "UNRESOLVED"}</td>
                          <td className="px-2 py-1.5">{t.exit_price != null ? Number(t.exit_price).toFixed(2) : "—"}</td>
                          <td className="px-2 py-1.5">{t.quantity}</td>
                          <td className="px-2 py-1.5">{t.points != null ? Number(t.points).toFixed(2) : "—"}</td>
                          <td className={`px-2 py-1.5 font-bold ${(t.net_pnl ?? 0) >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                            {t.net_pnl != null ? Number(t.net_pnl).toFixed(2) : "—"}
                          </td>
                          <td className="px-2 py-1.5">{t.holding_minutes != null ? `${t.holding_minutes}m` : "—"}</td>
                          <td className="px-2 py-1.5 font-sans">{t.entry_reason} → {t.exit_reason}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Test History */}
      {runs.length > 0 && (
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="mb-2 text-xs font-bold uppercase text-slate-500">Custom Script Run History</h3>
          <div className="max-h-48 overflow-auto font-mono text-[11px]">
            <table className="w-full text-left">
              <thead className="text-slate-500">
                <tr>
                  <th className="py-1">Run ID</th>
                  <th className="py-1">Instrument</th>
                  <th className="py-1">Expiry</th>
                  <th className="py-1">Dates</th>
                  <th className="py-1">TF</th>
                  <th className="py-1">Created</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {runs.map((r) => (
                  <tr key={r.run_id}>
                    <td className="py-1">{r.run_id}</td>
                    <td className="py-1">{r.trading_symbol}</td>
                    <td className="py-1">{r.expiry || "—"}</td>
                    <td className="py-1">{r.start_date}..{r.end_date}</td>
                    <td className="py-1">{r.timeframe_mode}</td>
                    <td className="py-1">{r.created_at}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};
