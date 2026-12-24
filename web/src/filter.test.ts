import { test, expect } from "vitest";
import { filter, type Issue, type Analyses } from "./filter";
test("filters a page and sorts by priority", () => {
  const items = [
    { number: 1, title: "slow", labels: [] },
    { number: 2, title: "broken", labels: ["web"] },
  ] as Issue[];
  const analyses = {
    1: { estimate: { priority: "Low" } },
    2: { estimate: { category: "Bug", priority: "High" } },
  } as unknown as Analyses;
  expect(filter(items, analyses, "", "", "")[0].number).toBe(2);
  expect(filter(items, analyses, "WEB", "High", "Bug")).toHaveLength(1);
  expect(filter(items, analyses, "", "Critical", "")).toHaveLength(0);
});
