import { expect, test, type Page } from "@playwright/test";

// ROADMAP B3: the per-answer debug trace (local mode only, behind Settings -> Developer).

async function openSettings(page: Page) {
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Settings" });
  await expect(dialog).toBeVisible();
  return dialog;
}

async function askCalendar(page: Page) {
  await page.getByRole("button", { name: "Academic calendar" }).click();
  const answer = page.getByRole("article", { name: "Assistant answer" });
  await expect(answer.getByRole("link", { name: /^Source 1:/ })).toBeVisible({ timeout: 15_000 });
  return answer;
}

test("debug trace is off by default: no trace under the answer", async ({ page }) => {
  await page.goto("/");
  const answer = await askCalendar(page);
  await expect(answer.getByRole("button", { name: /Debug trace/ })).toHaveCount(0);
});

test("debug toggle shows tools, ranked chunks and scores, and is never saved with the chat", async ({ page }) => {
  await page.goto("/");
  const dialog = await openSettings(page);
  const toggle = dialog.getByRole("switch", { name: "Show debug trace" });
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-checked", "true");
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();

  const answer = await askCalendar(page);
  const trace = answer.getByRole("region", { name: "Debug trace" });
  const header = trace.getByRole("button", { name: /Debug trace/ });
  await expect(header).toContainText("1 tool · 2 chunks · 2 cited");
  await expect(header).toHaveAttribute("aria-expanded", "false");
  await header.click();
  await expect(header).toHaveAttribute("aria-expanded", "true");

  await expect(trace.getByText("The model chose the tools")).toBeVisible();
  const tools = trace.getByRole("list", { name: "Tools called" });
  await expect(tools.getByText("search_campus_docs")).toBeVisible();
  await expect(tools.getByText(/query=/)).toBeVisible();

  const table = trace.getByRole("table", { name: "Retrieved chunks" });
  const rows = table.locator("tbody tr");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toContainText("S1");
  await expect(rows.nth(0)).toContainText("9.500");
  await expect(rows.nth(0).getByLabel("cited")).toBeVisible();
  await expect(rows.nth(1)).toContainText("S2");

  // The trace stays in memory: the saved chat has no trace, and the switch survives a reload.
  await page.waitForTimeout(600); // conversations are saved 300 ms after a change
  const saved = await page.evaluate(() => localStorage.getItem("campuspilot.conversations.v1") ?? "");
  expect(saved).toContain("official academic calendar");
  expect(saved).not.toContain("tool_index");
  await page.reload();
  const again = await openSettings(page);
  await expect(again.getByRole("switch", { name: "Show debug trace" })).toHaveAttribute("aria-checked", "true");
});

test("trace view fits a phone screen without page-wide horizontal scroll", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("campuspilot.debugTrace.v1", "1"));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  const answer = await askCalendar(page);
  await answer.getByRole("button", { name: /Debug trace/ }).click();
  await expect(answer.getByRole("table", { name: "Retrieved chunks" })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});

test("hosted Settings has no debug switch, and a hosted chat never gets a trace", async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem("campuspilot.debugTrace.v1", "1");
    sessionStorage.setItem("campuspilot.llm.v1", JSON.stringify({ provider: "groq", key: "testkey_abcdefghijklmnopqrstuvwxyz123456" }));
  });
  await page.goto("/?mockHosted=1");
  await page.getByTestId("provider-pill").click();
  const dialog = page.getByRole("dialog", { name: "Settings" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("switch", { name: "Show debug trace" })).toHaveCount(0);
  await page.keyboard.press("Escape");

  const answer = await askCalendar(page);
  await expect(answer.getByRole("region", { name: "Debug trace" })).toHaveCount(0);
});
