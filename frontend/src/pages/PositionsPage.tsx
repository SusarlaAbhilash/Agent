import React, { useEffect, useState } from "react";
import { api } from "../api";
import { PositionsPanel } from "../components/PositionsPanel";

export const PositionsPage: React.FC = () => {
  const [orders, setOrders] = useState<any[]>([]);
  const [signals, setSignals] = useState<any[]>([]);

  useEffect(() => {
    const load = () => {
      api.getOrders().then(setOrders).catch(() => {});
      api.getSignals().then(setSignals).catch(() => {});
    };
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);

  return (
    <div className="space-y-4">
      <PositionsPanel />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-lg border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <div className="border-b border-slate-200 px-4 py-2.5 text-xs font-bold dark:border-slate-800">
            Order Execution Ledger ({orders.length})
          </div>
          <div className="max-h-72 overflow-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-[11px] uppercase text-slate-500 dark:bg-slate-950">
                <tr>
                  <th className="px-3 py-2">Order</th>
                  <th className="px-3 py-2">Side</th>
                  <th className="px-3 py-2">Symbol</th>
                  <th className="px-3 py-2">Qty</th>
                  <th className="px-3 py-2">Sig Close</th>
                  <th className="px-3 py-2">Fill Px</th>
                  <th className="px-3 py-2">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 font-mono dark:divide-slate-800">
                {orders.map((o) => (
                  <tr key={o.order_id}>
                    <td className="px-3 py-1.5">{o.order_id}</td>
                    <td className="px-3 py-1.5">{o.side}</td>
                    <td className="px-3 py-1.5 font-sans">{o.trading_symbol}</td>
                    <td className="px-3 py-1.5">
                      {o.filled_quantity}/{o.quantity}
                    </td>
                    <td className="px-3 py-1.5">
                      {o.signal_candle_close != null ? Number(o.signal_candle_close).toFixed(2) : "—"}
                    </td>
                    <td className="px-3 py-1.5">
                      {o.fill_price != null ? Number(o.fill_price).toFixed(2) : "—"}
                    </td>
                    <td className="px-3 py-1.5">{o.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <div className="border-b border-slate-200 px-4 py-2.5 text-xs font-bold dark:border-slate-800">
            Live Signal Decisions ({signals.length})
          </div>
          <div className="max-h-72 overflow-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-[11px] uppercase text-slate-500 dark:bg-slate-950">
                <tr>
                  <th className="px-3 py-2">Time</th>
                  <th className="px-3 py-2">TF</th>
                  <th className="px-3 py-2">Symbol</th>
                  <th className="px-3 py-2">Decision</th>
                  <th className="px-3 py-2">Reason</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 font-mono dark:divide-slate-800">
                {signals.map((s) => (
                  <tr key={s.signal_id}>
                    <td className="px-3 py-1.5">{s.candle_timestamp}</td>
                    <td className="px-3 py-1.5">{s.timeframe}</td>
                    <td className="px-3 py-1.5 font-sans">{s.trading_symbol}</td>
                    <td className="px-3 py-1.5 font-bold">{s.decision}</td>
                    <td className="px-3 py-1.5 font-sans">{s.decision_explanation}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
};
