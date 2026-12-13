"use client";

import { useRef, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  deleteDocument,
  getKnowledgeConfig,
  isActive,
  label,
  listDocuments,
  reindexDocument,
  searchKnowledge,
  setApproval,
  uploadDocument,
  type KnowledgeConfig,
  type KnowledgeDocument,
  type RetrievedChunk,
  type SearchResult,
} from "@/features/knowledge/knowledge-client";
import { cn } from "@/lib/utils";
import { Can } from "@/lib/permissions";

const POLL_MS = 1500;
const ACCEPT = ".md,.markdown,.txt,.pdf";

const selectClass =
  "h-9 w-full rounded-md border border-input bg-background px-3 text-sm shadow-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

const messageOf = (error: unknown) =>
  error instanceof Error ? error.message : "Something went wrong.";

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "–");

export function KnowledgeManager() {
  const config = useQuery({ queryKey: ["knowledge-config"], queryFn: getKnowledgeConfig });

  if (config.isPending) {
    return (
      <div
        className="h-40 animate-pulse rounded-lg bg-muted"
        role="status"
        aria-label="Loading knowledge"
      />
    );
  }
  if (config.isError) {
    return (
      <p role="alert" className="rounded-lg border p-4 text-sm text-red-600">
        Could not load the knowledge base: {messageOf(config.error)}
      </p>
    );
  }
  return (
    <div className="space-y-8">
      <ConfigBanner config={config.data} />
      <Can permission="knowledge.manage">
        <UploadForm config={config.data} />
      </Can>
      <DocumentList />
      <QueryTester config={config.data} />
    </div>
  );
}

function ConfigBanner({ config }: { config: KnowledgeConfig }) {
  if (!config.available) {
    return (
      <div role="alert" className="rounded-md border border-red-200 p-3 text-sm text-red-700">
        <p className="font-medium">The knowledge base is not available.</p>
        <p className="mt-1">{config.problem}</p>
      </div>
    );
  }
  return (
    <p className="text-xs text-muted-foreground">
      Embeddings: {config.embedding_provider} · {config.embedding_model} ({config.dimensions}{" "}
      dimensions) · store: {config.vector_store} · chunks of up to {config.chunk_chars} characters ·
      matches need a score of {config.min_score}
      {config.embedding_provider === "fake" &&
        " · fake embeddings only match shared words; set EMBEDDING_PROVIDER for real retrieval"}
    </p>
  );
}

// --- Upload -------------------------------------------------------------------------------------

