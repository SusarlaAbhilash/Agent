import React, { useEffect, useState } from "react";
import { api } from "../api";

export const HistoricalDataPage: React.FC = () => {
  const [spotPath, setSpotPath] = useState(
    "../historical_data/output_1m/NIFTY_spot_1m.csv"
  );
  const [optPath, setOptPath] = useState(
    "../historical_data/output_1m/NIFTY_options_ATM10_1m.csv"
  );
  const [manifestPath, setManifestPath] = useState(
    "../historical_data/output_1m/contract_manifest 1 min.csv"
  );
  const [mappingPath, setMappingPath] = useState(
    "../historical_data/output_1m/daily_atm_mapping 1 min.csv"
  );
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [uploadStartDate, setUploadStartDate] = useState("");
  const [uploadEndDate, setUploadEndDate] = useState("");
  const [uploadTimestampConvention, setUploadTimestampConvention] = useState<"candle_start" | "candle_end">("candle_start");
  const [uploading, setUploading] = useState(false);
  const [inspectResult, setInspectResult] = useState<any>(null);
  const [jobs, setJobs] = useState<any>({ import_jobs: [], aggregation_jobs: [] });
  const [coverageSummary, setCoverageSummary] = useState<any>(null);
  const [reports, setReports] = useState<any[]>([]);
  const [repositoryDataset, setRepositoryDataset] = useState<any | null>(null);
  const [repositoryLoading, setRepositoryLoading] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = () => {
    api.getImportJobs().then(setJobs).catch(() => {});
    api.getValidationReports().then(setReports).catch(() => {});
    api.getHistoricalCoverage().then(setCoverageSummary).catch(() => {});
  };

  const refreshRepositoryDataset = () => {
    api.getRepositoryHistoricalDataset().then(setRepositoryDataset).catch(() => {});
  };

  useEffect(() => {
    refresh();
    refreshRepositoryDataset();
    const id = setInterval(refresh, 4000);
    return () => clearInterval(id);
  }, []);

  const handleImportRepositoryDataset = async () => {
    setRepositoryLoading(true);
    setError(null);
    setMsg(null);
    try {
      const res = await api.importRepositoryHistoricalDataset();
      setMsg(`Repository import started: ${res.requested_period?.start || "full history"} to ${res.requested_period?.end || "latest"}; 5-minute aggregation and validation will run automatically.`);
      refresh();
    } catch (e: any) {
      setError(e.message);
    } finally {
      setRepositoryLoading(false);
      refreshRepositoryDataset();
    }
  };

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
    const selectedFiles = e.target.files;
    if (!selectedFiles || selectedFiles.length === 0) return;
    setError(null);
    setMsg(null);
    setUploading(true);
    try {
      const res = await api.uploadHistoricalFiles(
        selectedFiles,
        uploadStartDate,
        uploadEndDate,
        uploadTimestampConvention
      );
      setMsg(
        `Upload accepted. Job ${res.job_id} is importing ${res.candle_files.length} candle file(s)` +
        `${res.start_date || res.end_date ? ` for ${res.start_date || "earliest"} to ${res.end_date || "latest"}` : " for the full file date range"}.` +
        " Original upload files are retained; existing candles are skipped as duplicates. Five-minute data and validation will be rebuilt for affected dates."
      );
      refresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setUploading(false);
      e.target.value = "";
      refresh();
    }
  };

  const report = repositoryDataset?.report_summary;
  const coverage = report?.options_coverage;
  const datasetFiles = repositoryDataset?.files || {};

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold">Actual Database Coverage · Imported 1-Minute Candles</h2>
            <p className="mt-1 text-[11px] text-slate-500">This reflects rows saved in the database, not just files present in the repository.</p>
          </div>
          <button onClick={refresh} className="rounded border border-slate-300 px-3 py-1.5 text-xs font-semibold dark:border-slate-700">Refresh coverage</button>
        </div>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-lg bg-slate-50 p-2 dark:bg-slate-950">
            <div className="text-[10px] text-slate-500">Trading days</div>
            <div className="font-mono text-lg font-bold">{coverageSummary?.trading_days ?? "—"}</div>
          </div>
          <div className="rounded-lg bg-slate-50 p-2 dark:bg-slate-950">
            <div className="text-[10px] text-slate-500">Saved 1m candles</div>
            <div className="font-mono text-lg font-bold">{Number(coverageSummary?.total_1m_candles || 0).toLocaleString("en-IN")}</div>
          </div>
          <div className="rounded-lg bg-slate-50 p-2 dark:bg-slate-950">
            <div className="text-[10px] text-slate-500">First imported date</div>
            <div className="font-mono text-sm font-bold">{coverageSummary?.first_date || "—"}</div>
          </div>
          <div className="rounded-lg bg-slate-50 p-2 dark:bg-slate-950">
            <div className="text-[10px] text-slate-500">Latest imported date</div>
            <div className="font-mono text-sm font-bold">{coverageSummary?.last_date || "—"}</div>
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-sm font-bold">Repository Historical Dataset · 1-Minute</h2>
            <p className="mt-1 text-xs text-slate-500">{repositoryDataset?.directory || "Checking historical_data/output_1m…"}</p>
          </div>
          <button onClick={refreshRepositoryDataset} className="rounded border border-slate-300 px-3 py-1.5 text-xs font-semibold dark:border-slate-700">
            Refresh dataset status
          </button>
        </div>
        {report && (
          <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-lg bg-slate-50 p-2 dark:bg-slate-950">
              <div className="text-[10px] text-slate-500">Trading days with options</div>
              <div className="font-mono text-lg font-bold">{coverage?.trading_days_with_option_contracts ?? "—"}</div>
            </div>
            <div className="rounded-lg bg-slate-50 p-2 dark:bg-slate-950">
              <div className="text-[10px] text-slate-500">Option 1m candles</div>
              <div className="font-mono text-lg font-bold">{Number(report.candles?.options || 0).toLocaleString("en-IN")}</div>
            </div>
            <div className="rounded-lg bg-slate-50 p-2 dark:bg-slate-950">
              <div className="text-[10px] text-slate-500">Contracts with candles</div>
              <div className="font-mono text-lg font-bold">{report.contracts?.with_candles ?? "—"}</div>
            </div>
            <div className="rounded-lg bg-slate-50 p-2 dark:bg-slate-950">
              <div className="text-[10px] text-slate-500">Download failures</div>
              <div className="font-mono text-lg font-bold">{report.failures ?? "—"}</div>
            </div>
          </div>
        )}
        <div className="mt-3 grid gap-2 text-xs md:grid-cols-2">
          {Object.entries(datasetFiles).filter(([key]) => key !== "summary").map(([key, file]: [string, any]) => (
            <div key={key} className="flex min-w-0 items-center justify-between gap-2 rounded border border-slate-200 px-2.5 py-2 dark:border-slate-800">
              <div className="min-w-0">
                <div className="truncate font-semibold">{file.name}</div>
                <div className="text-[10px] text-slate-500">
                  {file.exists ? `${(Number(file.size_bytes) / (1024 * 1024)).toFixed(1)} MB` : "Missing"}
                </div>
              </div>
              <span className={file.git_lfs_pointer ? "text-amber-600" : file.readable ? "text-emerald-600" : "text-rose-600"}>
                {file.git_lfs_pointer ? "LFS pointer only" : file.readable ? "Readable" : "Unavailable"}
              </span>
            </div>
          ))}
        </div>
        {repositoryDataset && !repositoryDataset.can_import && (
          <div className="mt-3 rounded-lg bg-amber-500/10 p-3 text-xs text-amber-700 dark:text-amber-300">
            {datasetFiles.options?.git_lfs_pointer
              ? "The 586 MB options CSV is stored in Git LFS, but this checkout currently contains only the small pointer file. In the repository folder, run: git lfs install && git lfs pull, then refresh this panel."
              : "The repository dataset is missing one or more required files or contains an unreadable file. Check the file statuses above."}
          </div>
        )}
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <button onClick={handleImportRepositoryDataset} disabled={!repositoryDataset?.can_import || repositoryLoading}
            className="rounded bg-sky-600 px-4 py-2 text-xs font-bold text-white hover:bg-sky-700 disabled:cursor-not-allowed disabled:opacity-40">
            {repositoryLoading ? "Starting import…" : "Import Full Repository Dataset"}
          </button>
          <span className="text-[11px] text-slate-500">Uses the report, spot CSV, options CSV, contract manifest and daily ATM mapping; report/manifest files are not treated as candle data.</span>
        </div>
      </div>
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
            Import Local 1m Files &amp; Generate 5m
          </button>
        </div>

        <div className="mt-4 rounded-lg border border-sky-200 bg-sky-50/60 p-3 dark:border-sky-900 dark:bg-slate-950">
          <div className="text-xs font-bold">Append More Historical Data · CSV / Excel / JSON</div>
          <p className="mt-1 text-[11px] text-slate-600 dark:text-slate-400">
            Upload additional Upstox 1-minute candles for a few days, months, or multiple years.
            The original files are retained under DATA_DIR/uploads. New candles are appended to the existing database;
            duplicate instrument + timestamp records are skipped, never overwritten. Affected 5-minute candles are regenerated automatically.
            Option files must include instrument_key, trading_symbol, strike_price, option_type and expiry. Raw Upstox JSON must carry instrument_key and trading_symbol in its root/meta metadata.
          </p>
          <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-3">
            <div>
              <label className="mb-1 block text-[11px] font-semibold">Optional Start Date</label>
              <input type="date" value={uploadStartDate} onChange={(e) => setUploadStartDate(e.target.value)}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900" />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold">Optional End Date</label>
              <input type="date" value={uploadEndDate} onChange={(e) => setUploadEndDate(e.target.value)}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900" />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold">CSV Timestamp Represents</label>
              <select value={uploadTimestampConvention} onChange={(e) => setUploadTimestampConvention(e.target.value as "candle_start" | "candle_end")}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900">
                <option value="candle_start">Candle start time</option>
                <option value="candle_end">Candle end time</option>
              </select>
            </div>
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <label className={`cursor-pointer rounded bg-sky-600 px-4 py-2 text-xs font-bold text-white hover:bg-sky-700 ${uploading ? "pointer-events-none opacity-50" : ""}`}>
              {uploading ? "Uploading…" : "Choose files & Append to History"}
              <input type="file" multiple accept=".csv,.xlsx,.xls,.json" onChange={handleUpload} disabled={uploading} className="hidden" />
            </label>
            <span className="text-[10px] text-slate-500">Leave dates blank to import every valid date in the uploaded files. Use the date range to import only a selected period.</span>
          </div>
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
                <th className="px-3 py-2">Date Range</th>
                <th className="px-3 py-2">Files</th>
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
                  <td className="px-3 py-1.5">{j.details?.requested_period?.start || "All"} – {j.details?.requested_period?.end || "Latest"}</td>
                  <td className="px-3 py-1.5" title={(j.source_files || []).join("\n")}>{(j.source_files || []).length}</td>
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
