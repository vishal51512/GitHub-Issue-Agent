import { useEffect, useState } from "react";
import { useInfiniteQuery, useQueries } from "@tanstack/react-query";
import { CircleDot, MessageSquare, Search } from "lucide-react";
import { Button as B } from "./components/ui/button";
import type { Issue, Estimate } from "./filter";

type Entry = Issue & { updated_at: string; estimate?: Estimate };
export type Group = {
  id: number;
  name: string;
  installation: number;
  repo_page: number;
  items: Entry[];
  more: boolean;
};
type Batch = {
  groups: Group[];
  failed: string[];
  count: number;
  next: Record<string, string> | null;
};
async function get<T>(url: string, signal: AbortSignal): Promise<T> {
  const res = await fetch(url, { signal });
  const data = await res.json().catch(() => null);
  if (!res.ok || !data)
    throw Error(data?.detail || "Could not load issues. Try refreshing.");
  return data;
}
export function Inbox({
  choose,
  plan,
  access,
}: {
  choose: (g: Group) => void;
  plan: (g: Group, n: number) => React.ReactNode;
  access: string;
}) {
  const [selected, select] = useState("");
  const [q, search] = useState("");
  const [priority, setPriority] = useState("");
  const [category, setCategory] = useState("");
  const [limit, show] = useState(30);
  const feed = useInfiniteQuery({
    queryKey: ["inbox"],
    initialPageParam: "/api/issues/inbox",
    queryFn: ({ pageParam, signal }) => get<Batch>(pageParam, signal),
    getNextPageParam: (last) =>
      last.next
        ? "/api/issues/inbox?" + new URLSearchParams(last.next)
        : undefined,
    gcTime: 0,
    retry: false,
  });
  const { hasNextPage, isFetching, isError, fetchNextPage } = feed;
  useEffect(() => {
    if (hasNextPage && !isFetching && !isError) void fetchNextPage();
  }, [hasNextPage, isFetching, isError, fetchNextPage, feed.data]);
  const pages = feed.data?.pages ?? [];
  const groups = pages.flatMap((p) => p.groups);
  const failed = pages.flatMap((p) => p.failed);
  const [requests, load] = useState<{ id: number; page: number }[]>([]);
  const older = useQueries({
    queries: requests
      .filter((r) => groups.some((g) => g.id === r.id))
      .map((r) => ({
        queryKey: ["older", r.id, r.page],
        queryFn: ({ signal }: { signal: AbortSignal }) =>
          get<Group>(
            "/api/repositories/" + r.id + "/inbox?page=" + r.page,
            signal,
          ),
        gcTime: 0,
        retry: false,
      })),
  });
  const more = groups.map((g) => {
    const extra = older.flatMap((r) => (r.data?.id === g.id ? [r.data] : []));
    return {
      ...g,
      items: [...g.items, ...extra.flatMap((p) => p.items)],
      more: extra.at(-1)?.more ?? g.more,
      page: extra.length + 2,
    };
  });
  // Older pages are fetched explicitly to avoid draining GitHub quotas on large projects.
  const entries = new Map<string, { item: Entry; group: Group }>();
  for (const g of more)
    for (const item of g.items)
      entries.set(g.id + "-" + item.number, { group: g, item });
  const items = [...entries.values()].sort((a, b) =>
    (b.item.updated_at || "").localeCompare(a.item.updated_at || ""),
  );
  const filtered = items.filter(
    ({ item: i, group: g }) =>
      [g.name, i.title, i.author, "#" + i.number, ...i.labels]
        .join(" ")
        .toLowerCase()
        .includes(q.toLowerCase().trim()) &&
      (!priority || priority === i.estimate?.priority) &&
      (!category || category === i.estimate?.category),
  );
  const count = pages.reduce((sum, p) => sum + p.count, 0);
  return (
    <section className="issues inbox">
      <div className="bar">
        <h2>Open issues</h2>
        <a href={access}>Manage access ↗</a>
      </div>
      <div className="bar">
        <span>
          {filtered.length} of {items.length} loaded · {count} repositories
          checked
        </span>
        <div className="actions">
          <label>
            <Search />
            <input
              placeholder="Search all issues"
              aria-label="Search issues or repositories"
              value={q}
              onChange={(e) => {
                search(e.target.value);
                show(30);
              }}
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
              ...new Set(
                items
                  .map(({ item }) => item.estimate?.category)
                  .filter(Boolean),
              ),
            ].map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
        </div>
      </div>
      {isFetching && <p className="p-4">Checking connected repositories…</p>}
      {feed.error && (
        <p role="alert">
          {feed.error.message}{" "}
          <B
            variant="outline"
            onClick={() =>
              feed.isFetchNextPageError ? feed.fetchNextPage() : feed.refetch()
            }
          >
            Retry
          </B>
        </p>
      )}
      {!!failed.length && (
        <p role="alert">
          Could not read {failed.join(", ")}. Check access and refresh.
        </p>
      )}
      {!filtered.length && !isFetching && !feed.error && (
        <p className="p-6">
          {count === 0
            ? "Connect repositories using Manage access."
            : items.length
              ? "No loaded issues match your filters."
              : "No open issues found in the results loaded so far."}
        </p>
      )}
      {filtered.slice(0, limit).map(({ item: i, group: g }) => {
        const key = g.id + "-" + i.number;
        const e = i.estimate;
        return (
          <div key={key} className="row">
            <button
              aria-expanded={selected === key}
              onClick={() => select(selected === key ? "" : key)}
            >
              <CircleDot />
              <span className="grow">
                {i.title}
                <small>
                  <strong>
                    {g.name} #{i.number}
                  </strong>{" "}
                  · {i.author || "Unknown"} {e && " · " + e.category}
                </small>
              </span>
              {e && <span className={"pill " + e.priority}>{e.priority}</span>}
              <MessageSquare />
              {i.comments}
            </button>
            {selected === key && (
              <div className="details">
                <p>{i.body}</p>
                {e && (
                  <>
                    <h3>{e.summary}</h3>
                    <p>
                      Estimated {e.complexity} · {e.reasoning}
                    </p>
                  </>
                )}
                <div className="actions">
                  <a href={i.html_url}>Open on GitHub</a>
                  <B variant="outline" onClick={() => choose(g)}>
                    View repository issues
                  </B>
                  {e && plan(g, i.number)}
                </div>
              </div>
            )}
          </div>
        );
      })}
      {limit < filtered.length && (
        <div className="bar">
          <B onClick={() => show(limit + 30)}>Show more issues</B>
        </div>
      )}
      {older.map(
        (r, i) =>
          r.error && (
            <p role="alert" key={i}>
              {r.error.message}
              <B onClick={() => r.refetch()}>Retry</B>
            </p>
          ),
      )}
      {more.some((g) => g.more) && (
        <div className="bar">
          <span>More activity available</span>
          <div className="actions">
            {more
              .filter((g) => g.more)
              .map((g) => (
                <B
                  key={g.id}
                  variant="outline"
                  disabled={requests.some(
                    (r) => r.id === g.id && r.page === g.page,
                  )}
                  onClick={() =>
                    load([...requests, { id: g.id, page: g.page }])
                  }
                >
                  Load older · {g.name}
                </B>
              ))}
          </div>
        </div>
      )}
    </section>
  );
}
