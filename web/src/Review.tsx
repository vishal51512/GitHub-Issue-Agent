import { useState } from "react";
import { useLocation } from "react-router-dom";
import { useQuery, useMutation } from "@tanstack/react-query";
import { Button as B } from "./components/ui/button";

type Props = { base: string; csrf: string };
type Pull = {
  number: number;
  title: string;
  draft: boolean;
  author: string;
  base: string;
  head: string;
  url: string;
};
type Revision = { commit: string; provider: string | null };
type Report = Revision & {
  coding_provider: string | null;
  summary: string;
  tests: string[];
  changed: number;
  partial: boolean;
  model_lines: number;
  files: {
    path: string;
    added: number;
    removed: number;
    scanned: number;
    editable: boolean;
  }[];
  findings: {
    path: string;
    line: number;
    message: string;
    suggestion: string;
    severity: string;
  }[];
};
type Target = Revision & { pull: number; path: string; tip: string };
type Patch = { diff: string; summary: string; tests: string[]; commit: string };
async function request<T>(
  url: string,
  csrf?: string,
  data?: object,
): Promise<T> {
  const response = await fetch(
    url,
    csrf
      ? {
          method: "POST",
          headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" },
          body: JSON.stringify(data),
        }
      : {},
  );
  const body = await response.json().catch(() => null);
  if (!response.ok || !body)
    throw Error(
      typeof body?.detail === "string"
        ? body.detail
        : "Request failed. Refresh and try again.",
    );
  return body;
}
function download(diff: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([diff], { type: "text/plain" }));
  a.download = "issuepilot.patch";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
