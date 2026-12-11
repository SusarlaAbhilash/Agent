import type { IChartApi, ISeriesApi, Time } from "lightweight-charts";

export interface SyncParticipant {
  id: string;
  candleChart: IChartApi;
  rsiChart: IChartApi;
  candleSeries: ISeriesApi<"Candlestick">;
  rsiSeries: ISeriesApi<"Line">;
  getCloseAtTime: (t: number) => number | undefined;
  getRsiAtTime: (t: number) => number | undefined;
}

/**
 * Timestamp-based chart synchronization coordinator (Section 14).
 * Uses Unix epoch timestamps (Time) rather than candle-array indices,
 * prevents infinite feedback loops, and keeps independent price scales.
 */
export class ChartSyncHub {
  private participants = new Map<string, SyncParticipant>();
  private isSyncing = false;
  public syncEnabled = true;

  register(p: SyncParticipant): void {
    this.participants.set(p.id, p);
  }

  unregister(id: string): void {
    this.participants.delete(id);
  }

  broadcastTimeRange(sourceId: string, range: { from: Time; to: Time } | null): void {
    if (!this.syncEnabled || !range || this.isSyncing) return;
    this.isSyncing = true;
    try {
      for (const [id, p] of this.participants.entries()) {
        if (id === sourceId) continue;
        try {
          p.candleChart.timeScale().setVisibleRange(range);
          p.rsiChart.timeScale().setVisibleRange(range);
        } catch {
          // Safe guard if target series lacks candles in the requested range
        }
      }
    } finally {
      this.isSyncing = false;
    }
  }

  broadcastCrosshair(sourceId: string, time: Time | undefined): void {
    if (!this.syncEnabled || this.isSyncing) return;
    this.isSyncing = true;
    try {
      for (const [id, p] of this.participants.entries()) {
        if (id === sourceId) continue;
        try {
          if (time === undefined) {
            p.candleChart.clearCrosshairPosition();
            p.rsiChart.clearCrosshairPosition();
          } else {
            const tNum = Number(time);
            const cPrice = p.getCloseAtTime(tNum);
            const rVal = p.getRsiAtTime(tNum);
            if (cPrice !== undefined) {
              p.candleChart.setCrosshairPosition(cPrice, time, p.candleSeries);
            }
            if (rVal !== undefined) {
              p.rsiChart.setCrosshairPosition(rVal, time, p.rsiSeries);
            }
          }
        } catch {
          // Ignore crosshair position errors when timestamp missing on target instrument
        }
      }
    } finally {
      this.isSyncing = false;
    }
  }
}
