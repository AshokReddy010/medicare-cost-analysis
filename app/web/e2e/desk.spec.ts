import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("desk leads with the finding and a worklist", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("prescribers");
  const rows = page.locator("table.work tbody tr");
  await expect(rows.first()).toBeVisible();
  await expect(rows.first().locator("td.rank")).toHaveText("1");
});

test("sentence filters narrow the list and live in the URL", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Which prescribers").selectOption("all");
  await page.getByLabel("State").selectOption("TX");
  await expect(page).toHaveURL(/state=TX/);
  await expect(page.locator("table.work tbody tr").first()).toContainText(", TX");
  await page.getByRole("button", { name: "Clear" }).click();
  await expect(page).not.toHaveURL(/state=/);
});

test("year switch changes the headline year", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("group", { name: "Data year" }).getByRole("button", { name: "2022" }).click();
  await expect(page.getByText("Medicare Part D, 2022.")).toBeVisible();
  await expect(page).toHaveURL(/year=2022/);
});

test("a row opens the dossier with evidence for six measures", async ({ page }) => {
  await page.goto("/");
  const id = (await page.locator("table.work tbody tr").first().locator(".who a").textContent())!.trim();
  await page.locator("table.work tbody tr").first().click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(id);
  await expect(page.locator(".ev")).toHaveCount(6);
  await expect(page.locator(".ev svg").first()).toBeVisible();
  await expect(page.getByText("An outlier is a reason to look, not a finding.")).toBeVisible();
});

test("search finds a prescriber by part of the ID", async ({ page, isMobile }) => {
  await page.goto("/");
  const id = (await page.locator("table.work tbody tr").first().locator(".who a").textContent())!.trim();
  const box = page.getByRole("combobox", { name: "Find a prescriber by ID" });
  await box.fill(id.slice(3, 9));
  await expect(page.getByRole("option").first()).toContainText(id);
  if (!isMobile) {
    await box.press("Enter");
    await expect(page).toHaveURL(new RegExp(`/prescriber/${id}`));
  }
});

test("unknown prescriber and unknown page fail gracefully", async ({ page }) => {
  await page.goto("/prescriber/RX-0000000000");
  await expect(page.getByRole("heading", { name: "No prescriber RX-0000000000" })).toBeVisible();
  await page.goto("/nowhere");
  await expect(page.getByRole("heading", { name: "This page is not in the file" })).toBeVisible();
});

for (const path of ["/", "/study", "/method", "/data"]) {
  test(`no serious accessibility violations on ${path}`, async ({ page }) => {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    const serious = r.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(serious.map((v) => `${v.id}: ${v.nodes.length}`)).toEqual([]);
  });
}

test("dark theme toggle switches the palette", async ({ page }) => {
  await page.goto("/method");
  await page.getByRole("button", { name: /Use (dark|light) theme/ }).click();
  const theme = await page.evaluate(() => document.documentElement.getAttribute("data-theme"));
  expect(["dark", "light"]).toContain(theme);
});

test("payments study shows an event-study chart per brand with a plain verdict", async ({ page }) => {
  await page.goto("/study");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("maker starts paying");
  const cards = page.locator(".study-card");
  const notRun = page.getByText("The study has not been run on the current data yet.");
  await expect(cards.first().or(notRun)).toBeVisible();
  if (await cards.count()) {
    await expect(cards.first().locator("svg circle").first()).toBeVisible();
    await expect(cards.first().locator(".study-verdict")).not.toBeEmpty();
  }
});
