import { expect, test, type Page } from "@playwright/test";

const apiOrigin = process.env.PRISM_BROWSER_API_ORIGIN ?? "http://127.0.0.1:8000";

const sample = {
  id: "22222222-2222-4222-8222-222222222222", title: "CSS short", duration_seconds: 120,
  status: "ready", current_step: null, error: null, transcript_state: "present",
  visual_state: "ready", visual_error: null,
  created_at: "2026-12-13T00:00:00Z", updated_at: "2026-12-13T00:00:00Z",
};

async function mockApi(page: Page, demo: boolean, videos: object[] = []) {
  await page.route(`${apiOrigin}/demo`, (route) => route.fulfill({
    json: { demo_mode: demo, daily_research_runs: demo ? 10 : null, ready_videos: 6 },
  }));
  await page.route(`${apiOrigin}/videos`, (route) => route.fulfill({ json: videos }));
  await page.route(`${apiOrigin}/collections`, (route) => route.fulfill({ json: [] }));
}

test("hosted demo explains its limits and links credits and source", async ({ page }) => {
  await mockApi(page, true);
  await page.goto("/");

  const banner = page.getByRole("region", { name: "Demo notice" });
  await expect(banner).toContainText(
    "Demo: 6 sample videos. Uploads are off, and anything you save resets nightly. "
    + "The research agent is limited to 10 runs a day.",
  );
  await expect(banner.getByRole("link", { name: "Credits" })).toHaveAttribute("href", "/credits");
  await expect(banner.getByRole("link", { name: "GitHub" }))
    .toHaveAttribute("href", "https://github.com/saranggk/prism");
  await expect(page.getByText("Hosted demo", { exact: true })).toBeVisible();
});

test("hosted demo has no way to upload a video", async ({ page }) => {
  await mockApi(page, true);
  await page.goto("/");

  await expect(page.getByRole("region", { name: "Demo notice" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Add a tutorial or demo" })).toHaveCount(0);
  const library = page.getByRole("region", { name: "Videos", exact: true });
  await expect(library.getByText("No sample videos are available right now.")).toBeVisible();
  await expect(library.locator("input[type=file]")).toHaveCount(0);
});

test("local use shows the upload form and no demo notice", async ({ page }) => {
  await mockApi(page, false);
  await page.goto("/");

  await expect(page.getByRole("heading", { name: "Add a tutorial or demo" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Demo notice" })).toHaveCount(0);
  await expect(page.getByText("Local workspace", { exact: true })).toBeVisible();
});

test("hosted demo says when today's research runs are used up", async ({ page }) => {
  await mockApi(page, true, [sample]);
  await page.route(`${apiOrigin}/research-runs`, (route) => route.fulfill({
    status: 429,
    json: { detail: "Today's demo research runs are used up. Please try again tomorrow." },
  }));
  await page.goto("/");
  await page.evaluate(() => window.localStorage.clear());

  const panel = page.getByRole("region", { name: "Ask across your videos" });
  await panel.getByLabel("Research question").fill("Where are selectors explained?");
  await panel.locator(".video-filters input[type=checkbox]").first().check();
  await panel.getByRole("button", { name: /^Start research/ }).click();

  await expect(panel.getByRole("alert"))
    .toHaveText("Today's demo research runs are used up. Please try again tomorrow.");
});

test("credits list every sample video's source and license", async ({ page }) => {
  await page.goto("/credits");

  await expect(page.getByRole("heading", { name: "Credits", level: 1 })).toBeVisible();
  const entries = page.getByRole("article");
  await expect(entries).toHaveCount(6);

  const css = entries.filter({ hasText: "CS50 short: CSS" });
  await expect(css).toContainText("cs50-css-captioned");
  await expect(css).toContainText("CS50, Harvard University; presented by Doug Lloyd");
  await expect(css.getByRole("link", { name: "CC BY-NC-SA 4.0" }))
    .toHaveAttribute("href", "https://cs50.harvard.edu/x/2025/license/");
  await expect(css.getByRole("link", { name: "Source" }))
    .toHaveAttribute("href", "https://cs50.harvard.edu/x/2025/shorts/css/");

  const mentor = entries.filter({ hasText: "Open Digital Mentor product demo" });
  await expect(mentor.getByRole("link", { name: "CC BY-SA 4.0" }))
    .toHaveAttribute("href", "https://creativecommons.org/licenses/by-sa/4.0/");

  await expect(page.getByText("These licenses cover the videos only, not Prism's source code."))
    .toBeVisible();
  await expect(page.getByRole("link", { name: /Back to Prism/ })).toHaveAttribute("href", "/");
});
