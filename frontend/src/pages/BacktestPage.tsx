import React, { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { CandleRsiChartPanel } from "../components/CandleRsiChartPanel";
import { ChartSyncHub } from "../components/ChartSyncContext";
import type {
  BacktestResponse,
  BacktestSection,
  CandlePoint,
  IndicatorTogglesMap,
  ThemeMode,
} from "../types";

interface Props {
  theme: ThemeMode;
}

const DEFAULT_BT_TOGGLES: IndicatorTogglesMap["backtest"] = {
  nifty: { chartprime: true, luxalgo: true },
  ce: { chartprime: true, luxalgo: true },
  pe: { chartprime: true, luxalgo: true },
};

const SectionView: React.FC<{
  section: BacktestSection;
  label: string;
  theme: ThemeMode;
  syncCharts: boolean;
  toggles: IndicatorTogglesMap["backtest"];
  onChangeToggles: (next: IndicatorTogglesMap["backtest"]) => void;
}> = ({ section, label, theme, syncCharts, toggles, onChangeToggles }) => {
  const ceKeys = Object.keys(section.ce_charts);
  const peKeys = Object.keys(section.pe_charts);
  const [selectedCeKey, setSelectedCeKey] = useState<string>(ceKeys[0] || "");
  const [selectedPeKey, setSelectedPeKey] = useState<string>(peKeys[0] || "");
  const [inspectedCandle, setInspectedCandle] = useState<CandlePoint | null>(null);
  const [inspectedLeg, setInspectedLeg] = useState<string>("CE");

  const [filterType, setFilterType] = useState<"ALL" | "CE" | "PE">("ALL");
  const [filterOutcome, setFilterOutcome] = useState<"ALL" | "WIN" | "LOSS">("ALL");

  useEffect(() => {
    if (ceKeys.length && !ceKeys.includes(selectedCeKey)) setSelectedCeKey(ceKeys[0]);
    if (peKeys.length && !peKeys.includes(selectedPeKey)) setSelectedPeKey(peKeys[0]);
  }, [section]);

  const syncHub = useMemo(() => new ChartSyncHub(), []);
  useEffect(() => {
    syncHub.syncEnabled = syncCharts;
  }, [syncCharts, syncHub]);

  const ceChart = section.ce_charts[selectedCeKey];
  const peChart = section.pe_charts[selectedPeKey];

  const filteredTrades = section.trades.filter((t) => {
    if (filterType !== "ALL" && t.option_type !== filterType) return false;
    if (filterOutcome !== "ALL" && t.net_pnl == null) return false;
    if (filterOutcome === "WIN" && (t.net_pnl ?? 0) <= 0) return false;
    if (filterOutcome === "LOSS" && (t.net_pnl ?? 0) >= 0) return false;
    return true;
  });

  const s = section.summary;

  return (
    <div className="space-y-4 rounded-xl border border-slate-200 bg-slate-50/70 p-4 dark:border-slate-800 dark:bg-slate-900/50">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2.5 dark:border-slate-800">
        <h2 className="text-base font-bold text-slate-900 dark:text-slate-100">{label}</h2>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {ceKeys.length > 1 && (
            <label className="flex items-center gap-1">
              <span className="text-slate-500">Inspect CE:</span>
              <select
                value={selectedCeKey}
                onChange={(e) => setSelectedCeKey(e.target.value)}
                className="rounded border border-slate-300 bg-white px-2 py-1 dark:border-slate-700 dark:bg-slate-950"
              >
                {ceKeys.map((k) => (
                  <option key={k} value={k}>
                    {k} CE
                  </option>
                ))}
              </select>
            </label>
          )}
          {peKeys.length > 1 && (
            <label className="flex items-center gap-1">
              <span className="text-slate-500">Inspect PE:</span>
              <select
                value={selectedPeKey}
                onChange={(e) => setSelectedPeKey(e.target.value)}
                className="rounded border border-slate-300 bg-white px-2 py-1 dark:border-slate-700 dark:bg-slate-950"
              >
                {peKeys.map((k) => (
                  <option key={k} value={k}>
                    {k} PE
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      </div>

      {/* Three Side-by-Side Candlestick + RSI Charts with Independent ChartPrime & LuxAlgo Toggles */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <CandleRsiChartPanel
          chartId={`${section.timeframe}_nifty`}
          title={`NIFTY Spot (${section.timeframe})`}
          subtitle={section.nifty_chart.instrument_key}
          candles={section.nifty_chart.candles}
          overlays={section.nifty_chart.overlays}
          showChartPrime={toggles.nifty.chartprime}
          showLuxAlgo={toggles.nifty.luxalgo}
          onToggleChartPrime={(v) => onChangeToggles({ ...toggles, nifty: { ...toggles.nifty, chartprime: v } })}
          onToggleLuxAlgo={(v) => onChangeToggles({ ...toggles, nifty: { ...toggles.nifty, luxalgo: v } })}
          theme={theme}
          syncHub={syncHub}
          onInspectCandle={(c) => {
            if (c) {
              setInspectedLeg("NIFTY");
              setInspectedCandle(c);
            }
          }}
        />

        <CandleRsiChartPanel
          chartId={`${section.timeframe}_ce`}
          title={`Selected CE (${ceChart ? `${ceChart.strike_price} CE` : "None"})`}
          subtitle={ceChart ? `${ceChart.trading_symbol} | Exp: ${ceChart.expiry}` : "No CE selected"}
          candles={ceChart?.candles || []}
          overlays={ceChart?.overlays}
          showChartPrime={toggles.ce.chartprime}
          showLuxAlgo={toggles.ce.luxalgo}
          onToggleChartPrime={(v) => onChangeToggles({ ...toggles, ce: { ...toggles.ce, chartprime: v } })}
          onToggleLuxAlgo={(v) => onChangeToggles({ ...toggles, ce: { ...toggles.ce, luxalgo: v } })}
          theme={theme}
          syncHub={syncHub}
          noTradeMessage={ceChart?.no_trade_reason ? `No trade generated for this strike on this date: ${ceChart.no_trade_reason}` : null}
          onInspectCandle={(c) => {
            if (c) {
              setInspectedLeg(`CE ${ceChart?.strike_price ?? ""}`);
              setInspectedCandle(c);
            }
          }}
        />

        <CandleRsiChartPanel
          chartId={`${section.timeframe}_pe`}
          title={`Selected PE (${peChart ? `${peChart.strike_price} PE` : "None"})`}
          subtitle={peChart ? `${peChart.trading_symbol} | Exp: ${peChart.expiry}` : "No PE selected"}
          candles={peChart?.candles || []}
          overlays={peChart?.overlays}
          showChartPrime={toggles.pe.chartprime}
          showLuxAlgo={toggles.pe.luxalgo}
          onToggleChartPrime={(v) => onChangeToggles({ ...toggles, pe: { ...toggles.pe, chartprime: v } })}
          onToggleLuxAlgo={(v) => onChangeToggles({ ...toggles, pe: { ...toggles.pe, luxalgo: v } })}
          theme={theme}
          syncHub={syncHub}
          noTradeMessage={peChart?.no_trade_reason ? `No trade generated for this strike on this date: ${peChart.no_trade_reason}` : null}
          onInspectCandle={(c) => {
            if (c) {
              setInspectedLeg(`PE ${peChart?.strike_price ?? ""}`);
              setInspectedCandle(c);
            }
          }}
        />
      </div>

      {/* Manual Historical Verification Inspector (Section 17) */}
      <div className="rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900">
        <div className="mb-1.5 flex items-center justify-between">
          <h3 className="text-xs font-bold uppercase tracking-wide text-slate-600 dark:text-slate-300">
            Manual Historical Crosshair Verification ({inspectedLeg})
          </h3>
          <span className="text-[11px] text-slate-400">
            Hover over any candle to inspect RSI, S/R levels, volume oscillator &amp; exact strategy checks
          </span>
        </div>
        {inspectedCandle ? (
          <div className="grid grid-cols-2 gap-2 font-mono text-xs md:grid-cols-4 lg:grid-cols-6">
            <div>
              <span className="text-slate-400">Time:</span> {inspectedCandle.timestamp}
            </div>
            <div>
              <span className="text-slate-400">OHLC:</span> {inspectedCandle.open.toFixed(2)} /{" "}
              {inspectedCandle.high.toFixed(2)} / {inspectedCandle.low.toFixed(2)} /{" "}
              {inspectedCandle.close.toFixed(2)}
            </div>
            <div>
              <span className="text-slate-400">Vol / OI:</span> {inspectedCandle.volume} /{" "}
              {inspectedCandle.oi ?? "N/A"}
            </div>
            <div>
              <span className="text-slate-400">Color:</span>{" "}
              <span
                className={
                  inspectedCandle.candle_color === "green"
                    ? "font-bold text-emerald-500"
                    : "font-bold text-rose-500"
                }
              >
                {inspectedCandle.candle_color?.toUpperCase()}
              </span>
            </div>
            <div>
              <span className="text-slate-400">Prev / Curr RSI:</span>{" "}
              {inspectedCandle.prev_rsi != null ? inspectedCandle.prev_rsi.toFixed(4) : "Warmup"} →{" "}
              {inspectedCandle.rsi != null ? inspectedCandle.rsi.toFixed(4) : "Warmup"}
            </div>
            <div>
              <span className="text-slate-400">Opp RSI:</span>{" "}
              {inspectedCandle.opposite_rsi != null ? inspectedCandle.opposite_rsi.toFixed(4) : "N/A"}
            </div>
            <div>
              <span className="text-slate-400">CP Sup / Res:</span>{" "}
              {inspectedCandle.cp_support != null ? inspectedCandle.cp_support.toFixed(2) : "—"} /{" "}
              {inspectedCandle.cp_resistance != null ? inspectedCandle.cp_resistance.toFixed(2) : "—"}
            </div>
            <div>
              <span className="text-slate-400">CP Delta Vol:</span>{" "}
              {inspectedCandle.cp_delta_vol != null ? inspectedCandle.cp_delta_vol : "—"}
            </div>
            <div>
              <span className="text-slate-400">Lux Sup / Res:</span>{" "}
              {inspectedCandle.lux_support != null ? inspectedCandle.lux_support.toFixed(2) : "—"} /{" "}
              {inspectedCandle.lux_resistance != null ? inspectedCandle.lux_resistance.toFixed(2) : "—"}
            </div>
            <div>
              <span className="text-slate-400">Lux Vol Osc:</span>{" "}
              {inspectedCandle.lux_osc != null ? `${inspectedCandle.lux_osc}%` : "—"}
            </div>
            <div className="col-span-2 md:col-span-3">
              <span className="text-slate-400">Entry Check:</span>{" "}
              <span
                className={
                  inspectedCandle.entry_allowed
                    ? "font-semibold text-emerald-500"
                    : inspectedCandle.entry_satisfied
                      ? "font-semibold text-amber-500"
                      : "text-slate-500"
                }
              >
                {inspectedCandle.entry_allowed ? "ALLOWED" : inspectedCandle.entry_satisfied ? "BLOCKED" : "NO"}
              </span>{" "}
              — {inspectedCandle.entry_reason || "—"}
            </div>
            <div className="col-span-2 md:col-span-3">
              <span className="text-slate-400">Exit Check:</span>{" "}
              <span className={inspectedCandle.exit_satisfied ? "font-semibold text-rose-500" : "text-slate-500"}>
                {inspectedCandle.exit_satisfied ? "EXIT TRIGGERED" : "NO"}
              </span>{" "}
              — {inspectedCandle.exit_reason || "—"}
            </div>
          </div>
        ) : (
          <p className="text-xs text-slate-400">Move the chart crosshair over any candle to verify RSI, S/R levels &amp; entry/exit rules.</p>
        )}
      </div>

      {/* Summary Performance Statistics */}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
        {[
          ["Total Trades", s.total_trades],
          ["Win / Loss", `${s.winning_trades} / ${s.losing_trades}`],
          ["Win Rate", `${s.win_rate}%`],
          ["Total Points", s.total_points.toFixed(2)],
          ["Net P&L", `₹${s.net_pnl.toFixed(2)}`],
          ["Max Drawdown", `₹${s.max_drawdown.toFixed(2)}`],
          ["Streaks (W / L)", `${s.longest_winning_streak} / ${s.longest_losing_streak}`],
        ].map(([k, v]) => (
          <div
            key={String(k)}
            className="rounded-lg border border-slate-200 bg-white px-3 py-2 dark:border-slate-800 dark:bg-slate-900"
          >
            <div className="text-[11px] text-slate-500 dark:text-slate-400">{k}</div>
            <div className="font-mono text-sm font-bold text-slate-900 dark:text-slate-100">{v}</div>
          </div>
        ))}
      </div>

      {section.no_trade_reports.length > 0 && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs">
          <div className="mb-1 font-semibold text-amber-700 dark:text-amber-300">
            No-Trade Reports ({section.no_trade_reports.length})
          </div>
          <ul className="space-y-1 font-mono text-[11px] text-amber-800 dark:text-amber-200">
            {section.no_trade_reports.map((r, idx) => (
              <li key={idx}>
                [{r.option_type} {r.strike_price}] {r.message} — Reason: {r.reason}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Detailed Trade Results Table */}
      <div className="rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-3 py-2 dark:border-slate-800">
          <span className="text-xs font-bold">
            Automated Trade Results ({filteredTrades.length})
          </span>
          <div className="flex items-center gap-2 text-xs">
            <select
              value={filterType}
              onChange={(e) => setFilterType(e.target.value as any)}
              className="rounded border border-slate-300 bg-white px-2 py-1 dark:border-slate-700 dark:bg-slate-950"
            >
              <option value="ALL">All Types</option>
              <option value="CE">CE Only</option>
              <option value="PE">PE Only</option>
            </select>
            <select
              value={filterOutcome}
              onChange={(e) => setFilterOutcome(e.target.value as any)}
              className="rounded border border-slate-300 bg-white px-2 py-1 dark:border-slate-700 dark:bg-slate-950"
            >
              <option value="ALL">All Outcomes</option>
              <option value="WIN">Winning Trades</option>
              <option value="LOSS">Losing Trades</option>
            </select>
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-[11px] uppercase text-slate-500 dark:bg-slate-950 dark:text-slate-400">
              <tr>
                <th className="px-2.5 py-2">#</th>
                <th className="px-2.5 py-2">Instrument</th>
                <th className="px-2.5 py-2">Expiry</th>
                <th className="px-2.5 py-2">Entry Signal</th>
                <th className="px-2.5 py-2">Entry Fill</th>
                <th className="px-2.5 py-2">Entry Px</th>
                <th className="px-2.5 py-2">Entry RSI</th>
                <th className="px-2.5 py-2">Exit Signal</th>
                <th className="px-2.5 py-2">Exit Fill</th>
                <th className="px-2.5 py-2">Exit Px</th>
                <th className="px-2.5 py-2">Exit RSI</th>
                <th className="px-2.5 py-2">Pts</th>
                <th className="px-2.5 py-2">Qty</th>
                <th className="px-2.5 py-2">Net P&amp;L</th>
                <th className="px-2.5 py-2">Explanation</th>
                <th className="px-2.5 py-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {filteredTrades.length === 0 ? (
                <tr>
                  <td colSpan={16} className="px-4 py-5 text-center text-slate-400">
                    No trades match the current filter
                  </td>
                </tr>
              ) : (
                filteredTrades.map((t) => (
                  <tr key={t.trade_number} className="font-mono">
                    <td className="px-2.5 py-1.5">{t.trade_number}</td>
                    <td className="px-2.5 py-1.5 font-sans font-medium">{t.trading_symbol}</td>
                    <td className="px-2.5 py-1.5">{t.expiry}</td>
                    <td className="px-2.5 py-1.5" title={t.entry_signal_price == null ? "" : `Signal close ${t.entry_signal_price.toFixed(2)}`}>{t.entry_signal_timestamp ?? "—"}</td>
                    <td className="px-2.5 py-1.5">{t.entry_timestamp ?? "UNFILLED"}</td>
                    <td className="px-2.5 py-1.5">{t.entry_price != null ? t.entry_price.toFixed(2) : "—"}</td>
                    <td className="px-2.5 py-1.5">{t.entry_rsi.toFixed(2)}</td>
                    <td className="px-2.5 py-1.5" title={t.exit_signal_price == null ? "" : `Signal close ${t.exit_signal_price.toFixed(2)}`}>{t.exit_signal_timestamp ?? "—"}</td>
                    <td className="px-2.5 py-1.5">{t.unfilled_entry ? "N/A" : t.exit_timestamp ?? "OPEN / UNRESOLVED"}</td>
                    <td className="px-2.5 py-1.5">{t.exit_price != null ? t.exit_price.toFixed(2) : "—"}</td>
                    <td className="px-2.5 py-1.5">{t.exit_rsi != null ? t.exit_rsi.toFixed(2) : "—"}</td>
                    <td className="px-2.5 py-1.5">{t.points != null ? t.points.toFixed(2) : "—"}</td>
                    <td className="px-2.5 py-1.5">{t.quantity}</td>
                    <td
                      className={`px-2.5 py-1.5 font-semibold ${
                        (t.net_pnl ?? 0) >= 0 ? "text-emerald-500" : "text-rose-500"
                      }`}
                    >
                      {t.net_pnl != null ? t.net_pnl.toFixed(2) : "—"}
                    </td>
                    <td className="max-w-xs truncate px-2.5 py-1.5 font-sans" title={`${t.entry_explanation} | ${t.exit_explanation}`}>
                      {t.exit_explanation}
                    </td>
                    <td className="px-2.5 py-1.5 font-sans font-semibold">
                      {t.unfilled_entry ? "ENTRY UNFILLED" : t.unresolved ? "OPEN / NO EXIT" : "CLOSED"}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};

export const BacktestPage: React.FC<Props> = ({ theme }) => {
  const [dates, setDates] = useState<string[]>([]);
  const [coverage, setCoverage] = useState<any | null>(null);
  const [tradeDate, setTradeDate] = useState<string>("");
  const [rangeStartDate, setRangeStartDate] = useState<string>("");
  const [rangeEndDate, setRangeEndDate] = useState<string>("");
  const [rangeResults, setRangeResults] = useState<any | null>(null);
  const [expiries, setExpiries] = useState<any[]>([]);
  const [expiry, setExpiry] = useState<string>("");
  const [availableCe, setAvailableCe] = useState<number[]>([]);
  const [availablePe, setAvailablePe] = useState<number[]>([]);
  const [selectedCe, setSelectedCe] = useState<number[]>([]);
  const [selectedPe, setSelectedPe] = useState<number[]>([]);
  const [allStrikes, setAllStrikes] = useState<boolean>(false);
  const [strikeFilter, setStrikeFilter] = useState<string>("");
  const [timeframeMode, setTimeframeMode] = useState<"1m" | "5m" | "both">("both");
  const [syncCharts, setSyncCharts] = useState<boolean>(true);
  const [toggles, setToggles] = useState<IndicatorTogglesMap["backtest"]>(DEFAULT_BT_TOGGLES);
  const [fullToggles, setFullToggles] = useState<IndicatorTogglesMap | null>(null);
  const [readiness, setReadiness] = useState<any>(null);
  const [result, setResult] = useState<BacktestResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.getHistoricalCoverage().then(setCoverage).catch(() => {});
    api.getHistoricalDates().then((d) => {
      setDates(d);
      if (d.length > 0) {
        setTradeDate(d[0]);
        setRangeStartDate(d[d.length - 1]);
        setRangeEndDate(d[0]);
      }
    });
    api
      .getIndicatorSettings()
      .then((s) => {
        if (s?.toggles_json?.backtest) {
          setFullToggles(s.toggles_json);
          setToggles(s.toggles_json.backtest);
        }
      })
      .catch(() => {});
  }, []);

  const persistToggles = async (nextBt: IndicatorTogglesMap["backtest"]) => {
    setToggles(nextBt);
    const updated: IndicatorTogglesMap = {
      live: fullToggles?.live || DEFAULT_BT_TOGGLES,
      backtest: nextBt,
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
    if (!tradeDate) return;
    api.getHistoricalExpiries(tradeDate).then((exps) => {
      setExpiries(exps);
      if (exps.length > 0) setExpiry(exps[0].expiry);
      else setExpiry("");
    });
  }, [tradeDate]);

  useEffect(() => {
    if (!tradeDate || !expiry) return;
    api.getReadiness(tradeDate, expiry).then(setReadiness).catch(() => {});
    api.getHistoricalStrikes(tradeDate, expiry).then((s) => {
      setAvailableCe(s.ce_strikes);
      setAvailablePe(s.pe_strikes);
      const midCe = s.ce_strikes[Math.floor(s.ce_strikes.length / 2)];
      const midPe = s.pe_strikes[Math.floor(s.pe_strikes.length / 2)];
      setSelectedCe(midCe ? [midCe] : []);
      setSelectedPe(midPe ? [midPe] : []);
    });
  }, [tradeDate, expiry]);

  const toggleStrike = (list: number[], setList: React.Dispatch<React.SetStateAction<number[]>>, val: number) => {
    setList(list.includes(val) ? list.filter((x) => x !== val) : [...list, val]);
  };

  const handleRun = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.runBacktest({
        trade_date: tradeDate,
        expiry,
        ce_strikes: selectedCe,
        pe_strikes: selectedPe,
        all_strikes: allStrikes,
        timeframe_mode: timeframeMode,
      });
      setResult(res);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  const handleRunRange = async () => {
    setLoading(true);
    setError(null);
    setRangeResults(null);
    try {
      const res = await api.runBacktestRange({
        start_date: rangeStartDate,
        end_date: rangeEndDate,
        all_strikes: true,
        timeframe_mode: timeframeMode,
      });
      setRangeResults(res);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  const handleExportRangeCsv = () => {
    if (!rangeResults) return;
    const columns = [
      "run_id", "trade_date", "expiry", "timeframe", "trade_number",
      "instrument_key", "trading_symbol", "option_type", "strike_price", "quantity",
      "entry_signal_timestamp", "entry_signal_price", "entry_fill_timestamp", "entry_fill_price", "entry_rsi",
      "exit_signal_timestamp", "exit_signal_price", "exit_fill_timestamp", "exit_fill_price", "exit_rsi",
      "points", "gross_pnl", "charges", "net_pnl", "unresolved", "unfilled_entry",
      "entry_explanation", "exit_explanation",
    ];
    const rows: unknown[][] = [columns];
    for (const day of rangeResults.daily_results || []) {
      for (const timeframe of day.ordered_timeframes || []) {
        const section = day.sections?.[timeframe];
        for (const trade of section?.trades || []) {
          rows.push([
            day.run_id, day.trade_date, day.expiry, timeframe, trade.trade_number,
            trade.instrument_key, trade.trading_symbol, trade.option_type, trade.strike_price, trade.quantity,
            trade.entry_signal_timestamp, trade.entry_signal_price, trade.entry_timestamp, trade.entry_price, trade.entry_rsi,
            trade.exit_signal_timestamp, trade.exit_signal_price, trade.exit_timestamp, trade.exit_price, trade.exit_rsi,
            trade.points, trade.gross_pnl, trade.charges, trade.net_pnl, trade.unresolved, trade.unfilled_entry,
            trade.entry_explanation, trade.exit_explanation,
          ]);
        }
      }
    }
    const escapeCsv = (value: unknown) => `"${String(value ?? "").replace(/"/g, '""')}"`;
    const csv = rows.map((row) => row.map(escapeCsv).join(",")).join("\r\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `nifty_rsi_backtest_${rangeResults.start_date}_${rangeResults.end_date}_${timeframeMode}.csv`;
    anchor.click();
    URL.revokeObjectURL(url);
  };

  const loadRangeDayCharts = async (day: any) => {
    setLoading(true);
    setError(null);
    try {
      const full = await api.runBacktest({
        trade_date: day.trade_date,
        expiry: day.expiry,
        ce_strikes: [],
        pe_strikes: [],
        all_strikes: true,
        timeframe_mode: timeframeMode,
      });
      setTradeDate(day.trade_date);
      setExpiry(day.expiry);
      setAllStrikes(true);
      setResult(full);
      setRangeResults(null);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  const handleExportCsv = async () => {
    try {
      const csv = await api.exportBacktestCsv({
        trade_date: tradeDate,
        expiry,
        ce_strikes: selectedCe,
        pe_strikes: selectedPe,
        all_strikes: allStrikes,
        timeframe_mode: timeframeMode,
      });
      const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `nifty_rsi_backtest_${tradeDate}_${timeframeMode}.csv`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e: any) {
      setError(e.message);
    }
  };

  const filteredCe = availableCe.filter((s) => String(s).includes(strikeFilter));
  const filteredPe = availablePe.filter((s) => String(s).includes(strikeFilter));

  return (
    <div className="space-y-4">
      {coverage && (
        <div className="grid grid-cols-2 gap-3 rounded-xl border border-slate-200 bg-white p-3 text-xs shadow-sm sm:grid-cols-4 dark:border-slate-800 dark:bg-slate-900">
          <div><div className="text-slate-500">Imported trading days</div><div className="font-mono text-lg font-bold">{coverage.trading_days}</div></div>
          <div><div className="text-slate-500">1-minute candles</div><div className="font-mono text-lg font-bold">{Number(coverage.total_1m_candles || 0).toLocaleString("en-IN")}</div></div>
          <div><div className="text-slate-500">First available date</div><div className="font-mono font-semibold">{coverage.first_date || "—"}</div></div>
          <div><div className="text-slate-500">Last available date</div><div className="font-mono font-semibold">{coverage.last_date || "—"}</div></div>
        </div>
      )}
      <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-end gap-3">
          <div>
            <label className="mb-1 block text-[11px] font-semibold uppercase text-slate-500">
              Trading Date
            </label>
            <select
              value={tradeDate}
              onChange={(e) => setTradeDate(e.target.value)}
              className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-950"
            >
              {dates.length === 0 && <option value="">No imported dates</option>}
              {dates.map((d) => (
                <option key={d} value={d}>
                  {d}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-semibold uppercase text-slate-500">
              Historical Expiry
            </label>
            <select
              value={expiry}
              onChange={(e) => setExpiry(e.target.value)}
              className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-950"
            >
              {expiries.length === 0 && <option value="">No mapped expiry</option>}
              {expiries.map((ex) => (
                <option key={ex.expiry} value={ex.expiry}>
                  {ex.expiry} ({ex.expiry_role})
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-semibold uppercase text-slate-500">
              Timeframe
            </label>
            <div className="flex rounded-md bg-slate-100 p-0.5 dark:bg-slate-800">
              {(["1m", "5m", "both"] as const).map((tf) => (
                <button
                  key={tf}
                  onClick={() => setTimeframeMode(tf)}
                  className={`rounded px-3 py-1 text-xs font-semibold ${
                    timeframeMode === tf ? "bg-sky-600 text-white" : "text-slate-600 dark:text-slate-300"
                  }`}
                >
                  {tf === "1m" ? "1 Minute" : tf === "5m" ? "5 Minutes" : "Both (1m + 5m)"}
                </button>
              ))}
            </div>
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
            className="rounded border border-emerald-500/40 px-2.5 py-1.5 text-[11px] font-semibold text-emerald-500"
          >
            All ChartPrime: {toggles.nifty.chartprime && toggles.ce.chartprime && toggles.pe.chartprime ? "ON" : "MIX/OFF"}
          </button>
          <button
            onClick={() => applyToAll("luxalgo", !(toggles.nifty.luxalgo && toggles.ce.luxalgo && toggles.pe.luxalgo))}
            className="rounded border border-blue-500/40 px-2.5 py-1.5 text-[11px] font-semibold text-blue-400"
          >
            All LuxAlgo: {toggles.nifty.luxalgo && toggles.ce.luxalgo && toggles.pe.luxalgo ? "ON" : "MIX/OFF"}
          </button>

          <label className="flex items-center gap-1.5 text-xs font-medium">
            <input
              type="checkbox"
              checked={allStrikes}
              onChange={(e) => setAllStrikes(e.target.checked)}
            />
            All Available Strikes
          </label>

          <div className="ml-auto flex gap-2">
            <button
              onClick={handleRun}
              disabled={loading || !tradeDate || !expiry}
              className="rounded bg-sky-600 px-4 py-1.5 text-xs font-bold text-white hover:bg-sky-700 disabled:opacity-40"
            >
              {loading ? "Running..." : "Run Backtest"}
            </button>
            <button
              onClick={handleExportCsv}
              disabled={!tradeDate || !expiry}
              className="rounded border border-slate-300 px-3 py-1.5 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            >
              Export CSV
            </button>
          </div>
        </div>

        <div className="flex flex-wrap items-end gap-3 border-t border-slate-200 pt-3 dark:border-slate-800">
          <div>
            <label className="mb-1 block text-[11px] font-semibold uppercase text-slate-500">Backtest From</label>
            <input type="date" value={rangeStartDate} min={dates[dates.length - 1] || undefined} max={rangeEndDate || undefined}
              onChange={(e) => setRangeStartDate(e.target.value)}
              className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-950" />
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-semibold uppercase text-slate-500">Backtest To</label>
            <input type="date" value={rangeEndDate} min={rangeStartDate || undefined} max={dates[0] || undefined}
              onChange={(e) => setRangeEndDate(e.target.value)}
              className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-950" />
          </div>
          <button onClick={handleRunRange} disabled={loading || !rangeStartDate || !rangeEndDate || rangeStartDate > rangeEndDate}
            className="rounded bg-violet-600 px-4 py-1.5 text-xs font-bold text-white hover:bg-violet-700 disabled:opacity-40">
            {loading ? "Running..." : "Run All Trading Days"}
          </button>
          <span className="text-[11px] text-slate-500">Automatically resolves each day's historical expiry and tests all available CE/PE strikes.</span>
        </div>

        {!allStrikes && (
          <div className="grid grid-cols-1 gap-3 border-t border-slate-200 pt-3 md:grid-cols-2 dark:border-slate-800">
            <div>
              <div className="mb-1 flex items-center justify-between text-xs">
                <span className="font-semibold text-emerald-600 dark:text-emerald-400">
                  CE Strikes ({selectedCe.length} selected)
                </span>
                <input
                  type="text"
                  placeholder="Search strike..."
                  value={strikeFilter}
                  onChange={(e) => setStrikeFilter(e.target.value)}
                  className="rounded border border-slate-300 bg-white px-2 py-0.5 text-xs dark:border-slate-700 dark:bg-slate-950"
                />
              </div>
              <div className="flex max-h-20 flex-wrap gap-1 overflow-y-auto">
                {filteredCe.map((s) => (
                  <button
                    key={s}
                    onClick={() => toggleStrike(selectedCe, setSelectedCe, s)}
                    className={`rounded px-2 py-0.5 font-mono text-[11px] ${
                      selectedCe.includes(s)
                        ? "bg-emerald-600 text-white"
                        : "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300"
                    }`}
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <div className="mb-1 text-xs font-semibold text-rose-600 dark:text-rose-400">
                PE Strikes ({selectedPe.length} selected)
              </div>
              <div className="flex max-h-20 flex-wrap gap-1 overflow-y-auto">
                {filteredPe.map((s) => (
                  <button
                    key={s}
                    onClick={() => toggleStrike(selectedPe, setSelectedPe, s)}
                    className={`rounded px-2 py-0.5 font-mono text-[11px] ${
                      selectedPe.includes(s)
                        ? "bg-rose-600 text-white"
                        : "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300"
                    }`}
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}

        {readiness && (
          <div className="flex flex-wrap items-center gap-3 border-t border-slate-200 pt-2.5 text-[11px] dark:border-slate-800">
            <span className="font-semibold text-slate-500">Data Readiness:</span>
            {[
              ["1m Validation", readiness.one_m_data_validation],
              ["5m Aggregation", readiness.five_m_aggregation_validation],
              ["RSI Readiness", readiness.rsi_readiness],
              ["Expiry Mapping", readiness.historical_expiry_mapping],
              ["Contracts", readiness.contract_availability],
            ].map(([label, status]) => (
              <span
                key={String(label)}
                className={`rounded px-2 py-0.5 font-mono font-semibold ${
                  status === "PASS"
                    ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                    : "bg-rose-500/15 text-rose-600 dark:text-rose-400"
                }`}
              >
                {label}: {status}
              </span>
            ))}
          </div>
        )}
      </div>

      {error && (
        <div className="rounded border border-rose-500/40 bg-rose-500/10 px-4 py-2 text-xs text-rose-500">
          {error}
        </div>
      )}

      {rangeResults && (
        <div className="space-y-4 rounded-xl border border-violet-500/30 bg-white p-4 shadow-sm dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-bold">Multi-Day Backtest Results</h2>
              <p className="text-xs text-slate-500">{rangeResults.start_date} to {rangeResults.end_date} · {rangeResults.completed_trading_days} of {rangeResults.requested_trading_days} trading days processed</p>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <button onClick={handleExportRangeCsv} className="rounded border border-slate-300 px-3 py-1.5 text-xs font-semibold dark:border-slate-700">
                Export All Days CSV
              </button>
              <div className="flex flex-wrap gap-3 text-xs font-mono">
                {Object.entries(rangeResults.summary || {}).map(([tf, stats]: [string, any]) => (
                <span key={tf} className="rounded bg-slate-100 px-2 py-1 dark:bg-slate-800">
                  {tf}: {stats.trades} closed · {stats.win_rate.toFixed(1)}% win · PF {stats.profit_factor == null ? "—" : stats.profit_factor.toFixed(2)} · Max DD ₹{Number(stats.max_drawdown).toFixed(2)} · {stats.unresolved_trades || 0} unresolved · Net ₹{Number(stats.net_pnl).toFixed(2)}
                </span>
                ))}
              </div>
            </div>
          </div>
          {rangeResults.skipped_dates?.length > 0 && (
            <details className="text-xs">
              <summary className="cursor-pointer font-semibold text-amber-600">Skipped dates ({rangeResults.skipped_dates.length})</summary>
              <ul className="mt-2 space-y-1">{rangeResults.skipped_dates.map((item: any) => <li key={item.trade_date}>{item.trade_date}: {item.reason}</li>)}</ul>
            </details>
          )}
          {rangeResults.daily_results.map((day: any) => (
            <div key={day.trade_date} className="space-y-3 border-t border-slate-200 pt-3 dark:border-slate-800">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-bold">{day.trade_date} · Expiry {day.expiry}</h3>
                  <p className="text-[11px] text-slate-500">{day.ordered_timeframes.join(" / ")} · compact trade report</p>
                </div>
                <button onClick={() => loadRangeDayCharts(day)} disabled={loading}
                  className="rounded bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-40">
                  Load charts for this day
                </button>
              </div>
              {day.ordered_timeframes.map((tf: string) => {
                const section = day.sections[tf];
                if (!section) return null;
                return (
                  <details key={tf} className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
                    <summary className="cursor-pointer text-xs font-semibold">{tf} · {section.summary.total_trades} closed · {section.summary.unresolved_trades} unresolved · Net ₹{Number(section.summary.net_pnl).toFixed(2)}</summary>
                    <div className="mt-2 overflow-x-auto">
                      <table className="min-w-full text-left text-[11px]">
                        <thead><tr className="border-b border-slate-200 text-slate-500 dark:border-slate-700">
                          <th className="p-2">#</th><th className="p-2">Leg</th><th className="p-2">Entry signal</th><th className="p-2">Entry fill</th><th className="p-2">Entry price</th><th className="p-2">Exit signal</th><th className="p-2">Exit fill</th><th className="p-2">Exit price</th><th className="p-2">Quantity</th><th className="p-2">Net P&amp;L</th><th className="p-2">Status</th>
                        </tr></thead>
                        <tbody>{section.trades.map((trade: any, index: number) => (
                          <tr key={`${tf}-${trade.trade_number ?? index}-${trade.instrument_key}`} className="border-b border-slate-100 dark:border-slate-800">
                            <td className="p-2">{trade.trade_number ?? index + 1}</td>
                            <td className="p-2">{trade.strike_price} {trade.option_type}</td>
                            <td className="p-2 font-mono">{trade.entry_signal_timestamp || "—"}</td>
                            <td className="p-2 font-mono">{trade.entry_timestamp || "Unfilled"}</td>
                            <td className="p-2">{trade.entry_price == null ? "—" : Number(trade.entry_price).toFixed(2)}</td>
                            <td className="p-2 font-mono">{trade.exit_signal_timestamp || "—"}</td>
                            <td className="p-2 font-mono">{trade.exit_timestamp || "—"}</td>
                            <td className="p-2">{trade.exit_price == null ? "—" : Number(trade.exit_price).toFixed(2)}</td>
                            <td className="p-2">{trade.quantity}</td>
                            <td className="p-2">{trade.net_pnl == null ? "—" : `₹${Number(trade.net_pnl).toFixed(2)}`}</td>
                            <td className="p-2">{trade.unfilled_entry ? "ENTRY UNFILLED" : trade.unresolved ? "OPEN / NO EXIT" : "CLOSED"}</td>
                          </tr>
                        ))}</tbody>
                      </table>
                    </div>
                  </details>
                );
              })}
            </div>
          ))}
        </div>
      )}

      {result && (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center gap-4 rounded-lg border border-slate-200 bg-white px-4 py-2 font-mono text-xs dark:border-slate-800 dark:bg-slate-900">
            <span>Run ID: {result.run_id}</span>
            <span>Strategy: {result.strategy_version}</span>
            <span>Source Version: {result.source_data_version}</span>
            <span>Date: {result.trade_date}</span>
            <span>Expiry: {result.expiry}</span>
          </div>

          {result.ordered_timeframes.map((tf) => {
            const sec = result.sections[tf];
            if (!sec) return null;
            return (
              <SectionView
                key={tf}
                section={sec}
                label={
                  tf === "1m"
                    ? "Section A: One-Minute Backtest (Source 1m Data)"
                    : "Section B: Five-Minute Backtest (Auto-Generated from 1m Data)"
                }
                theme={theme}
                syncCharts={syncCharts}
                toggles={toggles}
                onChangeToggles={persistToggles}
              />
            );
          })}
        </div>
      )}
    </div>
  );
};
