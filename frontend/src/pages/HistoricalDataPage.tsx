import React, { useEffect, useState } from "react";
import { api } from "../api";

export const HistoricalDataPage: React.FC = () => {
  const [spotPath, setSpotPath] = useState(
    "c:\\Users\\susar\\Downloads\\Backtest\\output_1m\\NIFTY_spot_1m.csv"
  );
  const [optPath, setOptPath] = useState(
    "c:\\Users\\susar\\Downloads\\Backtest\\output_1m\\NIFTY_options_ATM10_1m.csv"
  );
  const [manifestPath, setManifestPath] = useState(
    "c:\\Users\\susar\\Downloads\\Backtest\\output_1m\\contract_manifest 1 min.csv"
  );
  const [mappingPath, setMappingPath] = useState(
    "c:\\Users\\susar\\Downloads\\Backtest\\output_1m\\daily_atm_mapping 1 min.csv"
  );
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [inspectResult, setInspectResult] = useState<any>(null);
  const [jobs, setJobs] = useState<any>({ import_jobs: [], aggregation_jobs: [] });
  const [reports, setReports] = useState<any[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = () => {
    api.getImportJobs().then(setJobs).catch(() => {});
    api.getValidationReports().then(setReports).catch(() => {});
  };

  useEffect(() => {
    refresh();
    const id = setInterval(refresh, 4000);
    return () => clearInterval(id);
  }, []);

  const handleInspect = async (p: string) => {
    setError(null);
    try {
      const res = await api.inspectFile(p);
      setInspectResult(res);
    } catch (e: any) {
      setError(e.message);
    }
  };

  const handleImport = async () => {
    setError(null);
    setMsg(null);
    try {
      const files = [spotPath, optPath].filter((x) => x.trim().length > 0);
      const res = await api.importLocalFiles({
        file_paths: files,
        manifest_path: manifestPath || null,
        atm_mapping_path: mappingPath || null,
        start_date: startDate || null,
        end_date: endDate || null,
        run_in_background: true,
      });
      setMsg(`Import started in background (${res.background_task}). 5m aggregation & validation will run automatically.`);
      refresh();
    } catch (e: any) {
      setError(e.message);
    }
  };

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    if (!e.target.files || e.target.files.length === 0) return;
    setError(null);
    try {
      const res = await api.uploadHistoricalFiles(e.target.files);
      setMsg(`Uploaded ${res.files.length} file(s); background import & 5m generation started.`);
      refresh();
    } catch (err: any) {
      setError(err.message);
    }
  };

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <h2 className="mb-2 text-sm font-bold">
          Import One-Minute Historical Data (Source of Truth)
        </h2>
        <p className="mb-3 text-xs text-slate-500">
          Only 1-minute data is imported. Original 1m records are preserved untouched, futures are excluded,
          and 5-minute candles + validation reports are generated automatically.
        </p>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div>
            <label className="mb-1 block text-[11px] font-semibold">NIFTY Spot 1m File</label>
            <div className="flex gap-1">
              <input
                value={spotPath}
                onChange={(e) => setSpotPath(e.target.value)}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs dark:border-slate-700 dark:bg-slate-950"
              />
              <button
                onClick={() => handleInspect(spotPath)}
                className="rounded border border-slate-300 px-2.5 text-xs dark:border-slate-700"
              >
                Inspect
              </button>
            </div>
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-semibold">NIFTY CE/PE Options 1m File</label>
            <div className="flex gap-1">
              <input
                value={optPath}
                onChange={(e) => setOptPath(e.target.value)}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs dark:border-slate-700 dark:bg-slate-950"
              />
              <button
                onClick={() => handleInspect(optPath)}
                className="rounded border border-slate-300 px-2.5 text-xs dark:border-slate-700"
              >
                Inspect
              </button>
            </div>
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-semibold">Contract Manifest CSV</label>
            <input
              value={manifestPath}
              onChange={(e) => setManifestPath(e.target.value)}
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs dark:border-slate-700 dark:bg-slate-950"
            />
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-semibold">Daily ATM Mapping CSV</label>
            <input
              value={mappingPath}
              onChange={(e) => setMappingPath(e.target.value)}
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs dark:border-slate-700 dark:bg-slate-950"
            />
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-semibold">Optional Start Date (YYYY-MM-DD)</label>
            <input
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
              placeholder="e.g. 2026-11-01 (leave blank for full year)"
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs dark:border-slate-700 dark:bg-slate-950"
            />
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-semibold">Optional End Date (YYYY-MM-DD)</label>
            <input
              value={endDate}
              onChange={(e) => setEndDate(e.target.value)}
              placeholder="e.g. 2026-11-25 (leave blank for full year)"
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs dark:border-slate-700 dark:bg-slate-950"
            />
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-3">
          <button
            onClick={handleImport}
            className="rounded bg-sky-600 px-4 py-1.5 text-xs font-bold text-white hover:bg-sky-700"
          >
            Import 1m &amp; Auto-Generate 5m
          </button>

          <label className="cursor-pointer rounded border border-slate-300 px-3 py-1.5 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800">
            Upload CSV / Excel / JSON
            <input
              type="file"
              multiple
              accept=".csv,.xlsx,.xls,.json"
              onChange={handleUpload}
              className="hidden"
            />
          </label>
        </div>

        {msg && <div className="mt-3 text-xs font-medium text-emerald-500">{msg}</div>}
        {error && <div className="mt-3 text-xs font-medium text-rose-500">{error}</div>}
      </div>

      {inspectResult && (
        <div className="rounded-lg border border-slate-200 bg-white p-4 text-xs dark:border-slate-800 dark:bg-slate-900">
          <div className="mb-1 font-bold">
            File Inspection: {inspectResult.file_path} ({inspectResult.timestamp_convention})
          </div>
          <div className="font-mono text-[11px] text-slate-500">
            Columns: {inspectResult.columns.join(", ")}
          </div>
        </div>
      )}

      {/* Automatic Data & Aggregation Validation Reports (Section 11) */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <h3 className="mb-2 text-xs font-bold uppercase tracking-wide text-slate-500">
          Automatic Data &amp; 5-Minute Aggregation Validation Reports
        </h3>
        {reports.length === 0 ? (
          <p className="text-xs text-slate-400">No validation reports yet.</p>
        ) : (
          <div className="space-y-3">
            {reports.map((r) => (
              <div
                key={r.report_id}
                className="rounded-lg border border-slate-200 p-3 dark:border-slate-800"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono text-xs font-bold">
                    {r.report_id} | {r.source_version}
                  </span>
                  <div className="flex gap-2 font-mono text-[11px]">
                    <span
                      className={`rounded px-2 py-0.5 font-bold ${
                        r.aggregation_status === "PASS"
                          ? "bg-emerald-500/20 text-emerald-500"
                          : "bg-rose-500/20 text-rose-500"
                      }`}
                    >
                      AGGREGATION: {r.aggregation_status}
                    </span>
                    <span
                      className={`rounded px-2 py-0.5 font-bold ${
                        r.rsi_validation_status === "PASS"
                          ? "bg-emerald-500/20 text-emerald-500"
                          : "bg-rose-500/20 text-rose-500"
                      }`}
                    >
                      RSI: {r.rsi_validation_status}
                    </span>
                    <span
                      className={`rounded px-2 py-0.5 font-bold ${
                        r.backtest_readiness_status === "PASS"
                          ? "bg-emerald-500/20 text-emerald-500"
                          : "bg-rose-500/20 text-rose-500"
                      }`}
                    >
                      READY: {r.backtest_readiness_status}
                    </span>
                  </div>
                </div>
                <div className="mt-2 grid grid-cols-2 gap-2 font-mono text-[11px] text-slate-600 sm:grid-cols-4 lg:grid-cols-7 dark:text-slate-300">
                  <div>1m Candles: {r.original_1m_candles}</div>
                  <div>5m Generated: {r.generated_5m_candles}</div>
                  <div>5m Complete: {r.complete_5m_candles}</div>
                  <div>5m Incomplete: {r.incomplete_5m_intervals}</div>
                  <div>Rejected: {r.rejected_records}</div>
                  <div>Duplicates: {r.duplicate_records}</div>
                  <div>Invalid: {r.invalid_records}</div>
                </div>
                {r.failures?.length > 0 && (
                  <div className="mt-2 rounded bg-rose-500/10 p-2 font-mono text-[11px] text-rose-500">
                    {r.failures.map((f: any, idx: number) => (
                      <div key={idx}>
                        [{f.date} | {f.instrument}] {f.check}: {f.reason}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Import Jobs Table */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <h3 className="mb-2 text-xs font-bold uppercase tracking-wide text-slate-500">
          Import &amp; Aggregation Jobs
        </h3>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-[11px] uppercase text-slate-500 dark:bg-slate-950">
              <tr>
                <th className="px-3 py-2">Job ID</th>
                <th className="px-3 py-2">Status</th>
                <th className="px-3 py-2">Version</th>
                <th className="px-3 py-2">Inserted</th>
                <th className="px-3 py-2">Duplicates</th>
                <th className="px-3 py-2">Rejected</th>
                <th className="px-3 py-2">Invalid</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 font-mono dark:divide-slate-800">
              {jobs.import_jobs.map((j: any) => (
                <tr key={j.job_id}>
                  <td className="px-3 py-1.5">{j.job_id}</td>
                  <td className="px-3 py-1.5 font-bold">{j.status}</td>
                  <td className="px-3 py-1.5">{j.source_version}</td>
                  <td className="px-3 py-1.5">{j.records_inserted}</td>
                  <td className="px-3 py-1.5">{j.records_duplicates}</td>
                  <td className="px-3 py-1.5">{j.records_rejected}</td>
                  <td className="px-3 py-1.5">{j.records_invalid}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
