"use client";

import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import {
  IMPORT_FIELDS,
  getImportJob,
  previewImport,
  startImport,
  type ImportJob,
  type ImportMapping,
  type ImportPreview,
} from "@/features/organizations/import-client";
import { cn } from "@/lib/utils";

type Step = "choose" | "preview" | "running" | "done" | "failed";

const selectClass = "h-9 rounded-md border border-input bg-background px-2 text-sm";
const STATUS_LABEL = { valid: "Ready", exists: "Already exists", invalid: "Invalid" } as const;
const STATUS_CLASS = {
  valid: "text-green-700",
  exists: "text-muted-foreground",
  invalid: "text-red-600",
} as const;

const messageOf = (error: unknown) =>
  error instanceof Error ? error.message : "Something went wrong.";

export function ImportButton() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant="outline" onClick={() => setOpen(true)}>
        Import CSV
      </Button>
      {open && <ImportDialog onClose={() => setOpen(false)} />}
    </>
  );
}

function ImportDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const [step, setStep] = useState<Step>("choose");
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [mapping, setMapping] = useState<ImportMapping | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [job, setJob] = useState<ImportJob | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function runPreview(selected: File, nextMapping?: ImportMapping) {
    setBusy(true);
    setError(null);
    try {
      const result = await previewImport(selected, nextMapping);
      setPreview(result);
      setMapping(result.mapping);
      setStep("preview");
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setBusy(false);
    }
  }

  function onFile(selected: File | undefined) {
    if (!selected) return;
    setFile(selected);
    setPreview(null);
    void runPreview(selected);
  }

  function onMappingChange(header: string, value: string) {
    if (!file || !mapping) return;
    void runPreview(file, { ...mapping, [header]: value || null });
  }

  async function start() {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const started = await startImport(file, mapping ?? undefined);
      setJobId(started.job_id);
      setStep("running");
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (step !== "running" || !jobId) return;
    const id = jobId;
    let cancelled = false;
    let timer: number | undefined;

    async function tick() {
      try {
        const current = await getImportJob(id);
        if (cancelled) return;
        setJob(current);
        if (current.status === "succeeded") {
          setStep("done");
          void queryClient.invalidateQueries({ queryKey: ["organizations"] });
          return;
        }
        if (current.status === "failed") {
          setError(current.error ?? "The import failed.");
          setStep("failed");
          return;
        }
      } catch (err) {
        if (cancelled) return;
        setError(messageOf(err));
        setStep("failed");
        return;
      }
      timer = window.setTimeout(() => void tick(), 1000);
    }
    void tick();

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [step, jobId, queryClient]);

  const result = job?.result;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Import organizations from CSV"
        className="max-h-[90vh] w-full max-w-3xl space-y-5 overflow-y-auto rounded-lg border bg-background p-6 shadow-lg"
      >
        <div className="flex items-start justify-between gap-4">
          <h2 className="text-lg font-semibold">Import organizations</h2>
          <Button variant="ghost" size="sm" onClick={onClose} disabled={step === "running"}>
            Close
          </Button>
        </div>

        {error && step !== "failed" && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}

        {(step === "choose" || (step === "preview" && busy && !preview)) && (
          <div className="space-y-3">
            <p className="text-sm text-muted-foreground">
              Upload a UTF-8 CSV with up to 5,000 rows. Columns such as Company, Site and Mobile are
              recognised automatically.{" "}
              {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
              <a href="/api/imports/template" className="underline">
                Download the template
              </a>
              .
            </p>
            <input
              type="file"
              accept=".csv,text/csv"
              aria-label="CSV file"
              disabled={busy}
              onChange={(e) => onFile(e.target.files?.[0])}
            />
            {busy && <p className="text-sm text-muted-foreground">Checking the file...</p>}
          </div>
        )}

        {step === "preview" && preview && mapping && (
          <div className="space-y-5">
            <p className="text-sm" aria-live="polite">
              {preview.total_rows} rows: <strong>{preview.valid}</strong> ready,{" "}
              <strong>{preview.exists}</strong> already exist, <strong>{preview.invalid}</strong>{" "}
              invalid.
            </p>

            <div className="space-y-2">
              <h3 className="text-sm font-medium">Columns</h3>
              <div className="grid gap-2 sm:grid-cols-2">
                {preview.headers
                  .filter((h) => h)
                  .map((header) => (
                    <label key={header} className="flex items-center justify-between gap-2 text-sm">
                      <span className="truncate" title={header}>
                        {header}
                      </span>
                      <select
                        className={selectClass}
                        aria-label={`Field for column ${header}`}
                        value={mapping[header] ?? ""}
                        disabled={busy}
                        onChange={(e) => onMappingChange(header, e.target.value)}
                      >
                        <option value="">Ignore</option>
                        {IMPORT_FIELDS.map((f) => (
                          <option key={f.value} value={f.value}>
                            {f.label}
                          </option>
                        ))}
                      </select>
                    </label>
                  ))}
              </div>
            </div>

            <div className={cn("overflow-x-auto rounded-lg border", busy && "opacity-60")}>
              <table className="w-full text-left text-sm">
                <thead className="border-b bg-muted/50 text-xs uppercase text-muted-foreground">
                  <tr>
                    <th className="px-3 py-2 font-medium">Row</th>
                    <th className="px-3 py-2 font-medium">Status</th>
                    <th className="px-3 py-2 font-medium">Name</th>
                    <th className="px-3 py-2 font-medium">Website</th>
                    <th className="px-3 py-2 font-medium">Note</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {preview.rows.map((row) => (
                    <tr key={row.row}>
                      <td className="px-3 py-2">{row.row}</td>
                      <td className={cn("px-3 py-2", STATUS_CLASS[row.status])}>
                        {STATUS_LABEL[row.status]}
                      </td>
                      <td className="px-3 py-2">{row.data.name}</td>
                      <td className="px-3 py-2">{row.data.website}</td>
                      <td className="px-3 py-2 text-muted-foreground">{row.message}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {preview.truncated && (
              <p className="text-xs text-muted-foreground">
                Showing the first {preview.rows.length} rows. All {preview.total_rows} are checked
                when you import.
              </p>
            )}

            <div className="flex gap-2">
              <Button onClick={() => void start()} disabled={busy || preview.valid === 0}>
                Import {preview.valid} {preview.valid === 1 ? "organization" : "organizations"}
              </Button>
              <Button variant="outline" onClick={onClose}>
                Cancel
              </Button>
            </div>
          </div>
        )}

        {step === "running" && (
          <div className="space-y-2" role="status">
            <p className="text-sm">Importing... {job?.progress ?? 0}%</p>
            <div className="h-2 rounded bg-muted">
              <div
                className="h-2 rounded bg-primary transition-all"
                style={{ width: `${job?.progress ?? 0}%` }}
              />
            </div>
          </div>
        )}

        {step === "done" && result && (
          <div className="space-y-4">
            <p className="text-sm" role="status">
              Imported <strong>{result.imported}</strong> of {result.total} rows. {result.existing}{" "}
              already existed and {result.invalid} were invalid.
            </p>
            {result.errors.length > 0 && jobId && (
              <a
                href={`/api/imports/${jobId}/errors`}
                download
                className="inline-flex h-9 items-center rounded-md border px-4 text-sm"
              >
                Download error report
              </a>
            )}
            <div>
              <Button onClick={onClose}>Done</Button>
            </div>
          </div>
        )}

        {step === "failed" && (
          <div className="space-y-3">
            <p role="alert" className="text-sm text-red-600">
              {error ?? "The import failed."}
            </p>
            <Button variant="outline" onClick={onClose}>
              Close
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}
