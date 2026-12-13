// Pilot feedback (roadmap E2): a thumb opens an optional note, both stay in this browser, and
// Settings → Feedback exports them as a JSON file only when the student asks. Mock API only.
import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";

const NOTE = "The calendar PDF link was the one I needed.";

async function askCalendar(page: Page) {
  await page.getByRole("button", { name: "Academic calendar" }).click();
  const answer = page.getByRole("article", { name: "Assistant answer" }).last();
  await expect(answer.getByRole("link", { name: /^Source 1:/ })).toBeVisible({ timeout: 15_000 });
  return answer;
}

async function exportFeedback(page: Page, openSettings: () => Promise<void>) {
  await openSettings();
  const dialog = page.getByRole("dialog", { name: "Settings" });
  await expect(dialog.getByRole("heading", { name: "Feedback", exact: true })).toBeVisible();
  const [download] = await Promise.all([page.waitForEvent("download"), dialog.getByRole("button", { name: "Export feedback" }).click()]);
  expect(download.suggestedFilename()).toMatch(/^campuspilot-feedback-\d{4}-\d{2}-\d{2}\.json$/);
  const path = await download.path();
  return { dialog, data: JSON.parse(await readFile(path, "utf8")) };
}

test("feedback: a thumb opens an optional note that is saved, survives a reload and can be taken back", async ({ page }) => {
  await page.goto("/");
  const answer = await askCalendar(page);

  await answer.getByRole("button", { name: "Good answer" }).click();
  await expect(answer.getByRole("button", { name: "Good answer" })).toHaveAttribute("aria-pressed", "true");
  const note = answer.getByLabel("What was useful? (optional)");
  await expect(note).toBeFocused();
  await note.fill(NOTE);
  await answer.getByRole("button", { name: "Save note" }).click();
  await expect(answer.getByText(`Your note: ${NOTE}`)).toBeVisible();

  // Kept in this browser with the chat (saved about 300 ms after a change), so it survives a reload.
  await expect.poll(() => page.evaluate(() => localStorage.getItem("campuspilot.conversations.v1") ?? "")).toContain(NOTE);
  await page.reload();
  // Reopen the chat from the sidebar (the suggestion card with the same label would send a new question).
  await page.getByRole("navigation", { name: "Conversations" }).getByRole("button", { name: "Academic calendar", exact: true }).click();
  const reopened = page.getByRole("article", { name: "Assistant answer" });
  await expect(reopened.getByText(`Your note: ${NOTE}`)).toBeVisible();

  // Pressing the same thumb again takes back the rating and its note.
  await reopened.getByRole("button", { name: "Good answer" }).click();
  await expect(reopened.getByRole("button", { name: "Good answer" })).toHaveAttribute("aria-pressed", "false");
  await expect(reopened.getByText("Your note:")).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => localStorage.getItem("campuspilot.conversations.v1") ?? "")).not.toContain(NOTE);
});

test("feedback: Skip keeps the rating without a note, and Escape cancels an edit", async ({ page }) => {
  await page.goto("/");
  const answer = await askCalendar(page);
  await answer.getByRole("button", { name: "Not helpful" }).click();
  await answer.getByRole("button", { name: "Skip" }).click();
  await expect(answer.getByRole("button", { name: "Not helpful" })).toHaveAttribute("aria-pressed", "true");
  await expect(answer.getByRole("button", { name: "Add a note" })).toBeVisible();

  await answer.getByRole("button", { name: "Add a note" }).click();
  const note = answer.getByLabel("What was wrong or missing? (optional)");
  await note.fill("draft that is not kept");
  await note.press("Escape");
  await expect(answer.getByRole("button", { name: "Add a note" })).toBeVisible();
  await expect(answer.getByText("Your note:")).toHaveCount(0);
});

test("feedback: local export holds the rating, note, question, answer and cited public sources", async ({ page }) => {
  await page.goto("/");
  const openSettings = () => page.getByRole("button", { name: "Settings", exact: true }).click();

  // Nothing rated yet: the export button is disabled.
  await openSettings();
  let dialog = page.getByRole("dialog", { name: "Settings" });
  await expect(dialog.getByTestId("feedback-count")).toHaveText("No rated answers yet");
  await expect(dialog.getByRole("button", { name: "Export feedback" })).toBeDisabled();
  await page.keyboard.press("Escape");

  const answer = await askCalendar(page);
  await answer.getByRole("button", { name: "Not helpful" }).click();
  await answer.getByLabel("What was wrong or missing? (optional)").fill("Needed the spring semester dates.");
  await answer.getByRole("button", { name: "Save note" }).click();

  const out = await exportFeedback(page, openSettings);
  dialog = out.dialog;
  await expect(dialog.getByTestId("feedback-count")).toHaveText("1 rated answer");
  const { data } = out;
  expect(data.format).toBe("campuspilot-feedback");
  expect(data.version).toBe(1);
  expect(data.mode).toBe("local");
  expect(data.entries).toHaveLength(1);
  const e = data.entries[0];
  expect(e.rating).toBe("down");
  expect(e.comment).toBe("Needed the spring semester dates.");
  expect(e.personal).toBe(false);
  expect(e.question).toBeTruthy();
  expect(e.answer).toContain("official academic calendar");
  expect(e.cited_sources.length).toBeGreaterThan(0);
  for (const s of e.cited_sources) expect(s.url).toMatch(/^https:\/\//);
});

test("feedback: hosted export of a Moodle answer keeps only the rating and note, never the deadlines", async ({ page }) => {
  await page.addInitScript(() => {
    if (!sessionStorage.getItem("campuspilot.llm.v1"))
      sessionStorage.setItem("campuspilot.llm.v1", JSON.stringify({ provider: "groq", key: "testkey_abcdefghijklmnopqrstuvwxyz123456" }));
  });
  await page.goto("/?mockHosted=1");
  await page.getByRole("button", { name: "What's due this week?" }).click();
  await expect(page.getByRole("region", { name: "Deadlines" })).toBeVisible({ timeout: 15_000 });
  const answer = page.getByRole("article", { name: "Assistant answer" });
  await answer.getByRole("button", { name: "Good answer" }).click();
  await answer.getByLabel("What was useful? (optional)").fill("Handy list.");
  await answer.getByRole("button", { name: "Save note" }).click();

  const { data } = await exportFeedback(page, () => page.getByTestId("provider-pill").click());
  expect(data.mode).toBe("hosted");
  expect(data.entries).toHaveLength(1);
  const e = data.entries[0];
  expect(e).toMatchObject({ rating: "up", comment: "Handy list.", answer_kind: "moodle", personal: true, question: null, answer: null, cited_sources: [] });
  const text = JSON.stringify(data);
  expect(text).not.toContain("deadlines in the next");
  expect(text).not.toContain("testkey_"); // the key is never part of the export
});
