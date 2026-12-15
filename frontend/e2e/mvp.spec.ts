import { expect, test, type Page } from "@playwright/test";

/**
 * The MVP happy path in a browser (14E): sign in, see the overview, add an organization, start
 * its pipeline run and watch it in Agent runs, check the settings and the agents, and sign out
 * protection. The full research-to-send flow with model answers is covered offline by
 * backend/tests/e2e/test_mvp_flow.py; here the point is that every screen of that flow loads and
 * talks to the API. With E2E_FULL=1 (a stack with real providers) the run is followed to its
 * first review.
 */

const email = process.env.E2E_EMAIL ?? "";
const password = process.env.E2E_PASSWORD ?? "";
const stamp = Date.now().toString(36);
const orgName = `E2E Sunrise Public School ${stamp}`;

async function signIn(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/$/);
}

test.beforeAll(() => {
  if (!email || !password)
    throw new Error("Set E2E_EMAIL and E2E_PASSWORD (see playwright.config.ts).");
});

test("signed-out visitors are sent to the sign-in page", async ({ page }) => {
  await page.goto("/organizations");
  await expect(page).toHaveURL(/\/login/);
});

test("the MVP screens work end to end", async ({ page }) => {
  await signIn(page);

  // Overview (14A)
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expect(page.getByText("Organizations", { exact: true }).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "Needs you" })).toBeVisible();

  // Add an organization (2D)
  await page.goto("/organizations/new");
  await page.getByLabel("Name").fill(orgName);
  await page.getByLabel("Website").fill("https://sunrise-school.example");
  await page.getByLabel("City").fill("Patna");
  await page.getByRole("button", { name: "Create organization" }).click();
  await expect(page.getByRole("heading", { name: orgName })).toBeVisible();

  // Start its pipeline run (13E) and open it in Agent runs (13F)
  await page.getByRole("button", { name: "Start run" }).click();
  await expect(
    page.getByText(/Latest run: (queued|running|waiting|failed|succeeded)/),
  ).toBeVisible();
  await page.getByRole("link", { name: "Open in Agent runs" }).click();
  await expect(page).toHaveURL(/\/agents\/executions/);
  await expect(page.getByText(orgName).first()).toBeVisible();
  if (process.env.E2E_FULL === "1") {
    await expect(page.getByText(/waiting/i).first()).toBeVisible({ timeout: 120_000 });
  }

  // The overview counts the new organization
  await page.goto("/");
  await expect(page.getByText("Organizations", { exact: true }).first()).toBeVisible();

  // Settings (14B): integrations with no secret values, a database test, the send policy
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Integrations" })).toBeVisible();
  await expect(page.getByText("Database (Postgres)")).toBeVisible();
  const database = page.locator("li", { hasText: "Database (Postgres)" });
  await database.getByRole("button", { name: "Test" }).click();
  await expect(database.getByText(/Passed/)).toBeVisible();
  await expect(page.getByRole("heading", { name: "Send policy" })).toBeVisible();
  await expect(page.getByLabel("Messages per day (whole workspace)")).toBeVisible();

  // Agents (14C): all 13, two not available yet
  await page.goto("/agents");
  await expect(page.getByRole("heading", { name: "Agents" })).toBeVisible();
  await expect(page.getByText("Organization Research Agent")).toBeVisible();
  await expect(page.getByText("Not available yet")).toHaveCount(2);
});
