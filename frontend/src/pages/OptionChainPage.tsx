import React, { useEffect, useState } from "react";
import { api } from "../api";

export const OptionChainPage: React.FC = () => {
  const [data, setData] = useState<any>(null);
  const [dates, setDates] = useState<string[]>([]);
  const [selectedDate, setSelectedDate] = useState<string>("");
  const [error, setError] = useState<string | null>(null);

  const loadChain = async (d?: string) => {
    try {
      const res = await api.getOptionChain(d || undefined);
      setData(res);
    } catch (e: any) {
      setError(e.message);
    }
  };

  useEffect(() => {
    api.getHistoricalDates().then(setDates).catch(() => {});
    loadChain();
  }, []);

  const fmt = (val: number | null | undefined, digits = 2) =>
    val === null || val === undefined ? "—" : Number(val).toFixed(digits);
  const fmtInt = (val: number | null | undefined) =>
    val === null || val === undefined ? "—" : Number(val).toLocaleString("en-IN");

  const selCeStrike = data?.selected_ce?.strike_price;
  const selPeStrike = data?.selected_pe?.strike_price;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div>
          <h2 className="text-sm font-bold">NIFTY Option Chain</h2>
          <p className="font-mono text-xs text-slate-500">
            Expiry: {data?.expiry || "—"} | Selected CE: {selCeStrike ?? "None"} | Selected PE:{" "}
            {selPeStrike ?? "None"}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={selectedDate}
            onChange={(e) => {
              setSelectedDate(e.target.value);
              loadChain(e.target.value);
            }}
            className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs dark:border-slate-700 dark:bg-slate-950"
          >
            <option value="">Latest Available Session</option>
            {dates.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>
          <button
            onClick={() => loadChain(selectedDate)}
            className="rounded bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-700"
          >
            Refresh
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded border border-rose-500/40 bg-rose-500/10 px-4 py-2 text-xs text-rose-500">
          {error}
        </div>
      )}

      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <table className="w-full text-right text-xs">
          <thead className="bg-slate-50 text-[11px] uppercase text-slate-500 dark:bg-slate-950 dark:text-slate-400">
            <tr>
              <th className="px-3 py-2">CE Chg OI</th>
              <th className="px-3 py-2">CE OI</th>
              <th className="px-3 py-2">CE Vol</th>
              <th className="px-3 py-2">CE LTP</th>
              <th className="bg-slate-100 px-4 py-2 text-center dark:bg-slate-800">Strike</th>
              <th className="px-3 py-2">PE LTP</th>
              <th className="px-3 py-2">PE Vol</th>
              <th className="px-3 py-2">PE OI</th>
              <th className="px-3 py-2">PE Chg OI</th>
              <th className="px-3 py-2 text-left">Expiry</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200 font-mono dark:divide-slate-800">
            {(!data?.rows || data.rows.length === 0) ? (
              <tr>
                <td colSpan={10} className="px-4 py-8 text-center font-sans text-slate-400">
                  No option chain data available. Import 1m data or connect Upstox live feed.
                </td>
              </tr>
            ) : (
              data.rows.map((r: any) => {
                const isCe = selCeStrike === r.strike_price;
                const isPe = selPeStrike === r.strike_price;
                return (
                  <tr key={r.strike_price} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                    <td className="px-3 py-2">{fmtInt(r.ce_change_oi)}</td>
                    <td className="px-3 py-2">{fmtInt(r.ce_oi)}</td>
                    <td className="px-3 py-2">{fmtInt(r.ce_volume)}</td>
                    <td
                      className={`px-3 py-2 font-semibold ${
                        isCe ? "bg-emerald-500/20 text-emerald-500" : "text-emerald-600 dark:text-emerald-400"
                      }`}
                    >
                      {fmt(r.ce_ltp)} {isCe ? "★ CE" : ""}
                    </td>
                    <td className="bg-slate-100 px-4 py-2 text-center font-bold dark:bg-slate-800">
                      {r.strike_price}
                    </td>
                    <td
                      className={`px-3 py-2 font-semibold ${
                        isPe ? "bg-rose-500/20 text-rose-500" : "text-rose-600 dark:text-rose-400"
                      }`}
                    >
                      {fmt(r.pe_ltp)} {isPe ? "★ PE" : ""}
                    </td>
                    <td className="px-3 py-2">{fmtInt(r.pe_volume)}</td>
                    <td className="px-3 py-2">{fmtInt(r.pe_oi)}</td>
                    <td className="px-3 py-2">{fmtInt(r.pe_change_oi)}</td>
                    <td className="px-3 py-2 text-left">{r.expiry || "—"}</td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
