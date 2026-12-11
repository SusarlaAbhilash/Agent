import React, { useEffect, useState } from "react";
import { api } from "../api";

export const LogsPage: React.FC = () => {
  const [data, setData] = useState<{ runtime_logs: any[]; audit_logs: any[] }>({
    runtime_logs: [],
    audit_logs: [],
  });

  const load = () => api.getLogs().then(setData).catch(() => {});

  useEffect(() => {
    load();
    const id = setInterval(load, 4000);
    return () => clearInterval(id);
  }, []);

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="mb-2 flex items-center justify-between">
          <h3 className="text-xs font-bold uppercase text-slate-500">Audit Logs (Database)</h3>
          <button
            onClick={load}
            className="rounded border border-slate-300 px-2 py-0.5 text-[11px] dark:border-slate-700"
          >
            Refresh
          </button>
        </div>
        <div className="max-h-[520px] space-y-1.5 overflow-y-auto font-mono text-[11px]">
          {data.audit_logs.map((a) => (
            <div key={a.id} className="rounded border border-slate-200 p-2 dark:border-slate-800">
              <div className="flex justify-between text-slate-400">
                <span>
                  [{a.level}] {a.category}:{a.action}
                </span>
                <span>{a.created_at}</span>
              </div>
              <div className="mt-0.5 text-slate-800 dark:text-slate-200">{a.message}</div>
            </div>
          ))}
        </div>
      </div>

      <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <h3 className="mb-2 text-xs font-bold uppercase text-slate-500">Runtime Logs</h3>
        <div className="max-h-[520px] space-y-1.5 overflow-y-auto font-mono text-[11px]">
          {data.runtime_logs.map((r, i) => (
            <div key={i} className="rounded border border-slate-200 p-2 dark:border-slate-800">
              <div className="flex justify-between text-slate-400">
                <span>
                  [{r.level}] {r.logger}
                </span>
                <span>{r.timestamp}</span>
              </div>
              <div className="mt-0.5 text-slate-800 dark:text-slate-200">{r.message}</div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
