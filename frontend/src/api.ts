const API_BASE = "";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  if (!resp.ok) {
    const errText = await resp.text();
    throw new Error(errText || `HTTP ${resp.status}`);
  }
  return resp.json() as Promise<T>;
}

export const api = {
  health: () => request<any>("/api/health"),
  getSettings: () => request<any>("/api/settings"),
  updateSettings: (body: any) =>
    request<any>("/api/settings", { method: "PUT", body: JSON.stringify(body) }),
  toggleKillSwitch: (active: boolean) =>
    request<any>(`/api/settings/kill-switch?active=${active}`, { method: "POST" }),

  getIndicatorSettings: () => request<any>("/api/indicators/settings"),
  updateIndicatorSettings: (body: any) =>
    request<any>("/api/indicators/settings", { method: "PUT", body: JSON.stringify(body) }),
  validateRsiParity: (body: any) =>
    request<any>("/api/rsi/parity-validate", { method: "POST", body: JSON.stringify(body) }),

  getDashboard: (timeframe: string) => request<any>(`/api/live/dashboard?timeframe=${timeframe}`),
  startReplay: (trade_date: string, speed_ms = 120) =>
    request<any>("/api/live/start-replay", {
      method: "POST",
      body: JSON.stringify({ trade_date, speed_ms }),
    }),
  stopStream: () => request<any>("/api/live/stop", { method: "POST" }),
  getOptionChain: (trade_date?: string) =>
    request<any>(`/api/live/option-chain${trade_date ? `?trade_date=${encodeURIComponent(trade_date)}` : ""}`),

  getOpenPositions: () => request<any[]>("/api/positions/open"),
  getClosedPositions: () => request<any[]>("/api/positions/closed"),
  closePosition: (trade_id: string) =>
    request<any>(`/api/positions/${encodeURIComponent(trade_id)}/close`, { method: "POST" }),
  reconcilePositions: () => request<any>("/api/positions/reconcile", { method: "POST" }),
  getOrders: () => request<any[]>("/api/orders"),
  getSignals: () => request<any[]>("/api/signals"),

  inspectFile: (file_path: string) =>
    request<any>("/api/historical/inspect", {
      method: "POST",
      body: JSON.stringify({ file_path }),
    }),
  importLocalFiles: (body: any) =>
    request<any>("/api/historical/import", { method: "POST", body: JSON.stringify(body) }),
  getRepositoryHistoricalDataset: () => request<any>("/api/historical/repository-dataset"),
  importRepositoryHistoricalDataset: () =>
    request<any>("/api/historical/import-repository-dataset", { method: "POST" }),
  uploadHistoricalFiles: async (
    files: FileList,
    startDate?: string,
    endDate?: string,
    timestampConvention: "candle_start" | "candle_end" = "candle_start"
  ) => {
    const formData = new FormData();
    Array.from(files).forEach((f) => formData.append("files", f));
    if (startDate) formData.append("start_date", startDate);
    if (endDate) formData.append("end_date", endDate);
    formData.append("timestamp_convention", timestampConvention);
    const resp = await fetch("/api/historical/upload", { method: "POST", body: formData });
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json();
  },
  getImportJobs: () => request<any>("/api/historical/jobs"),
  getValidationReports: () => request<any[]>("/api/historical/validation-reports"),
  getReadiness: (trade_date?: string, expiry?: string) => {
    const params = new URLSearchParams();
    if (trade_date) params.set("trade_date", trade_date);
    if (expiry) params.set("expiry", expiry);
    return request<any>(`/api/historical/readiness?${params.toString()}`);
  },
  getHistoricalDates: (includeOptions = false) =>
    request<string[]>(`/api/historical/dates?include_options=${includeOptions}`),
  getHistoricalCoverage: () => request<any>("/api/historical/coverage"),
  getHistoricalExpiries: (trade_date?: string) =>
    request<any[]>(`/api/historical/expiries${trade_date ? `?trade_date=${encodeURIComponent(trade_date)}` : ""}`),
  getHistoricalStrikes: (trade_date: string, expiry: string) =>
    request<{ ce_strikes: number[]; pe_strikes: number[] }>(
      `/api/historical/strikes?trade_date=${encodeURIComponent(trade_date)}&expiry=${encodeURIComponent(expiry)}`
    ),

  runBacktest: (body: any) =>
    request<any>("/api/backtest/run", { method: "POST", body: JSON.stringify(body) }),
  runBacktestRange: (body: any) =>
    request<any>("/api/backtest/run-range", { method: "POST", body: JSON.stringify(body) }),
  exportBacktestCsv: async (body: any) => {
    const resp = await fetch("/api/backtest/export-csv", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!resp.ok) throw new Error(await resp.text());
    return resp.text();
  },
  getBacktestRuns: () => request<any[]>("/api/backtest/runs"),

  getPineCompatibility: () => request<any>("/api/pine/compatibility"),
  compilePine: (source_text: string) =>
    request<any>("/api/pine/compile", { method: "POST", body: JSON.stringify({ source_text }) }),
  listPineScripts: () => request<any[]>("/api/pine/scripts"),
  savePineScript: (body: any) =>
    request<any>("/api/pine/scripts", { method: "POST", body: JSON.stringify(body) }),
  runPineBacktest: (body: any) =>
    request<any>("/api/pine/backtest", { method: "POST", body: JSON.stringify(body) }),
  exportPineCsv: async (body: any) => {
    const resp = await fetch("/api/pine/export-csv", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!resp.ok) throw new Error(await resp.text());
    return resp.text();
  },
  getPineRuns: () => request<any[]>("/api/pine/runs"),
  getLogs: () => request<any>("/api/logs"),
};
