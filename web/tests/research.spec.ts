import { expect, test, type Page } from "@playwright/test";

const apiOrigin = process.env.PRISM_BROWSER_API_ORIGIN ?? "http://127.0.0.1:8000";
const videoId = process.env.PRISM_BROWSER_VIDEO_ID;

type Status = "queued" | "running" | "completed" | "insufficient_evidence" | "failed" | "cancelled";

function run(status: Status, extra: Record<string, unknown> = {}) {
  return {
    id: "11111111-1111-4111-8111-111111111111", question: "Where do they save the settings?",
    video_ids: [videoId], status, model: "claude-sonnet-5-5", steps: [], summary: null, items: [],
    usage: { model_turns: 3, searches: 1, inspections: 1, estimated_cost_usd: 0.012, duration_seconds: 21 },
    error: null, collection_id: null, created_at: "2026-12-08T00:00:00Z", updated_at: "2026-12-08T00:00:00Z",
    ...extra,
  };
}

const draft = () => run("completed", {
  summary: "The save step is spoken and visible.",
  steps: [
    { kind: "search", label: "Searched transcripts for “save settings”", detail: "1 candidate" },
    { kind: "inspect", label: "Inspected Source at 0:12", detail: "1 transcript segment, 1 frame" },
    { kind: "check", label: "Validated the draft", detail: "1 source-backed moment(s)" },
  ],
  items: [{
    video_id: videoId, video_title: "Source video", start_seconds: 10, end_seconds: 14,
    reason: "The narrator says to click save.", evidence: ["frame", "transcript"],
    playback_url: `/videos/${videoId}/media`,
    sources: [
      { kind: "segment", ordinal: 3, start_seconds: 10, end_seconds: 14, text: "Click save to store your settings", frame_url: null },
      { kind: "frame", ordinal: 0, start_seconds: 12, end_seconds: 12, text: null, frame_url: `/videos/${videoId}/frames/0` },
    ],
  }],
});

async function mockRuns(page: Page, sequence: object[]) {
  const posts: unknown[] = [];
  let polls = 0;
  await page.route(`${apiOrigin}/research-runs`, async (route) => {
    posts.push(route.request().postDataJSON());
    await route.fulfill({ status: 201, json: run("queued") });
  });
  await page.route(`${apiOrigin}/research-runs/*`, async (route) => {
    await route.fulfill({ json: sequence[Math.min(polls++, sequence.length - 1)] });
  });
  return posts;
}

async function startRun(page: Page) {
  await page.goto("/");
  await page.evaluate(() => window.localStorage.clear());
  const panel = page.getByRole("region", { name: "Ask across your videos" });
  await panel.getByLabel("Research question").fill("Where do they save the settings?");
  await panel.locator(".video-filters input[type=checkbox]").first().check();
  await panel.getByRole("button", { name: /^Start research/ }).click();
  return panel;
}

test("reviews, edits, and explicitly saves a sourced draft", async ({ page }) => {
  test.skip(!videoId, "Set PRISM_BROWSER_VIDEO_ID to a ready local video");
  const posts = await mockRuns(page, [run("running", { steps: draft().steps.slice(0, 1) }), draft()]);
  let saved: unknown = null;
  await page.route(`${apiOrigin}/research-runs/*/collection`, async (route) => {
    saved = route.request().postDataJSON();
    await route.fulfill({ status: 201, json: {
      id: "22222222-2222-4222-8222-222222222222", title: "Save step", created_at: "2026-12-08T00:00:00Z",
      updated_at: "2026-12-08T00:00:00Z", items: [{ id: "33333333-3333-4333-8333-333333333333", video_id: videoId,
        video_title: "Source video", start_seconds: 9, end_seconds: 15, note: "Edited", position: 0,
        playback_url: `/videos/${videoId}/media` }],
    } });
  });
  const panel = await startRun(page);
  expect(posts).toHaveLength(1);
  await expect(panel.getByText("Searched transcripts for “save settings”")).toBeVisible();
  await expect(panel.getByText("The save step is spoken and visible.")).toBeVisible();
  await expect(panel.getByText("This draft is not saved.", { exact: false })).toBeVisible();
  await expect(panel.getByText("“Click save to store your settings”")).toBeVisible();
  await expect(panel.getByRole("img", { name: "Cited frame at 0:12" })).toBeVisible();
  expect(saved).toBeNull();

  const item = panel.locator(".collection-item").first();
  await item.getByRole("button", { name: "Inspect evidence" }).click();
  await expect(page.getByRole("region", { name: "Evidence from Source video" })).toBeVisible();
  await item.getByLabel("Start (m:ss)").fill("0:09");
  await item.getByLabel("End (m:ss)").fill("0:15");
  await item.getByLabel("Note").fill("Edited");
  await panel.getByLabel("Collection name").fill("Save step");
  await panel.getByRole("button", { name: "Save as collection" }).click();
  await expect(panel.getByText("Saved as “Save step” with 1 moment.", { exact: false })).toBeVisible();
  expect(saved).toEqual({ title: "Save step", items: [{ video_id: videoId, start_seconds: 9, end_seconds: 15, note: "Edited" }] });
  await expect(panel.getByRole("button", { name: "Saved" })).toBeDisabled();
});

test("shows an honest no-evidence result and restores it after refresh", async ({ page }) => {
  test.skip(!videoId, "Set PRISM_BROWSER_VIDEO_ID to a ready local video");
  await mockRuns(page, [run("insufficient_evidence", { summary: "No CSV export appears in this demo." })]);
  const panel = await startRun(page);
  await expect(panel.getByRole("heading", { name: "Not enough evidence" })).toBeVisible();
  await expect(panel.getByText("No CSV export appears in this demo.")).toBeVisible();
  await expect(panel.getByRole("button", { name: "Save as collection" })).toHaveCount(0);
  await expect(panel.getByText(/3 model turns · 1 searches · 1 inspections · 21 s · about \$0\.012/)).toBeVisible();

  await page.reload();
  await expect(page.getByRole("region", { name: "Ask across your videos" }).getByText("No CSV export appears in this demo.")).toBeVisible();
});

test("cancels a running run and reports failures without saving", async ({ page }) => {
  test.skip(!videoId, "Set PRISM_BROWSER_VIDEO_ID to a ready local video");
  let cancelled = false;
  await page.route(`${apiOrigin}/research-runs`, (route) => route.fulfill({ status: 201, json: run("running") }));
  await page.route(`${apiOrigin}/research-runs/*`, (route) => route.fulfill({ json: run(cancelled ? "cancelled" : "running") }));
  await page.route(`${apiOrigin}/research-runs/*/cancel`, (route) => {
    cancelled = true;
    return route.fulfill({ json: run("cancelled") });
  });
  const panel = await startRun(page);
  await panel.getByRole("button", { name: "Cancel run" }).click();
  await expect(panel.getByText("Run cancelled. No collection was changed.")).toBeVisible();

  await page.unrouteAll();
  await mockRuns(page, [run("failed", { error: "The worker has no valid Anthropic credentials." })]);
  await panel.getByRole("button", { name: /^Start research/ }).click();
  await expect(panel.getByRole("alert")).toContainText("The worker has no valid Anthropic credentials. No collection was changed.");
});
