import { Inbox, type Group } from "./Inbox";
import { Models } from "./Models";
import { PullRequests, PatchAgent } from "./Review";
import { createRoot } from "react-dom/client";
import { useState } from "react";
import {
  HashRouter,
  NavLink,
  useLocation,
  useNavigate,
} from "react-router-dom";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
  useMutation,
} from "@tanstack/react-query";
import {
  LayoutDashboard,
  FolderGit2,
  CircleDot,
  Workflow,
  Terminal,
  Settings,
  LogOut,
  Orbit,
  ArrowRight,
  TriangleAlert,
  Copy,
  Search,
  RefreshCw,
  GitBranch,
  GitPullRequest,
  Check,
  MessageSquare,
  ChevronRight,
  Activity,
  Box,
  ShieldCheck,
} from "lucide-react";
import "@fontsource-variable/inter";
import "./style.css";
import { Button as B } from "./components/ui/button";
import { filter, type Issue, type Analyses } from "./filter";

type Repo = {
  id: number;
  full_name: string;
  language: string;
  default_branch: string;
  description: string;
};
type Run = {
  id: string;
  status: string;
  number: number;
  trace: { node: string; at: number }[];
  url?: string;
  tests?: { exit_code: number; stdout: string; stderr: string };
  report?: { diff: string; summary: string; risks: string[]; security: string };
};
type Plan = Run & {
  result: {
    issue_summary: string;
    implementation_steps: string[];
    test_cases: string[];
    affected_files: string[];
    risks: string[];
    root_cause_hypotheses: {
      explanation: string;
      evidence: string;
      validation: string;
    }[];
  };
};
type Overview = {
  coding_enabled: boolean;
  tokens: number;
  usd: number | null;
  open: number;
  analyses: Analyses;
  duplicates: Record<
    string,
    { candidates: { number: number; similarity: number }[] }
  >;
  languages: Record<string, number>;
  plans: Plan[];
  runs: Run[];
  jobs: { status: string; kind: string; at: number }[];
  history: { at: number; total: number; changed: number }[];
  commit: string;
};
const qc = new QueryClient({
  defaultOptions: {
    queries: { retry: false, refetchOnWindowFocus: false, staleTime: 20000 },
  },
});
async function api<T>(url: string, method = "GET", csrf = ""): Promise<T> {
  const res = await fetch(url, { method, headers: { "X-CSRF-Token": csrf } });
  if (res.status === 401) throw Error("Sign in required");
  if (!res.ok) throw Error((await res.json()).detail || "Request failed");
  return res.json();
}
function useGet<T>(url: string, refresh = false) {
  return useQuery({
    queryKey: [url],
    queryFn: () => api<T>(url),
    enabled: !!url,
    refetchInterval: (query) =>
      refresh &&
      (query.state.data as Overview | undefined)?.jobs.some((j) =>
        ["queued", "running"].includes(j.status),
      )
        ? 10000
        : false,
  });
}
const menu = [
  ["Overview", LayoutDashboard],
  ["Repository", FolderGit2],
  ["Issues", CircleDot],
  ["Planner", Workflow],
  ["Coding agent", Terminal],
  ["Settings", Settings],
  ["Pull requests", GitPullRequest],
] as const;
function Brand() {
  return (
    <strong className="brand">
      <i>
        <Orbit />
      </i>
      IssuePilot <small>AI</small>
    </strong>
  );
}
function Login({ preview = false } = {}) {
  return (
    <main className="landing">
      <Brand />
      <div className="intro">
        <span className="eyebrow">GITHUB WORKSPACE</span>
        <h1>
          From open issue
          <br />
          to <em>reviewed plan.</em>
        </h1>
        <p>
          Explore your repositories, trace issues to relevant code and review
          each change before it ships.
        </p>
        <B asChild>
          <a href={preview ? "/dashboard-preview.png" : "/auth/github/login"}>
            {preview ? "Preview dashboard" : "Continue with GitHub"}{" "}
            <ArrowRight />
          </a>
        </B>
        <div className="safe">
          <ShieldCheck />{" "}
          {preview
            ? "Sample data · GitHub sign-in awaits API setup."
            : "You choose which repositories to connect."}
        </div>
      </div>
      <div className="sky" aria-hidden="true">
        <div className="orbit">
          <div className="planet" />
          <i />
          <b />
          <span />
        </div>
      </div>
    </main>
  );
}
function App() {
  const me = useGet<{ login: string; csrf: string; install_url: string }>(
    "/api/me",
  );
  const installs = useGet<{ id: number; owner: string }[]>(
    me.data ? "/api/installations" : "",
  );
  const [org, setOrg] = useState(0),
    [id, setId] = useState(0),
    [page, setPage] = useState(1),
    [rp, setRp] = useState(1);
  const go = useNavigate(),
    path = useLocation().pathname;
  const tab = menu.findIndex((_, i) => path === "/" + i);
  const section = tab < 0 ? 0 : tab;
  const [single, setSingle] = useState(false);
  const all = section === 2 && !single;
  const install = org || installs.data?.[0]?.id;
  const repos = useGet<Repo[]>(
    install
      ? "/api/repositories?installation_id=" + install + "&page=" + rp
      : "",
  );
  const repo = repos.data?.find((r) => r.id === id) || repos.data?.[0];
  const base = repo ? "/api/repositories/" + repo.id : "";
  const overview = useGet<Overview>(
    base && !all ? base + "/overview" : "",
    true,
  );
  const issues = useGet<Issue[]>(
    repo && !all
      ? "/api/issues/" + repo.full_name + "?per_page=10&page=" + page
      : "",
  );
  const [q, setQ] = useState(""),
    [priority, setPriority] = useState(""),
    [category, setCategory] = useState(""),
    [selected, select] = useState(0);
  const task = useMutation({
    mutationFn: async (url: string) =>
      api(url, url === "/api/me" ? "DELETE" : "POST", me.data?.csrf),
    onSuccess: (_, url) => {
      if (url === "/auth/logout" || url === "/api/me") {
        location.href = "/";
        location.reload();
        return;
      }
      if (url.startsWith("/api/planner/") && !url.includes("/runs/")) go("/3");
      if (url.startsWith("/api/coding/")) go("/4");
      qc.invalidateQueries();
    },
  });
  if (me.isPending) return <p className="p-10">Opening workspace…</p>;
  if (!me.data)
    return me.error.message === "GitHub setup pending" ? (
      <Login preview />
    ) : me.error.message === "Sign in required" ? (
      <Login />
    ) : (
      <p role="alert">Service unavailable. Reload to retry.</p>
    );
  const user = me.data,
    o = overview.data,
    a = o?.analyses || {},
    rows = Object.values(a);
  const busy = task.isPending;
  const action = (
    text: string,
    url: string,
    confirmText = "",
    secondary = false,
  ) => (
    <B
      variant={secondary ? "outline" : "default"}
      disabled={busy}
      onClick={() => {
        if (!confirmText || confirm(confirmText)) task.mutate(url);
      }}
    >
      {text}
    </B>
  );
  const error =
    task.error ||
    installs.error ||
    repos.error ||
    overview.error ||
    issues.error;
  const link = (
    <B asChild variant="outline">
      <a href={user.install_url}>
        Manage access <ArrowRight />
      </a>
    </B>
  );
  const stats = [
    ["Open issues", o?.open, CircleDot],
    [
      "High priority",
      rows.filter((x) => ["Critical", "High"].includes(x.estimate.priority))
        .length,
      TriangleAlert,
    ],
    [
      "Possible duplicates",
      new Set(
        Object.entries(o?.duplicates || {}).flatMap(([n, v]) =>
          v.candidates.map((c) => [n, String(c.number)].sort().join("-")),
        ),
      ).size,
      Copy,
    ],
    ["Plans", o?.plans.length, Workflow],
  ] as const;
  const query = "?repository_id=" + repo?.id;
  const list = filter(
    issues.data || [],
    a,
    section === 2 ? q : "",
    section === 2 ? priority : "",
    section === 2 ? category : "",
  );
  const reset = () => {
    setPage(1);
    select(0);
    task.reset();
  };
  const choose = (group: Group) => {
    setOrg(group.installation);
    setRp(group.repo_page);
    setId(group.id);
    setSingle(true);
    reset();
    setQ("");
    setPriority("");
    setCategory("");
  };
  return (
    <div className="shell">
      <aside>
        <Brand />
        <p className="eyebrow">WORKSPACE</p>
        <nav>
          {[0, 1, 2, 6, 3, 4, 5].map((i) => {
            const [label, Icon] = menu[i];
            return (
              <NavLink
                className={section === i ? "active" : ""}
                key={label}
                to={"/" + i}
              >
                <Icon />
                {label}
              </NavLink>
            );
          })}
        </nav>
        <footer>
          <i>{user.login[0].toUpperCase()}</i>
          <strong>{user.login}</strong>
          <button
            aria-label="Log out"
            onClick={() => task.mutate("/auth/logout")}
          >
            <LogOut />
          </button>
        </footer>
      </aside>
      <main className="workspace">
        <header>
          <FolderGit2 />
          <select
            aria-label="Repository"
            value={all ? "all" : repo?.id || ""}
            onChange={(e) => {
              if (e.target.value === "all") {
                setSingle(false);
                if (section !== 2) go("/2");
              } else {
                if (section === 2) setSingle(true);
                setId(+e.target.value);
              }
              setQ("");
              setPriority("");
              setCategory("");
              reset();
            }}
          >
            <option value="all">All repositories</option>
            {repos.data?.map((r) => (
              <option key={r.id} value={r.id}>
                {r.full_name}
              </option>
            ))}
          </select>
          <span className="ml-auto" />
          <button aria-label="Refresh" onClick={() => qc.invalidateQueries()}>
            <RefreshCw />
          </button>
        </header>
        <article>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h1>{menu[section][0]}</h1>
            {repo && !all && section < 3 && (
              <div className="actions">
                {action("Index repository", base + "/index", "", true)}
                {action(
                  "Analyze page",
                  "/api/analysis/" + repo.full_name + "?page=" + page,
                  "Analyze these issues? If General AI is configured, issue text will be sent to your provider.",
                )}
              </div>
            )}
          </div>
          {error && <p role="alert">{error.message}</p>}
          {busy && <p role="status">Processing request…</p>}
          {task.isSuccess && (
            <p role="status">
              <Check /> Request accepted. Job status updates automatically.
            </p>
          )}
          {section === 5 ? (
            <>
              <Models csrf={user.csrf} />
              <section>
                <h2>GitHub account</h2>
                <p>Signed in as {user.login}</p>
                <div className="actions">
                  {link}
                  <select
                    aria-label="Installation"
                    value={install}
                    onChange={(e) => {
                      setOrg(+e.target.value);
                      setRp(1);
                      setId(0);
                      reset();
                    }}
                  >
                    {installs.data?.map((i) => (
                      <option value={i.id} key={i.id}>
                        {i.owner}
                      </option>
                    ))}
                  </select>
                  <B
                    variant="outline"
                    disabled={rp <= 1}
                    onClick={() => setRp(rp - 1)}
                  >
                    Previous repositories
                  </B>
                  <B
                    variant="outline"
                    disabled={repos.data?.length !== 100}
                    onClick={() => setRp(rp + 1)}
                  >
                    More repositories
                  </B>
                </div>
                <hr />
                {action(
                  "Delete account",
                  "/api/me",
                  "Permanently delete your local account, indexes and history? This cannot be undone.",
                  true,
                )}
              </section>
            </>
          ) : all ? (
            <Inbox
              choose={choose}
              access={user.install_url}
              plan={(g, n) => (
                <B
                  disabled={busy}
                  onClick={() => {
                    if (
                      confirm(
                        "Create a plan for " +
                          g.name +
                          " #" +
                          n +
                          "? If General AI is configured, your provider receives issue details and code context.",
                      )
                    ) {
                      choose(g);
                      task.mutate(
                        "/api/planner/" + n + "?repository_id=" + g.id,
                      );
                    }
                  }}
                >
                  Create plan
                </B>
              )}
            />
          ) : !repo ? (
            <section>
              <h2>
                {repos.isFetching
                  ? "Loading repositories…"
                  : "Connect a repository"}
              </h2>
              <p>Install the GitHub App, then refresh this workspace.</p>
              {link}
            </section>
          ) : (
            <>
              <p className="meta">
                <GitBranch />
                {repo.default_branch} <span>·</span> {repo.language || "Mixed"}{" "}
                <span>·</span> {rows.length} issues analyzed
              </p>
              {section === 0 && (
                <div className="stats">
                  {stats.map(([name, count, Icon]) => (
                    <section key={name}>
                      <i>
                        <Icon />
                      </i>
                      <span>{name}</span>
                      <strong>{o ? count : "—"}</strong>
                    </section>
                  ))}
                </div>
              )}
              {section === 1 && (
                <section>
                  <h2>{repo.full_name}</h2>
                  <p>{repo.description}</p>
                  <p>
                    {o?.commit
                      ? "Indexed commit " + o.commit.slice(0, 10)
                      : "Index a snapshot to enable planning."}
                  </p>
                  <h3>Source files by language</h3>
                  {Object.entries(o?.languages || {}).map(([lang, n]) => (
                    <p key={lang}>
                      {lang} · {n}
                    </p>
                  ))}
                  <h3>Recorded AI usage</h3>
                  <p>
                    {o?.tokens ?? 0} tokens ·{" "}
                    {o?.usd == null
                      ? "Cost unavailable"
                      : "$" + o.usd.toFixed(4) + " estimated"}
                  </p>
                  <h3>Issue distribution</h3>
                  {["Critical", "High", "Medium", "Low"].map((p) => (
                    <p key={p}>
                      {p} ·{" "}
                      {rows.filter((x) => x.estimate.priority === p).length}
                    </p>
                  ))}
                </section>
              )}
              {(section === 2 || section === 0) && (
                <section className="issues">
                  <div className="bar">
                    <h2>{section === 0 ? "Recent issues" : "Open issues"}</h2>
                    {section === 0 ? (
                      <NavLink to="/2" onClick={() => setSingle(false)}>
                        View all <ChevronRight />
                      </NavLink>
                    ) : (
                      <div className="actions">
                        <label>
                          <Search />
                          <input
                            placeholder="Search this page"
                            value={q}
                            onChange={(e) => setQ(e.target.value)}
                          />
                        </label>
                        <select
                          aria-label="Priority"
                          value={priority}
                          onChange={(e) => setPriority(e.target.value)}
                        >
                          <option value="">All priorities</option>
                          {["Critical", "High", "Medium", "Low"].map((p) => (
                            <option key={p}>{p}</option>
                          ))}
                        </select>
                        <select
                          aria-label="Type"
                          value={category}
                          onChange={(e) => setCategory(e.target.value)}
                        >
                          <option value="">All types</option>
                          {[
                            ...new Set(rows.map((r) => r.estimate.category)),
                          ].map((p) => (
                            <option key={p}>{p}</option>
                          ))}
                        </select>
                      </div>
                    )}
                  </div>
                  {!list.length && (
                    <p className="p-6">
                      {issues.isFetching
                        ? "Loading issues…"
                        : "No open issues match this page."}
                    </p>
                  )}
                  {list.slice(0, section === 0 ? 5 : 10).map((i) => {
                    const e = a[i.number]?.estimate;
                    return (
                      <div className="row" key={i.number}>
                        <button
                          onClick={() =>
                            select(selected === i.number ? 0 : i.number)
                          }
                        >
                          <CircleDot />
                          <span className="grow">
                            {i.title}
                            <small>
                              #{i.number} · {i.author}{" "}
                              {e ? " · " + e.category : ""}
                            </small>
                          </span>
                          {e && (
                            <span className={"pill " + e.priority}>
                              {e.priority}
                            </span>
                          )}
                          <MessageSquare />
                          {i.comments}
                        </button>
                        {selected === i.number && (
                          <div className="details">
                            <p>{i.body}</p>
                            {e && (
                              <>
                                <h3>{e.summary}</h3>
                                <p>
                                  Estimated {e.complexity} ·{" "}
                                  {Math.round(e.confidence * 100)}%
                                  classification confidence
                                </p>
                                <p>
                                  {e.reasoning} {e.priority_reason}{" "}
                                  {e.uncertainty}
                                </p>
                                <p>
                                  {[...e.acceptance, ...e.missing].join(" · ")}
                                </p>
                                {o?.duplicates[i.number]?.candidates.map(
                                  (c) => (
                                    <p key={c.number}>
                                      Possible duplicate of #{c.number} ·{" "}
                                      {Math.round(c.similarity * 100)}% similar
                                    </p>
                                  ),
                                )}
                              </>
                            )}
                            <div className="actions">
                              <a href={i.html_url}>Open on GitHub</a>
                              {e &&
                                action(
                                  "Create plan",
                                  "/api/planner/" + i.number + query,
                                  "Create a plan? If General AI is configured, issue details and code context will be sent to your provider.",
                                )}
                            </div>
                          </div>
                        )}
                      </div>
                    );
                  })}
                  {section === 2 && (
                    <div className="bar">
                      <B
                        disabled={page === 1}
                        variant="outline"
                        onClick={() => setPage(page - 1)}
                      >
                        Previous
                      </B>
                      Page {page}
                      <B variant="outline" onClick={() => setPage(page + 1)}>
                        Next
                      </B>
                    </div>
                  )}
                </section>
              )}
              {(section === 0 || section === 1) && (
                <div className="twocol">
                  <section>
                    <h2>
                      <Activity /> Analysis history
                    </h2>
                    {!o?.history.length && (
                      <p>Analyze a page of issues to start your history.</p>
                    )}
                    {o?.history.slice(0, 5).map((r) => (
                      <p key={r.at}>
                        {r.changed} of {r.total} updated ·{" "}
                        {new Date(r.at * 1000).toLocaleString()}
                      </p>
                    ))}
                  </section>
                  <section>
                    <h2>
                      <Box /> Worker activity
                    </h2>
                    {!o?.jobs.length && <p>No queued jobs.</p>}
                    {o?.jobs.slice(0, 5).map((j) => (
                      <p key={j.at}>
                        {j.kind} · {j.status} ·{" "}
                        {new Date(j.at * 1000).toLocaleString()}
                      </p>
                    ))}
                  </section>
                </div>
              )}
              {section === 3 &&
                (!o?.plans.length ? (
                  <section>
                    Analyze an issue and index the repository, then create a
                    plan in Issues.
                  </section>
                ) : (
                  o.plans.map((p) => (
                    <section key={p.id}>
                      <h2>
                        #{p.number} {p.result.issue_summary}
                      </h2>
                      <p>{p.status}</p>
                      {p.result.root_cause_hypotheses.map((h) => (
                        <div key={h.explanation}>
                          <h3>Hypothesis</h3>
                          <p>{h.explanation}</p>
                          <pre>{h.evidence}</pre>
                          <p>{h.validation}</p>
                        </div>
                      ))}
                      {Object.entries({
                        Files: p.result.affected_files,
                        Steps: p.result.implementation_steps,
                        Tests: p.result.test_cases,
                        Risks: p.result.risks,
                      }).map(([k, v]) => (
                        <div key={k}>
                          <h3>{k}</h3>
                          {v?.map((s, i) => (
                            <p key={i}>
                              {i + 1}. {s}
                            </p>
                          ))}
                        </div>
                      ))}
                      <div className="actions">
                        {p.status === "pending" && (
                          <>
                            {action(
                              "Approve plan",
                              "/api/planner/runs/" + p.id + "/approve" + query,
                            )}
                            {action(
                              "Reject",
                              "/api/planner/runs/" + p.id + "/reject" + query,
                              "",
                              true,
                            )}
                          </>
                        )}
                        {p.status === "approved" && !o.coding_enabled && (
                          <NavLink
                            to="/4"
                            state={{ instruction: p.result.issue_summary }}
                          >
                            Draft patch
                          </NavLink>
                        )}
                        {p.status === "approved" &&
                          o.coding_enabled &&
                          !o.runs.some((r) => r.id === p.id) &&
                          action(
                            "Start coding",
                            "/api/coding/" + p.id + "/start" + query,
                            "Send approved source to the configured model and queue isolated tests?",
                          )}
                      </div>
                    </section>
                  ))
                ))}
              {section === 6 && (
                <PullRequests key={base} base={base} csrf={user.csrf} />
              )}
              {section === 4 && (
                <PatchAgent key={base} base={base} csrf={user.csrf} />
              )}
              {section === 4 &&
                (!o?.runs.length
                  ? null
                  : o.runs.map((r) => {
                      const url = "/api/coding/" + r.id + "/";
                      return (
                        <section key={r.id}>
                          <h2>
                            Issue #{r.number} · {r.status}
                          </h2>
                          <p>{r.trace.map((t) => t.node).join(" → ")}</p>
                          {r.report && (
                            <>
                              <p>{r.report.summary}</p>
                              <pre>{r.report.diff}</pre>
                              <p>
                                {r.report.security} {r.report.risks.join(" ")}
                              </p>
                            </>
                          )}
                          {r.tests && (
                            <pre>
                              Exit {r.tests.exit_code}
                              {"\n"}
                              {r.tests.stdout}
                              {r.tests.stderr}
                            </pre>
                          )}
                          <div className="actions">
                            {r.status === "review" &&
                              action("Approve diff", url + "approve" + query)}
                            {r.status === "approved" &&
                              action(
                                "Create draft PR",
                                url + "create-draft-pr" + query,
                                "Publish this reviewed diff to GitHub?",
                              )}
                            {r.url ? (
                              <a href={r.url}>Open draft PR</a>
                            ) : (
                              r.status !== "cancelled" &&
                              action(
                                "Cancel",
                                url + "cancel" + query,
                                "Discard staged changes?",
                                true,
                              )
                            )}
                          </div>
                        </section>
                      );
                    }))}
            </>
          )}
        </article>
      </main>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(
  <QueryClientProvider client={qc}>
    <HashRouter>
      {import.meta.env.VITE_PREVIEW_ONLY === "true" ? (
        <Login preview />
      ) : (
        <App />
      )}
    </HashRouter>
  </QueryClientProvider>,
);
