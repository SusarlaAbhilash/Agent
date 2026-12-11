import React, { useEffect, useState } from "react";
import { api } from "../api";
import type { StrategySettings } from "../types";

export const SettingsPage: React.FC<{ onChanged?: () => void }> = ({ onChanged }) => {
  const [cfg, setCfg] = useState<StrategySettings | null>(null);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.getSettings().then(setCfg).catch((e) => setError(e.message));
  }, []);

  if (!cfg) return <div className="p-4 text-xs text-slate-400">Loading settings...</div>;

  const save = async () => {
    setError(null);
    setSavedMsg(null);
    try {
      const updated = await api.updateSettings(cfg);
      setCfg(updated);
      setSavedMsg("Settings saved successfully.");
      onChanged?.();
    } catch (e: any) {
      setError(e.message);
    }
  };

  return (
    <div className="max-w-3xl space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div>
        <h2 className="text-sm font-bold">Strategy, Strike Selection &amp; Risk Settings</h2>
        <p className="text-xs text-slate-500">
          Deterministic Strategy: {cfg.strategy_version} (RSI(14) Wilder RMA, 30/60 exact rules)
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <label className="flex items-center justify-between rounded border border-slate-200 p-3 text-xs dark:border-slate-800">
          <span className="font-semibold">Paper Trading (Default)</span>
          <input
            type="checkbox"
            checked={cfg.paper_trading}
            onChange={(e) =>
              setCfg({
                ...cfg,
                paper_trading: e.target.checked,
                live_trading_enabled: e.target.checked ? false : cfg.live_trading_enabled,
              })
            }
          />
        </label>

        <label className="flex items-center justify-between rounded border border-amber-500/40 bg-amber-500/5 p-3 text-xs">
          <span className="font-semibold text-amber-600 dark:text-amber-400">
            Explicitly Enable Live Trading
          </span>
          <input
            type="checkbox"
            checked={cfg.live_trading_enabled}
            disabled={cfg.paper_trading}
            onChange={(e) => setCfg({ ...cfg, live_trading_enabled: e.target.checked })}
          />
        </label>

        <label className="flex items-center justify-between rounded border border-rose-500/40 bg-rose-500/10 p-3 text-xs sm:col-span-2">
          <span className="font-bold text-rose-600 dark:text-rose-400">Master Kill Switch</span>
          <input
            type="checkbox"
            checked={cfg.master_kill_switch}
            onChange={(e) => setCfg({ ...cfg, master_kill_switch: e.target.checked })}
          />
        </label>

        {(
          [
            ["Min Acceptable Premium (₹)", "min_acceptable_premium"],
            ["Preferred Replacement Premium (₹)", "preferred_replacement_premium"],
            ["Lot Size", "lot_size"],
            ["Lots Per Trade", "lots_per_trade"],
            ["Max Daily Capital (₹)", "max_daily_capital"],
            ["Max Capital Per Trade (₹)", "max_capital_per_trade"],
            ["Max Open Positions", "max_open_positions"],
            ["Max Daily Loss (₹)", "max_daily_loss"],
            ["Brokerage Per Order (₹)", "brokerage_per_order"],
          ] as [string, keyof StrategySettings][]
        ).map(([label, key]) => (
          <div key={key}>
            <label className="mb-1 block text-[11px] font-semibold text-slate-500">{label}</label>
            <input
              type="number"
              value={Number(cfg[key])}
              onChange={(e) => setCfg({ ...cfg, [key]: Number(e.target.value) })}
              className="w-full rounded border border-slate-300 bg-white px-3 py-1.5 font-mono text-xs dark:border-slate-700 dark:bg-slate-950"
            />
          </div>
        ))}
      </div>

      {savedMsg && <div className="text-xs font-semibold text-emerald-500">{savedMsg}</div>}
      {error && <div className="text-xs font-semibold text-rose-500">{error}</div>}

      <button
        onClick={save}
        className="rounded bg-sky-600 px-4 py-2 text-xs font-bold text-white hover:bg-sky-700"
      >
        Save Settings
      </button>
    </div>
  );
};
