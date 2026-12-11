import React, { useEffect, useState } from "react";
import { api } from "./api";
import { BacktestPage } from "./pages/BacktestPage";
import { CustomPinePage } from "./pages/CustomPinePage";
import { DashboardPage } from "./pages/DashboardPage";
import { HistoricalDataPage } from "./pages/HistoricalDataPage";
import { IndicatorSettingsPage } from "./pages/IndicatorSettingsPage";
import { LogsPage } from "./pages/LogsPage";
import { OptionChainPage } from "./pages/OptionChainPage";
import { PositionsPage } from "./pages/PositionsPage";
import { SettingsPage } from "./pages/SettingsPage";
import type { NavTab, ThemeMode } from "./types";

const NAV_ITEMS: { id: NavTab; label: string }[] = [
  { id: "dashboard", label: "Dashboard" },
  { id: "option_chain", label: "Option Chain" },
  { id: "positions", label: "Positions" },
  { id: "backtest", label: "Backtest" },
  { id: "pine_tester", label: "Custom Pine Script Backtester" },
  { id: "historical", label: "Historical Data" },
  { id: "settings", label: "Strategy Settings" },
  { id: "indicator_settings", label: "Indicator Settings" },
  { id: "logs", label: "System Logs" },
];

export const App: React.FC = () => {
  const [tab, setTab] = useState<NavTab>("dashboard");
  const [theme, setTheme] = useState<ThemeMode>(
    () => (localStorage.getItem("nifty_theme") as ThemeMode) || "dark"
  );
  const [health, setHealth] = useState<any>(null);

  useEffect(() => {
    const root = document.documentElement;
    if (theme === "dark") root.classList.add("dark");
    else root.classList.remove("dark");
    localStorage.setItem("nifty_theme", theme);
  }, [theme]);

  const refreshHealth = () => {
    api.health().then(setHealth).catch(() => {});
  };

  useEffect(() => {
    refreshHealth();
    const id = setInterval(refreshHealth, 8000);
    return () => clearInterval(id);
  }, []);

  const toggleKillSwitch = async () => {
    if (!health) return;
    await api.toggleKillSwitch(!health.master_kill_switch);
    refreshHealth();
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      <header className="sticky top-0 z-20 border-b border-slate-200 bg-white/95 px-4 py-2.5 backdrop-blur dark:border-slate-800 dark:bg-slate-900/95">
        <div className="mx-auto flex max-w-[1780px] flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="rounded bg-sky-600 px-2 py-1 font-mono text-xs font-extrabold text-white">
              NIFTY RSI
            </div>
            <div>
              <h1 className="text-sm font-bold leading-tight">
                NIFTY Options Buying Platform
              </h1>
              <p className="font-mono text-[10px] text-slate-500 dark:text-slate-400">
                TradingView RSI(14) • ChartPrime &amp; LuxAlgo Overlays • Custom Pine Tester
              </p>
            </div>
          </div>

          <nav className="flex flex-wrap items-center gap-1">
            {NAV_ITEMS.map((item) => (
              <button
                key={item.id}
                onClick={() => setTab(item.id)}
                className={`rounded-md px-2.5 py-1.5 text-xs font-semibold ${
                  tab === item.id
                    ? "bg-sky-600 text-white"
                    : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
                }`}
              >
                {item.label}
              </button>
            ))}
          </nav>

          <div className="flex items-center gap-2 font-mono text-[11px]">
            <span
              className={`rounded px-2 py-1 font-bold ${
                health?.paper_trading !== false
                  ? "bg-amber-500/15 text-amber-600 dark:text-amber-400"
                  : "bg-emerald-500/20 text-emerald-500"
              }`}
            >
              {health?.paper_trading !== false ? "PAPER MODE" : "LIVE TRADING"}
            </span>
            <button
              onClick={toggleKillSwitch}
              className={`rounded px-2.5 py-1 font-bold ${
                health?.master_kill_switch
                  ? "bg-rose-600 text-white"
                  : "border border-rose-500/40 text-rose-500 hover:bg-rose-500/10"
              }`}
            >
              {health?.master_kill_switch ? "KILL SWITCH: ON" : "Kill Switch"}
            </button>
            <button
              onClick={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
              className="rounded border border-slate-300 px-2.5 py-1 text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              {theme === "dark" ? "Light" : "Dark"}
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1780px] p-4">
        {tab === "dashboard" && <DashboardPage theme={theme} />}
        {tab === "option_chain" && <OptionChainPage />}
        {tab === "positions" && <PositionsPage />}
        {tab === "backtest" && <BacktestPage theme={theme} />}
        {tab === "pine_tester" && <CustomPinePage theme={theme} />}
        {tab === "historical" && <HistoricalDataPage />}
        {tab === "settings" && <SettingsPage onChanged={refreshHealth} />}
        {tab === "indicator_settings" && <IndicatorSettingsPage />}
        {tab === "logs" && <LogsPage />}
      </main>
    </div>
  );
};

export default App;