function UploadForm({ config }: { config: KnowledgeConfig }) {
  const queryClient = useQueryClient();
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [docType, setDocType] = useState("faq");
  const [industry, setIndustry] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!file) return;
    if (file.size > config.max_upload_bytes) {
      setError(`The file is larger than ${Math.round(config.max_upload_bytes / 1e6)} MB.`);
      return;
    }
    setBusy(true);
    setError(null);
    setDone(null);
    try {
      const document = await uploadDocument({
        file,
        doc_type: docType,
        title: title.trim() || undefined,
        industry: industry || undefined,
      });
      setDone(
        `"${document.title}" uploaded. It is being indexed; approve it to make it searchable.`,
      );
      setFile(null);
      setTitle("");
      if (fileRef.current) fileRef.current.value = "";
      await queryClient.invalidateQueries({ queryKey: ["knowledge-documents"] });
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="upload-heading" className="rounded-lg border p-4">
      <h2 id="upload-heading" className="text-sm font-medium">
        Upload a document
      </h2>
      <p className="mt-1 text-xs text-muted-foreground">
        Markdown, plain text or a PDF with selectable text (no scans). Markdown headings become
        sections, so a heading per question or topic retrieves best.
      </p>
      <form onSubmit={(e) => void submit(e)} className="mt-3 grid gap-3 sm:grid-cols-4">
        <Field label="File" htmlFor="knowledge-file" className="sm:col-span-2">
          <Input
            id="knowledge-file"
            ref={fileRef}
            type="file"
            accept={ACCEPT}
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
        </Field>
        <Field label="Title (optional)" htmlFor="knowledge-title" className="sm:col-span-2">
          <Input
            id="knowledge-title"
            value={title}
            maxLength={200}
            placeholder="Taken from the file name"
            onChange={(e) => setTitle(e.target.value)}
          />
        </Field>
        <Field label="Type" htmlFor="knowledge-type">
          <select
            id="knowledge-type"
            className={selectClass}
            value={docType}
            onChange={(e) => setDocType(e.target.value)}
          >
            {config.doc_types.map((type) => (
              <option key={type} value={type}>
                {label(type)}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Industry" htmlFor="knowledge-industry">
          <select
            id="knowledge-industry"
            className={selectClass}
            value={industry}
            onChange={(e) => setIndustry(e.target.value)}
          >
            <option value="">All industries</option>
            {config.industries.map((id) => (
              <option key={id} value={id}>
                {label(id)}
              </option>
            ))}
          </select>
        </Field>
        <div className="flex items-end sm:col-span-2">
          <Button type="submit" disabled={!file || busy || !config.available}>
            {busy ? "Uploading..." : "Upload"}
          </Button>
        </div>
      </form>
      {error && (
        <p role="alert" className="mt-2 text-sm text-red-600">
          {error}
        </p>
      )}
      {done && (
        <p role="status" className="mt-2 text-sm text-green-700 dark:text-green-400">
          {done}
        </p>
      )}
    </section>
  );
}

// --- Documents ----------------------------------------------------------------------------------

const STATUS_STYLE: Record<string, string> = {
  pending: "bg-muted text-muted-foreground",
  indexing: "bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-200",
  indexed: "bg-green-100 text-green-800 dark:bg-green-950 dark:text-green-200",
  failed: "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200",
};

function DocumentList() {
  const documents = useQuery({
    queryKey: ["knowledge-documents"],
    queryFn: listDocuments,
    refetchInterval: (query) => (query.state.data?.items.some(isActive) ? POLL_MS : false),
  });

  return (
    <section aria-labelledby="documents-heading" className="space-y-2">
      <h2 id="documents-heading" className="text-sm font-medium">
        Documents{documents.data ? ` (${documents.data.total})` : ""}
      </h2>
      {documents.isPending && <p className="text-sm text-muted-foreground">Loading...</p>}
      {documents.isError && (
        <p role="alert" className="text-sm text-red-600">
          {messageOf(documents.error)}
        </p>
      )}
      {documents.data?.total === 0 && (
        <p className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
          No documents yet. Upload one above, or fill in knowledge/company/*.md and run{" "}
          <code>make knowledge-import</code>.
        </p>
      )}
      {documents.data && documents.data.total > 0 && (
        <ul className="divide-y rounded-md border">
          {documents.data.items.map((doc) => (
            <DocumentRow key={doc.id} doc={doc} />
          ))}
        </ul>
      )}
    </section>
  );
}

function DocumentRow({ doc }: { doc: KnowledgeDocument }) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);

  async function act(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      await queryClient.invalidateQueries({ queryKey: ["knowledge-documents"] });
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setBusy(false);
      setConfirmDelete(false);
    }
  }

  const statusText =
    doc.status === "indexed"
      ? `Indexed · ${doc.chunk_count} ${doc.chunk_count === 1 ? "chunk" : "chunks"}`
      : doc.status === "pending"
        ? "Waiting to be indexed"
        : doc.status === "indexing"
          ? "Indexing..."
          : "Indexing failed";

  return (
    <li className="space-y-2 p-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 space-y-1">
          <p className="font-medium">{doc.title}</p>
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <span className="rounded bg-muted px-1.5 py-0.5">{label(doc.doc_type)}</span>
            {doc.industry && (
              <span className="rounded bg-muted px-1.5 py-0.5">{label(doc.industry)}</span>
            )}
            <span
              className={cn("rounded-full px-2 py-0.5 font-medium", STATUS_STYLE[doc.status])}
              role="status"
            >
              {statusText}
            </span>
            <span
              className={cn(
                "rounded-full px-2 py-0.5 font-medium",
                doc.searchable
                  ? "bg-green-100 text-green-800 dark:bg-green-950 dark:text-green-200"
                  : "bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200",
              )}
            >
              {doc.searchable ? "Searchable" : doc.approved ? "Approved" : "Not approved"}
            </span>
            {doc.needs_reindex && <span className="text-amber-800">Needs reindex</span>}
          </div>
          <p className="text-xs text-muted-foreground">
            {doc.filename} · version {doc.version}
            {doc.pages ? ` · ${doc.pages} pages` : ""}
            {doc.source === "company_file" ? ` · from ${doc.source_path}` : ""} · added{" "}
            {when(doc.created_at)}
            {doc.indexed_at ? ` · indexed ${when(doc.indexed_at)}` : ""}
          </p>
          {doc.status === "failed" && doc.error && (
            <p role="alert" className="text-xs text-red-600">
              {doc.error}
            </p>
          )}
        </div>
        <Can permission="knowledge.manage">
          <div className="flex flex-wrap gap-1">
            <Button
              size="sm"
              variant={doc.approved ? "outline" : "default"}
              disabled={busy}
              onClick={() => void act(() => setApproval(doc.id, !doc.approved))}
            >
              {doc.approved ? "Unapprove" : "Approve"}
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={busy || isActive(doc)}
              onClick={() => void act(() => reindexDocument(doc.id))}
            >
              Reindex
            </Button>
            {confirmDelete ? (
              <>
                <Button
                  size="sm"
                  variant="outline"
                  className="border-red-300 text-red-700"
                  disabled={busy}
                  onClick={() => void act(() => deleteDocument(doc.id))}
                >
                  Delete for good
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setConfirmDelete(false)}>
                  Cancel
                </Button>
              </>
            ) : (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={() => setConfirmDelete(true)}
              >
                Delete
              </Button>
            )}
          </div>
        </Can>
      </div>
      {error && (
        <p role="alert" className="text-xs text-red-600">
          {error}
        </p>
      )}
    </li>
  );
}

// --- Query tester -------------------------------------------------------------------------------

function QueryTester({ config }: { config: KnowledgeConfig }) {
  const [query, setQuery] = useState("");
  const [docType, setDocType] = useState("");
  const [industry, setIndustry] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<SearchResult | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!query.trim()) return;
    setBusy(true);
    setError(null);
    try {
      setResult(
        await searchKnowledge({
          query: query.trim(),
          doc_type: docType || undefined,
          industry: industry || undefined,
        }),
      );
    } catch (err) {
      setError(messageOf(err));
      setResult(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="tester-heading" className="rounded-lg border p-4">
      <h2 id="tester-heading" className="text-sm font-medium">
        Test a question
      </h2>
      <p className="mt-1 text-xs text-muted-foreground">
        Shows the chunks an agent would receive and their scores. Nothing is generated.
      </p>
      <form onSubmit={(e) => void submit(e)} className="mt-3 grid gap-3 sm:grid-cols-6">
        <Field label="Question" htmlFor="tester-query" className="sm:col-span-3">
          <Input
            id="tester-query"
            value={query}
            maxLength={2000}
            placeholder="How long does onboarding take?"
            onChange={(e) => setQuery(e.target.value)}
          />
        </Field>
        <Field label="Type" htmlFor="tester-type">
          <select
            id="tester-type"
            className={selectClass}
            value={docType}
            onChange={(e) => setDocType(e.target.value)}
          >
            <option value="">Any</option>
            {config.doc_types.map((type) => (
              <option key={type} value={type}>
                {label(type)}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Industry" htmlFor="tester-industry">
          <select
            id="tester-industry"
            className={selectClass}
            value={industry}
            onChange={(e) => setIndustry(e.target.value)}
          >
            <option value="">Any</option>
            {config.industries.map((id) => (
              <option key={id} value={id}>
                {label(id)}
              </option>
            ))}
          </select>
        </Field>
        <div className="flex items-end">
          <Button type="submit" disabled={busy || !query.trim() || !config.available}>
            {busy ? "Searching..." : "Search"}
          </Button>
        </div>
      </form>
      {error && (
        <p role="alert" className="mt-3 text-sm text-red-600">
          {error}
        </p>
      )}
      {result && <SearchResults result={result} />}
    </section>
  );
}

function SearchResults({ result }: { result: SearchResult }) {
  return (
    <div className="mt-4 space-y-3" aria-live="polite">
      {result.answerable ? (
        <p className="text-sm text-green-700 dark:text-green-400">
          Answerable: {result.chunks.length} {result.chunks.length === 1 ? "chunk" : "chunks"} at or
          above the threshold of {result.min_score}.
        </p>
      ) : (
        <p className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-200">
          {result.reason === "no_knowledge"
            ? "No answer: no approved, indexed document matches these filters."
            : `No answer: the best match scored ${result.best_score?.toFixed(3)}, below the threshold of ${result.min_score}. An agent would say it does not know.`}
        </p>
      )}
      {result.chunks.length > 0 && (
        <ol className="space-y-2">
          {result.chunks.map((chunk) => (
            <ChunkCard key={chunk.chunk_id} chunk={chunk} />
          ))}
        </ol>
      )}
      {result.near_misses.length > 0 && (
        <div>
          <p className="text-xs text-muted-foreground">Closest matches under the threshold:</p>
          <ol className="mt-2 space-y-2 opacity-70">
            {result.near_misses.map((chunk) => (
              <ChunkCard key={chunk.chunk_id} chunk={chunk} />
            ))}
          </ol>
        </div>
      )}
    </div>
  );
}

function ChunkCard({ chunk }: { chunk: RetrievedChunk }) {
  return (
    <li className="rounded-md border p-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="font-medium">{chunk.citation}</span>
        <span className="tabular-nums text-muted-foreground">score {chunk.score.toFixed(3)}</span>
      </div>
      <p className="mt-2 whitespace-pre-line text-sm">{chunk.text}</p>
    </li>
  );
}