export function PatchAgent({
  base,
  csrf,
  target,
}: Props & { target?: Target }) {
  const instruction = useLocation().state?.instruction;
  const sources = useQuery({
    queryKey: [base, "sources"],
    queryFn: () =>
      request<Revision & { paths: string[]; truncated: boolean }>(
        base + "/coding/sources",
      ),
    enabled: !target,
    staleTime: 0,
  });
  const rev = target ?? sources.data;
  const [path, setPath] = useState(target?.path || "");
  const [mode, setMode] = useState(target?.provider ? "ai" : "cleanup");
  const mutation = useMutation({
    mutationFn: (data: object) =>
      request<Patch>(base + "/coding/patch", csrf, data),
  });
  const patch = mutation.data;
  return (
    <section className="review">
      <h2>Draft a patch</h2>
      <p>
        {rev?.provider || "Local edits"} ·{" "}
        <a className="text-indigo-700 underline" href="#/5">
          Configure coding model
        </a>
      </p>
      <p>
        {target ? "PR #" + target.pull : "Default branch"} ·{" "}
        {rev?.commit.slice(0, 8)} · Preview only. No code runs or changes on
        GitHub.
      </p>
      {!target && (
        <B
          variant="outline"
          disabled={sources.isFetching}
          onClick={() => {
            mutation.reset();
            sources.refetch();
          }}
        >
          {sources.isFetching ? "Loading files…" : "Refresh files"}
        </B>
      )}
      {sources.error && !target && <p role="alert">{sources.error.message}</p>}
      {!target && sources.data?.truncated && (
        <p>GitHub returned a partial file list.</p>
      )}
      {rev && (
        <form
          onChange={() => mutation.reset()}
          onSubmit={(e) => {
            e.preventDefault();
            if (
              mode === "ai" &&
              !confirm(
                "Send this file and instructions to " +
                  rev.provider +
                  "? Check for secrets first.",
              )
            )
              return;
            mutation.mutate({
              ...Object.fromEntries(new FormData(e.currentTarget)),
              mode,
              path,
              commit: rev.commit,
              pull: target?.pull,
            });
          }}
        >
          <fieldset disabled={mutation.isPending}>
            {target ? (
              <strong>{path}</strong>
            ) : (
              <label>
                Source file · up to 60 KB
                <input
                  required
                  list="paths"
                  placeholder="Search by path"
                  value={path}
                  onChange={(e) => setPath(e.target.value)}
                />
                <datalist id="paths">
                  {sources.data?.paths.map((p) => (
                    <option key={p} value={p} />
                  ))}
                </datalist>
              </label>
            )}
            {target?.tip && <p>{target.tip}</p>}
            <label>
              Edit method
              <select value={mode} onChange={(e) => setMode(e.target.value)}>
                <option value="cleanup">
                  Trim trailing spaces and fix Python None checks
                </option>
                <option value="replace">Replace one exact snippet</option>
                <option value="ai" disabled={!rev.provider}>
                  AI instructions {rev.provider || "· provider required"}
                </option>
              </select>
            </label>
            {mode === "replace" && (
              <>
                <label>
                  Find
                  <textarea name="before" required maxLength={4000} />
                </label>
                <label>
                  Replace with
                  <textarea name="after" maxLength={4000} />
                </label>
              </>
            )}
            {mode === "ai" && (
              <label>
                Instructions
                <textarea
                  name="instruction"
                  defaultValue={target?.tip || instruction || ""}
                  required
                  maxLength={2000}
                />
              </label>
            )}
            <B
              disabled={
                (!target && !sources.data?.paths.includes(path)) ||
                sources.isFetching
              }
            >
              {mutation.isPending ? "Drafting…" : "Generate patch"}
            </B>
          </fieldset>
        </form>
      )}
      {mutation.error && <p role="alert">{mutation.error.message}</p>}
      {patch && (
        <>
          <h3>{patch.summary}</h3>
          <pre>{patch.diff}</pre>
          <p>
            Suggested checks for {patch.commit.slice(0, 8)} ·{" "}
            {patch.tests.join(" ")}
          </p>
          <B onClick={() => download(patch.diff)}>Download patch</B>
        </>
      )}
    </section>
  );
}
export function PullRequests(props: Props) {
  const [page, setPage] = useState(1);
  const [selected, select] = useState<Pull>();
  const list = useQuery({
    queryKey: [props.base, "pulls", page],
    queryFn: () => request<Pull[]>(props.base + "/pulls?page=" + page),
  });
  if (selected)
    return (
      <ReviewPanel
        {...props}
        pr={selected}
        back={() => {
          select(undefined);
          list.refetch();
        }}
      />
    );
  return (
    <section className="review">
      <div className="actions">
        <h2>Open pull requests</h2>
        <B
          variant="outline"
          onClick={() => list.refetch()}
          disabled={list.isFetching}
        >
          {list.isFetching ? "Loading…" : "Refresh"}
        </B>
      </div>
      {list.error && (
        <p role="alert">
          {list.error.message} Check that the GitHub App can read pull requests.
        </p>
      )}
      {list.data?.length === 0 && <p>No open pull requests on this page.</p>}
      {list.data?.map((pr) => (
        <article key={pr.number}>
          <strong>
            #{pr.number} {pr.title}
          </strong>
          <p>
            {pr.draft ? "Draft · " : ""}
            {pr.author} · {pr.head} → {pr.base}
          </p>
          <B onClick={() => select(pr)}>Review changes</B>
        </article>
      ))}
      <div className="actions">
        {page > 1 && (
          <B variant="outline" onClick={() => setPage(page - 1)}>
            Previous
          </B>
        )}
        {list.data?.length === 20 && (
          <B variant="outline" onClick={() => setPage(page + 1)}>
            Next
          </B>
        )}
      </div>
    </section>
  );
}
function ReviewPanel({
  pr,
  base,
  csrf,
  back,
}: Props & { pr: Pull; back: () => void }) {
  const [page, setPage] = useState(1);
  const [edit, setEdit] = useState<Target>();
  const url = base + "/pulls/" + pr.number + "/review?page=" + page;
  const local = useQuery({
    queryKey: [url],
    queryFn: () => request<Report>(url, csrf),
    retry: false,
    staleTime: 0,
  });
  const ai = useMutation({
    mutationFn: () => request<Report>(url + "&ai=true", csrf),
  });
  const r = ai.data ?? local.data;
  const change = (n: number) => {
    ai.reset();
    setPage(n);
    if (n === page) local.refetch();
  };
  if (edit)
    return (
      <>
        <B variant="outline" onClick={() => setEdit(undefined)}>
          Back to review
        </B>
        <PatchAgent base={base} csrf={csrf} target={edit} />
      </>
    );
  function draft(path: string, tip = "") {
    if (r)
      setEdit({
        path,
        tip,
        pull: pr.number,
        commit: r.commit,
        provider: r.coding_provider,
      });
  }
  return (
    <section className="review">
      <B variant="outline" onClick={back}>
        All pull requests
      </B>
      <p>
        {r?.provider || "Local checks"} ·{" "}
        <a className="text-indigo-700 underline" href="#/5">
          Configure review model
        </a>
      </p>
      <h2>
        <a href={pr.url} target="_blank" rel="noreferrer">
          #{pr.number} {pr.title} ↗
        </a>
      </h2>
      {(local.error || ai.error) && (
        <p role="alert">{(local.error || ai.error)?.message}</p>
      )}
      {local.isFetching ? (
        <p>Checking added lines…</p>
      ) : (
        r && (
          <>
            <p>
              {r.commit.slice(0, 8)} · Page {page} of{" "}
              {Math.max(1, Math.ceil(r.changed / 30))} · {r.changed} files
              changed
            </p>
            <p>
              {r.summary}{" "}
              {r.model_lines > 0 &&
                r.model_lines + " lines sent for AI review."}
            </p>
            {r.partial && (
              <p role="alert">
                Coverage or findings limited. Inspect the full diff on GitHub.
              </p>
            )}
            <div className="actions">
              <B
                variant="outline"
                disabled={ai.isPending}
                onClick={() => change(page)}
              >
                Recheck
              </B>
              {r.provider && (
                <B
                  disabled={ai.isPending}
                  onClick={() => {
                    if (
                      confirm(
                        "Send supported added lines on this page to " +
                          r.provider +
                          "? Check for secrets first.",
                      )
                    )
                      ai.mutate();
                  }}
                >
                  {ai.isPending ? "Reviewing…" : "Add AI review"}
                </B>
              )}
              {page > 1 && (
                <B
                  variant="outline"
                  disabled={ai.isPending}
                  onClick={() => change(page - 1)}
                >
                  Previous files
                </B>
              )}
              {page * 30 < Math.min(r.changed, 3000) && (
                <B
                  variant="outline"
                  disabled={ai.isPending}
                  onClick={() => change(page + 1)}
                >
                  Next files
                </B>
              )}
            </div>
            <h3>Findings · {r.findings.length}</h3>
            {!r.findings.length && (
              <p>
                No findings on scanned lines. Manual review is still needed.
              </p>
            )}
            {r.findings.map((f, i) => (
              <article key={i}>
                <strong className={f.severity}>{f.severity}</strong> ·{" "}
                <code>
                  {f.path}:{f.line}
                </code>
                <p>
                  {f.message} {f.suggestion}
                </p>
                <B
                  variant="outline"
                  onClick={() =>
                    draft(f.path, "Line " + f.line + " · " + f.suggestion)
                  }
                >
                  Draft fix
                </B>
              </article>
            ))}
            <h3>Suggested checks</h3>
            {r.tests.map((t, i) => (
              <p key={i}>{t}</p>
            ))}
            <details>
              <summary>Changed files ({r.files.length})</summary>
              {r.files.map((f) => (
                <article key={f.path}>
                  <code>{f.path}</code>
                  <p>
                    +{f.added} −{f.removed} · {f.scanned} added lines checked
                  </p>
                  {f.editable && (
                    <B variant="outline" onClick={() => draft(f.path)}>
                      Draft patch
                    </B>
                  )}
                </article>
              ))}
            </details>
            <p>Private review only. No tests run or comments posted.</p>
          </>
        )
      )}
    </section>
  );
}
