export type Issue = {
  number: number;
  title: string;
  body: string | null;
  author: string;
  labels: string[];
  comments: number;
  html_url: string;
};
export type Estimate = {
  priority: string;
  category: string;
  complexity: string;
  summary: string;
  reasoning: string;
  priority_reason: string;
  uncertainty: string;
  acceptance: string[];
  missing: string[];
  confidence: number;
};
export type Analyses = Record<string, { estimate: Estimate; issue: Issue }>;
export function filter(
  items: Issue[],
  rows: Analyses,
  q: string,
  priority: string,
  category: string,
) {
  const rank = (i: Issue) =>
    ["Critical", "High", "Medium", "Low", undefined].indexOf(
      rows[i.number]?.estimate.priority,
    );
  return items
    .filter((i) => {
      const e = rows[i.number]?.estimate;
      return (
        [i.title, i.author, i.number, ...i.labels]
          .join(" ")
          .toLowerCase()
          .includes(q.toLowerCase()) &&
        (!priority || e?.priority === priority) &&
        (!category || e?.category === category)
      );
    })
    .sort((a, b) => rank(a) - rank(b));
}
