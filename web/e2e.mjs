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
  const commit = "a".repeat(40);
  const models = {};
  const responses = {
    "/api/me/models": models,
    "/api/repositories/1/pulls": [
      {
        number: 2,
        title: "Handle empty input",
        author: "demo",
        head: "fix",
        base: "main",
        url: "https://github.com/example/workspace/pull/2",
      },
    ],
    "/api/repositories/1/pulls/2/review": {
      commit,
      summary: "Checked one line",
      tests: ["Run tests"],
      changed: 1,
      files: [
        { path: "app.py", added: 1, removed: 0, scanned: 1, editable: true },
      ],
      findings: [
        {
          path: "app.py",
          line: 2,
          severity: "Medium",
          message: "None comparison",
          suggestion: "Use is None.",
        },
      ],
    },
    "/api/repositories/1/coding/sources": { commit, paths: ["app.py"] },
    "/api/repositories/1/coding/patch": {
      commit,
      summary: "Updated",
      tests: [],
      diff: "+if x is None:",
    },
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
    if (path.startsWith("/api/me/models/")) {
      const purpose = path.split("/").pop();
      assert.equal(route.request().headers()["x-csrf-token"], "example");
      if (route.request().method() === "DELETE") delete models[purpose];
      else {
        const { provider, model, key } = route.request().postDataJSON();
        assert.equal(key, "example-fake-key");
        models[purpose] = { provider, model };
      }
      return route.fulfill({ json: { ok: true } });
    }
    if (!active) return route.fulfill({ status: 401, json: {} });
    if (path === "/api/issues/inbox") {
      const second = new URL(route.request().url()).searchParams.has("account");
      const group = second
        ? {
            id: 2,
            name: "team/server",
            installation: 3,
            repo_page: 1,
            items: [{ ...issues[0], title: "Server error" }],
            more: false,
          }
        : {
            id: 1,
            name: "example/workspace",
            installation: 2,
            repo_page: 1,
            items: issues.map((i) => ({
              ...i,
              estimate: analyses[i.number].estimate,
            })),
            more: true,
          };
      return route.fulfill({
        json: {
          groups: [group],
          count: 1,
          failed: [],
          next: second ? null : { account: 1 },
        },
      });
    }
    if (path === "/api/repositories/1/inbox")
      return route.fulfill({
        json: {
          id: 1,
          items: [{ ...issues[0], title: "Older bug", number: 77 }],
          more: false,
        },
      });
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
  await page.getByText("team/server #154").waitFor();
  assert.equal(
    await page.getByLabel("Repository", { exact: true }).inputValue(),
    "all",
  );
  assert.equal(await page.locator(".row").count(), 6);
  await page.getByText("Load older", { exact: false }).click();
  await page.getByText("Older bug", { exact: false }).waitFor();
  await page.getByPlaceholder("Search all issues").fill("team/server");
  await page.locator(".row button").first().click();
  assert.equal(await page.getByText("Create plan").count(), 0);
  await page.setViewportSize({ width: 390, height: 844 });
  assert(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  );
  await page.getByPlaceholder("Search all issues").fill("timeout");
  await page.locator(".row button").first().click();
  await page.getByText("Create plan").waitFor();
  await page.getByText("View repository issues").click();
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
  await page.getByRole("link", { name: "Pull requests" }).click();
  await page.getByText("Review changes").click();
  await page.getByText("app.py:2").waitFor();
  await page.getByText("Draft fix").click();
  const req = page.waitForRequest((r) => r.url().includes("/coding/patch"));
  await page.getByText("Generate patch").click();
  assert.equal((await req).postDataJSON().pull, 2);
  await page.getByText("Download patch").waitFor();
  assert(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  );
  await page.getByRole("link", { name: "Coding agent" }).click();
  await page.getByPlaceholder("Search by path").fill("app.py");
  await page.getByText("Generate patch").click();
  await page.getByText("Download patch").waitFor();
  await page.getByRole("link", { name: "Configure coding model" }).click();
  const general = page.getByRole("form", { name: "General AI" });
  const coding = page.getByRole("form", { name: "Coding agent" });
  await general.getByLabel("Provider").selectOption("groq");
  await general.getByLabel("Model ID").fill("test-model");
  await general.getByLabel("API key").fill("example-fake-key");
  await general.getByText("Save general model").click();
  await page.getByText("Using General AI · Groq · test-model").waitFor();
  assert.equal(await general.getByLabel("API key").inputValue(), "");
  await coding.getByLabel("API key").fill("example-fake-key");
  await coding.getByText("Save coding model").click();
  await coding.getByText("Remove key").waitFor();
  assert.equal(models.coding.provider, "gemini");
  page.once("dialog", (d) => d.accept());
  await coding.getByText("Remove key").click();
  await page.getByText("Saved key removed.").waitFor();
  assert(!models.coding);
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
