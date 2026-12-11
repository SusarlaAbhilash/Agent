import React, { useEffect, useState } from "react";
import { api } from "../api";

interface Props {
  compact?: boolean;
}

export const PositionsPanel: React.FC<Props> = ({ compact = false }) => {
  const [tab, setTab] = useState<"open" | "closed">("open");
  const [openPositions, setOpenPositions] = useState<any[]>([]);
  const [closedPositions, setClosedPositions] = useState<any[]>([]);
  const [reconcileMsg, setReconcileMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadData = async () => {
    try {
      const [op, cl] = await Promise.all([api.getOpenPositions(), api.getClosedPositions()]);
      setOpenPositions(op);
      setClosedPositions(cl);
    } catch (e: any) {
      setError(e.message);
    }
  };

  useEffect(() => {
    loadData();
    const id = setInterval(loadData, 4000);
    return () => clearInterval(id);
  }, []);

  const handleManualClose = async (tradeId: string) => {
    try {
      await api.closePosition(tradeId);
      await loadData();
    } catch (e: any) {
      setError(e.message);
    }
  };

  const handleReconcile = async () => {
    try {
      const res = await api.reconcilePositions();
      setReconcileMsg(
        `Reconciliation: ${res.status} (DB=${res.db_open_count}, Broker=${res.broker_open_count})`
      );
    } catch (e: any) {
      setError(e.message);
    }
  };

  return (
    <div className="rounded-lg border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-2.5 dark:border-slate-800">
        <div className="flex items-center gap-2">
          <button
            onClick={() => setTab("open")}
            className={`rounded-md px-3 py-1 text-xs font-semibold ${
              tab === "open"
                ? "bg-sky-600 text-white"
                : "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300"
            }`}
          >
            Open Positions ({openPositions.length})
          </button>
          <button
            onClick={() => setTab("closed")}
            className={`rounded-md px-3 py-1 text-xs font-semibold ${
              tab === "closed"
                ? "bg-sky-600 text-white"
                : "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300"
            }`}
          >
            Closed Positions ({closedPositions.length})
          </button>
        </div>

        <div className="flex items-center gap-2">
          {reconcileMsg && (
            <span className="font-mono text-xs text-emerald-600 dark:text-emerald-400">
              {reconcileMsg}
            </span>
          )}
          <button
            onClick={handleReconcile}
            className="rounded border border-slate-300 px-2.5 py-1 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            Reconcile Broker
          </button>
          <button
            onClick={loadData}
            className="rounded border border-slate-300 px-2.5 py-1 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            Refresh
          </button>
        </div>
      </div>

      {error && (
        <div className="border-b border-rose-500/30 bg-rose-500/10 px-4 py-1.5 text-xs text-rose-500">
          {error}
        </div>
      )}

      <div className={`overflow-x-auto ${compact ? "max-h-64" : ""}`}>
        {tab === "open" ? (
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-[11px] uppercase text-slate-500 dark:bg-slate-950 dark:text-slate-400">
              <tr>
                <th className="px-3 py-2">Trade ID</th>
                <th className="px-3 py-2">Instrument</th>
                <th className="px-3 py-2">Strike</th>
                <th className="px-3 py-2">Type</th>
                <th className="px-3 py-2">Expiry</th>
                <th className="px-3 py-2">Entry Time</th>
                <th className="px-3 py-2">Entry Price</th>
                <th className="px-3 py-2">Qty</th>
                <th className="px-3 py-2">LTP</th>
                <th className="px-3 py-2">Curr RSI</th>
                <th className="px-3 py-2">Unrealized P&amp;L</th>
                <th className="px-3 py-2">Exit Status</th>
                <th className="px-3 py-2">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {openPositions.length === 0 ? (
                <tr>
                  <td colSpan={13} className="px-4 py-6 text-center text-slate-400">
                    No open positions
                  </td>
                </tr>
              ) : (
                openPositions.map((p) => (
                  <tr key={p.trade_id} className="font-mono">
                    <td className="px-3 py-2">{p.trade_id}</td>
                    <td className="px-3 py-2 font-sans font-medium">{p.trading_symbol}</td>
                    <td className="px-3 py-2">{p.strike_price}</td>
                    <td className="px-3 py-2">{p.option_type}</td>
                    <td className="px-3 py-2">{p.expiry}</td>
                    <td className="px-3 py-2">{p.entry_signal_timestamp}</td>
                    <td className="px-3 py-2">{Number(p.entry_price).toFixed(2)}</td>
                    <td className="px-3 py-2">{p.quantity}</td>
                    <td className="px-3 py-2">{Number(p.current_ltp).toFixed(2)}</td>
                    <td className="px-3 py-2">
                      {p.current_rsi != null ? Number(p.current_rsi).toFixed(2) : "—"}
                    </td>
                    <td
                      className={`px-3 py-2 font-semibold ${
                        p.unrealized_pnl >= 0 ? "text-emerald-500" : "text-rose-500"
                      }`}
                    >
                      {Number(p.unrealized_pnl).toFixed(2)}
                    </td>
                    <td className="px-3 py-2 font-sans">{p.exit_condition_status}</td>
                    <td className="px-3 py-2">
                      <button
                        onClick={() => handleManualClose(p.trade_id)}
                        className="rounded bg-rose-600 px-2 py-1 font-sans text-[11px] font-semibold text-white hover:bg-rose-700"
                      >
                        Manual Close
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        ) : (
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-[11px] uppercase text-slate-500 dark:bg-slate-950 dark:text-slate-400">
              <tr>
                <th className="px-3 py-2">Trade ID</th>
                <th className="px-3 py-2">Instrument</th>
                <th className="px-3 py-2">Entry Time</th>
                <th className="px-3 py-2">Exit Time</th>
                <th className="px-3 py-2">Entry</th>
                <th className="px-3 py-2">Exit</th>
                <th className="px-3 py-2">Qty</th>
                <th className="px-3 py-2">Gross P&amp;L</th>
                <th className="px-3 py-2">Charges</th>
                <th className="px-3 py-2">Net P&amp;L</th>
                <th className="px-3 py-2">Exit Reason</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {closedPositions.length === 0 ? (
                <tr>
                  <td colSpan={11} className="px-4 py-6 text-center text-slate-400">
                    No closed trades recorded yet
                  </td>
                </tr>
              ) : (
                closedPositions.map((t) => (
                  <tr key={t.trade_id} className="font-mono">
                    <td className="px-3 py-2">{t.trade_id}</td>
                    <td className="px-3 py-2 font-sans font-medium">{t.trading_symbol}</td>
                    <td className="px-3 py-2">{t.entry_timestamp}</td>
                    <td className="px-3 py-2">{t.exit_timestamp}</td>
                    <td className="px-3 py-2">{Number(t.entry_price).toFixed(2)}</td>
                    <td className="px-3 py-2">{Number(t.exit_price).toFixed(2)}</td>
                    <td className="px-3 py-2">{t.quantity}</td>
                    <td className="px-3 py-2">{Number(t.gross_pnl).toFixed(2)}</td>
                    <td className="px-3 py-2">{Number(t.charges).toFixed(2)}</td>
                    <td
                      className={`px-3 py-2 font-semibold ${
                        t.net_pnl >= 0 ? "text-emerald-500" : "text-rose-500"
                      }`}
                    >
                      {Number(t.net_pnl).toFixed(2)}
                    </td>
                    <td className="px-3 py-2 font-sans">{t.exit_reason}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
};
