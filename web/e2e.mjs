import { chromium } from "@playwright/test";
import assert from "node:assert/strict";
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM || undefined,
});
try {
  const page = await browser.newPage({
    viewport: { width: 1440, height: 900 },
  });
  page.setDefaultTimeout(6000);
  const base = process.env.BASE_URL || "http://localhost:4173";
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  let active = false;
  const issues = [
    "Login fails after session timeout",
    "Add support for project templates",
    "Improve keyboard navigation in search",
    "Correct install guide for Windows",
    "Slow dashboard loading on large projects",
  ].map((title, i) => ({
    title,
    author: ["mira", "alex", "jules", "lena", "sam"][i],
    number: 154 - i,
    labels: [],
    comments: [4, 2, 5, 1, 2][i],
    body: "Sample issue for interface testing.",
  }));
  const analyses = Object.fromEntries(
    issues.map((i, n) => [
      i.number,
      {
        issue: i,
        estimate: {
          category: [
            "Bug",
            "Feature Request",
            "Enhancement",
            "Documentation",
            "Performance",
          ][n],
          priority: ["High", "Medium", "Medium", "Low", "High"][n],
          complexity: "Medium",
          acceptance: [],
          missing: [],
          confidence: 0.82,
        },
      },
    ]),
  );
  const repo = {
    id: 1,
    full_name: "example / workspace",
    language: "TypeScript",
    default_branch: "main",
  };
  const responses = {
    "/api/me": { login: "demo", csrf: "example" },
    "/api/installations": [{ id: 2, owner: "example" }],
    "/api/repositories": [repo],
    "/api/repositories/1/overview": {
      analyses,
      open: 5,
      duplicates: {},
      history: [{ total: 5, changed: 5, at: 1743465600 }],
      plans: [],
      runs: [],
      languages: {},
      jobs: [{ kind: "index", status: "complete", at: 1743465600 }],
    },
  };
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (!active) return route.fulfill({ status: 401, json: {} });
    return route.fulfill({
      json: path.includes("/issues/") ? issues : responses[path] || {},
    });
  });
  await page.goto(base);
  await page.getByText("Continue with GitHub").waitFor();
  await page.screenshot({ path: "../docs/signin.png" });
  active = true;
  await page.reload();
  await page.getByText(issues[0].title, { exact: false }).waitFor();
  await page.screenshot({ path: "../docs/dashboard.png" });
  await page.getByText("View all").click();
  await page.getByPlaceholder("Search this page").fill("timeout");
  assert.equal(await page.locator(".row").count(), 1);
  await page.locator(".row button").first().click();
  await page.getByText("Create plan").waitFor();
  await page.setViewportSize({ width: 390, height: 844 });
  assert(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  );
  assert.deepEqual(errors, []);
  console.log("Browser smoke test passed");
} finally {
  await browser.close();
}
