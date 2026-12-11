import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ColorType,
  CrosshairMode,
  createChart,
  type IChartApi,
  type ISeriesApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import type { CandlePoint, ChartOverlays, ThemeMode } from "../types";
import type { ChartSyncHub } from "./ChartSyncContext";

interface Props {
  chartId: string;
  title: string;
  subtitle?: string;
  badges?: { label: string; value: string; tone?: "default" | "green" | "red" | "amber" }[];
  candles: CandlePoint[];
  overlays?: ChartOverlays;
  showChartPrime?: boolean;
  showLuxAlgo?: boolean;
  onToggleChartPrime?: (next: boolean) => void;
  onToggleLuxAlgo?: (next: boolean) => void;
  theme: ThemeMode;
  syncHub?: ChartSyncHub;
  onInspectCandle?: (candle: CandlePoint | null) => void;
  noTradeMessage?: string | null;
}

function formatIstTime(epochSec: number): string {
  const dt = new Date(epochSec * 1000);
  return dt.toLocaleTimeString("en-IN", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export const CandleRsiChartPanel: React.FC<Props> = ({
  chartId,
  title,
  subtitle,
  badges = [],
  candles,
  overlays,
  showChartPrime = false,
  showLuxAlgo = false,
  onToggleChartPrime,
  onToggleLuxAlgo,
  theme,
  syncHub,
  onInspectCandle,
  noTradeMessage,
}) => {
  const candleContainerRef = useRef<HTMLDivElement | null>(null);
  const boxCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const rsiContainerRef = useRef<HTMLDivElement | null>(null);
  const candleChartRef = useRef<IChartApi | null>(null);
  const rsiChartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const rsiSeriesRef = useRef<ISeriesApi<"Line"> | null>(null);
  const luxSeriesRef = useRef<ISeriesApi<"Line">[]>([]);
  const internalSyncLock = useRef(false);
  const onInspectCandleRef = useRef<Props["onInspectCandle"]>(onInspectCandle);

  useEffect(() => {
    onInspectCandleRef.current = onInspectCandle;
  }, [onInspectCandle]);

  const [hovered, setHovered] = useState<CandlePoint | null>(null);

  const candleByEpoch = useMemo(() => {
    const map = new Map<number, CandlePoint>();
    for (const c of candles) {
      map.set(c.epoch_sec, c);
    }
    return map;
  }, [candles]);

  const candleByEpochRef = useRef(candleByEpoch);
  useEffect(() => {
    candleByEpochRef.current = candleByEpoch;
  }, [candleByEpoch]);

  const latestCandle = candles.length > 0 ? candles[candles.length - 1] : null;
  const activeDisplay = hovered ?? latestCandle;

  const drawChartPrimeBoxes = useCallback(() => {
    const canvas = boxCanvasRef.current;
    const chart = candleChartRef.current;
    const series = candleSeriesRef.current;
    if (!canvas || !chart || !series) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    if (!showChartPrime || !overlays?.chartprime?.boxes?.length) return;

    const ts = chart.timeScale();
    for (const box of overlays.chartprime.boxes) {
      const x1 = ts.timeToCoordinate(box.pivot_epoch as UTCTimestamp);
      const x2 = ts.timeToCoordinate(box.right_epoch as UTCTimestamp);
      const y1 = series.priceToCoordinate(box.top);
      const y2 = series.priceToCoordinate(box.bottom);
      if (x1 === null || x2 === null || y1 === null || y2 === null) continue;

      const left = Math.min(x1, x2);
      const width = Math.max(8, Math.abs(x2 - x1));
      const top = Math.min(y1, y2);
      const height = Math.max(4, Math.abs(y2 - y1));

      ctx.save();
      ctx.fillStyle = box.bgcolor || "rgba(34,197,94,0.25)";
      ctx.fillRect(left, top, width, height);

      ctx.strokeStyle = box.border_color || "#22c55e";
      ctx.lineWidth = 1;
      ctx.setLineDash(box.border_style === "dashed" ? [4, 3] : []);
      ctx.strokeRect(left, top, width, height);

      if (box.text && width > 42) {
        ctx.fillStyle = theme === "dark" ? "#e2e8f0" : "#1e293b";
        ctx.font = "10px monospace";
        ctx.fillText(box.text, left + 4, top + Math.min(12, Math.max(10, height - 3)));
      }
      ctx.restore();
    }
  }, [showChartPrime, overlays, theme]);
  const drawChartPrimeBoxesRef = useRef(drawChartPrimeBoxes);

  useEffect(() => {
    drawChartPrimeBoxesRef.current = drawChartPrimeBoxes;
  }, [drawChartPrimeBoxes]);

  useEffect(() => {
    const cEl = candleContainerRef.current;
    const rEl = rsiContainerRef.current;
    const canvas = boxCanvasRef.current;
    if (!cEl || !rEl) return;

    const isDark = theme === "dark";
    const bg = isDark ? "#0f172a" : "#ffffff";
    const text = isDark ? "#cbd5e1" : "#334155";
    const grid = isDark ? "#1e293b" : "#e2e8f0";
    const border = isDark ? "#334155" : "#cbd5e1";

    const commonOpts = {
      layout: {
        background: { type: ColorType.Solid, color: bg },
        textColor: text,
        fontSize: 11,
      },
      grid: {
        vertLines: { color: grid },
        horzLines: { color: grid },
      },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: border },
      timeScale: {
        borderColor: border,
        timeVisible: true,
        secondsVisible: false,
        tickMarkFormatter: (time: Time) => formatIstTime(Number(time)),
      },
      localization: {
        timeFormatter: (time: Time) => formatIstTime(Number(time)),
      },
      handleScroll: true,
      handleScale: true,
    };

    const candleChart = createChart(cEl, {
      ...commonOpts,
      width: cEl.clientWidth,
      height: 240,
    });
    if (canvas) {
      canvas.width = cEl.clientWidth;
      canvas.height = 240;
    }

    const rsiChart = createChart(rEl, {
      ...commonOpts,
      width: rEl.clientWidth,
      height: 125,
    });

    const candleSeries = candleChart.addCandlestickSeries({
      upColor: "#16a34a",
      downColor: "#dc2626",
      borderUpColor: "#16a34a",
      borderDownColor: "#dc2626",
      wickUpColor: "#22c55e",
      wickDownColor: "#ef4444",
    });

    const rsiSeries = rsiChart.addLineSeries({
      color: "#38bdf8",
      lineWidth: 2,
      priceFormat: { type: "price", precision: 2, minMove: 0.01 },
      autoscaleInfoProvider: () => ({
        priceRange: { minValue: 0, maxValue: 100 },
      }),
    });

    rsiSeries.createPriceLine({
      price: 30,
      color: "#22c55e",
      lineWidth: 1,
      lineStyle: 2,
      axisLabelVisible: true,
      title: "30",
    });
    rsiSeries.createPriceLine({
      price: 60,
      color: "#ef4444",
      lineWidth: 1,
      lineStyle: 2,
      axisLabelVisible: true,
      title: "60",
    });

    candleChartRef.current = candleChart;
    rsiChartRef.current = rsiChart;
    candleSeriesRef.current = candleSeries;
    rsiSeriesRef.current = rsiSeries;
    luxSeriesRef.current = [];

    if (syncHub) {
      syncHub.register({
        id: chartId,
        candleChart,
        rsiChart,
        candleSeries,
        rsiSeries,
        getCloseAtTime: (t: number) => candleByEpochRef.current.get(t)?.close,
        getRsiAtTime: (t: number) => candleByEpochRef.current.get(t)?.rsi ?? undefined,
      });
    }

    const syncLocalAndHub = (source: "candle" | "rsi", range: { from: Time; to: Time } | null) => {
      if (!range || internalSyncLock.current) return;
      internalSyncLock.current = true;
      try {
        if (source === "candle") {
          rsiChart.timeScale().setVisibleRange(range);
        } else {
          candleChart.timeScale().setVisibleRange(range);
        }
      } catch {
        // Safe guard
      } finally {
        internalSyncLock.current = false;
      }
      drawChartPrimeBoxes();
      syncHub?.broadcastTimeRange(chartId, range);
    };

    candleChart.timeScale().subscribeVisibleTimeRangeChange((r) => syncLocalAndHub("candle", r));
    rsiChart.timeScale().subscribeVisibleTimeRangeChange((r) => syncLocalAndHub("rsi", r));

    const handleCrosshair = (time: Time | undefined) => {
      if (time === undefined) {
        setHovered(null);
        onInspectCandleRef.current?.(null);
        syncHub?.broadcastCrosshair(chartId, undefined);
        return;
      }
      const c = candleByEpochRef.current.get(Number(time)) || null;
      setHovered(c);
      onInspectCandleRef.current?.(c);
      syncHub?.broadcastCrosshair(chartId, time);
    };

    candleChart.subscribeCrosshairMove((param) => handleCrosshair(param.time));
    rsiChart.subscribeCrosshairMove((param) => handleCrosshair(param.time));

    const ro = new ResizeObserver(() => {
      if (cEl) {
        candleChart.applyOptions({ width: cEl.clientWidth });
        if (canvas) {
          canvas.width = cEl.clientWidth;
          canvas.height = 240;
          drawChartPrimeBoxesRef.current();
        }
      }
      if (rEl) rsiChart.applyOptions({ width: rEl.clientWidth });
    });
    ro.observe(cEl);
    ro.observe(rEl);

    return () => {
      ro.disconnect();
      syncHub?.unregister(chartId);
      candleChart.remove();
      rsiChart.remove();
    };
  }, [chartId, theme, syncHub]);

  // Update candles, RSI, LuxAlgo segments, ChartPrime boxes, and combined markers
  useEffect(() => {
    const chart = candleChartRef.current;
    const cs = candleSeriesRef.current;
    const rs = rsiSeriesRef.current;
    if (!chart || !cs || !rs) return;

    // Lightweight Charts requires strictly ascending, unique time values.
    // Keep the last record for any duplicate epoch and sort defensively.
    const orderedCandles = Array.from(
      new Map([...candles].sort((a, b) => a.epoch_sec - b.epoch_sec).map((c) => [c.epoch_sec, c])).values()
    );
    const candleData = orderedCandles.map((c) => ({
      time: c.epoch_sec as UTCTimestamp,
      open: c.open,
      high: c.high,
      low: c.low,
      close: c.close,
    }));
    const rsiData = orderedCandles
      .filter((c) => c.rsi !== null && c.rsi !== undefined)
      .map((c) => ({
        time: c.epoch_sec as UTCTimestamp,
        value: c.rsi as number,
      }));

    // Remove previous LuxAlgo line series cleanly
    for (const s of luxSeriesRef.current) {
      try {
        chart.removeSeries(s);
      } catch {
        // Ignore
      }
    }
    luxSeriesRef.current = [];

    if (showLuxAlgo && overlays?.luxalgo) {
      for (const seg of overlays.luxalgo.resistance_segments || []) {
        if (seg.length === 0) continue;
        const ls = chart.addLineSeries({
          color: "#FF0000",
          lineWidth: 3,
          lastValueVisible: false,
          priceLineVisible: false,
        });
        ls.setData(seg.map((pt) => ({ time: pt.epoch_sec as UTCTimestamp, value: pt.value })));
        luxSeriesRef.current.push(ls);
      }
      for (const seg of overlays.luxalgo.support_segments || []) {
        if (seg.length === 0) continue;
        const ls = chart.addLineSeries({
          color: "#233dee",
          lineWidth: 3,
          lastValueVisible: false,
          priceLineVisible: false,
        });
        ls.setData(seg.map((pt) => ({ time: pt.epoch_sec as UTCTimestamp, value: pt.value })));
        luxSeriesRef.current.push(ls);
      }
    }

    const markers: SeriesMarker<Time>[] = orderedCandles
      .filter((c) => c.marker === "ENTRY" || c.marker === "EXIT")
      .map((c) =>
        c.marker === "ENTRY"
          ? {
              time: c.epoch_sec as UTCTimestamp,
              position: "belowBar",
              color: "#16a34a",
              shape: "arrowUp",
              text: `BUY @ ${(c.execution_price ?? c.open).toFixed(1)}`,
            }
          : {
              time: c.epoch_sec as UTCTimestamp,
              position: "aboveBar",
              color: "#dc2626",
              shape: "arrowDown",
              text: `EXIT @ ${(c.execution_price ?? c.open).toFixed(1)}`,
            }
      );

    if (showChartPrime && overlays?.chartprime?.markers) {
      for (const m of overlays.chartprime.markers) {
        markers.push({
          time: m.epoch_sec as UTCTimestamp,
          position: m.position,
          color: m.color,
          shape: m.shape,
          text: m.text,
        });
      }
    }
    if (showLuxAlgo && overlays?.luxalgo?.markers) {
      for (const m of overlays.luxalgo.markers) {
        markers.push({
          time: m.epoch_sec as UTCTimestamp,
          position: m.position,
          color: m.color,
          shape: m.shape,
          text: m.text,
        });
      }
    }
    markers.sort((a, b) => Number(a.time) - Number(b.time));

    cs.setData(candleData);
    cs.setMarkers(markers);
    rs.setData(rsiData);

    if (orderedCandles.length > 0) {
      chart.timeScale().fitContent();
      rsiChartRef.current?.timeScale().fitContent();
    }
    requestAnimationFrame(drawChartPrimeBoxes);
  }, [candles, overlays, showChartPrime, showLuxAlgo, drawChartPrimeBoxes]);

  return (
    <div className="rounded-lg border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div className="border-b border-slate-200 px-3 py-2 dark:border-slate-800">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{title}</h3>
            {subtitle && (
              <p className="font-mono text-[11px] text-slate-500 dark:text-slate-400">{subtitle}</p>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {onToggleChartPrime && (
              <button
                onClick={() => onToggleChartPrime(!showChartPrime)}
                className={`rounded px-2 py-0.5 font-mono text-[10px] font-semibold ${
                  showChartPrime
                    ? "bg-emerald-500/20 text-emerald-500 ring-1 ring-emerald-500/40"
                    : "bg-slate-100 text-slate-400 dark:bg-slate-800"
                }`}
              >
                ChartPrime: {showChartPrime ? "ON" : "OFF"}
              </button>
            )}
            {onToggleLuxAlgo && (
              <button
                onClick={() => onToggleLuxAlgo(!showLuxAlgo)}
                className={`rounded px-2 py-0.5 font-mono text-[10px] font-semibold ${
                  showLuxAlgo
                    ? "bg-blue-500/20 text-blue-400 ring-1 ring-blue-500/40"
                    : "bg-slate-100 text-slate-400 dark:bg-slate-800"
                }`}
              >
                LuxAlgo: {showLuxAlgo ? "ON" : "OFF"}
              </button>
            )}
            {badges.map((b, i) => (
              <span
                key={i}
                className={`rounded px-1.5 py-0.5 font-mono text-[11px] ${
                  b.tone === "green"
                    ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                    : b.tone === "red"
                      ? "bg-rose-500/15 text-rose-600 dark:text-rose-400"
                      : b.tone === "amber"
                        ? "bg-amber-500/15 text-amber-600 dark:text-amber-400"
                        : "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300"
                }`}
              >
                {b.label}: {b.value}
              </span>
            ))}
          </div>
        </div>

        {/* OHLC + RSI Readout */}
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 font-mono text-[11px] text-slate-600 dark:text-slate-300">
          {activeDisplay ? (
            <>
              <span>{formatIstTime(activeDisplay.epoch_sec)}</span>
              <span>O:{activeDisplay.open.toFixed(2)}</span>
              <span>H:{activeDisplay.high.toFixed(2)}</span>
              <span>L:{activeDisplay.low.toFixed(2)}</span>
              <span>C:{activeDisplay.close.toFixed(2)}</span>
              <span className="font-semibold text-sky-600 dark:text-sky-400">
                RSI(14): {activeDisplay.rsi != null ? activeDisplay.rsi.toFixed(2) : "Warmup"}
              </span>
              {activeDisplay.is_complete === false && (
                <span className="rounded bg-amber-500/20 px-1 text-amber-600 dark:text-amber-400">
                  INCOMPLETE 5m
                </span>
              )}
            </>
          ) : (
            <span className="text-slate-400">No candles loaded</span>
          )}
        </div>
      </div>

      {/* Candlestick Panel + ChartPrime Canvas Box Overlay */}
      <div className="relative w-full">
        <div ref={candleContainerRef} className="h-[240px] w-full min-w-0" />
        <canvas
          ref={boxCanvasRef}
          className="pointer-events-none absolute left-0 top-0 z-10 h-[240px] w-full"
        />
        {candles.length === 0 && (
          <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center text-xs text-slate-400">
            No candle data available for this selection
          </div>
        )}
      </div>

      {/* RSI Panel directly underneath */}
      <div className="border-t border-slate-200 dark:border-slate-800">
        <div className="flex items-center justify-between bg-slate-50 px-2.5 py-0.5 text-[10px] font-medium text-slate-500 dark:bg-slate-950/60 dark:text-slate-400">
          <span>RSI (14, Wilder RMA)</span>
          <span>Thresholds: 30 (Entry) / 60 (Exit &amp; Block)</span>
        </div>
        <div ref={rsiContainerRef} className="h-[125px] w-full min-w-0" />
      </div>

      {noTradeMessage && (
        <div className="border-t border-amber-500/30 bg-amber-500/10 px-3 py-1.5 text-xs text-amber-700 dark:text-amber-300">
          {noTradeMessage}
        </div>
      )}
    </div>
  );
};
