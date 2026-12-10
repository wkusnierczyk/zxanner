/** The page for everyone, on every screen: checked by axe in both colour schemes, and on a phone. */
import AxeBuilder from "@axe-core/playwright";
import { FLATBED, expect, test } from "./bench";

const VIEWS = ["scan", "documents", "presets", "colours", "log"];

test.beforeEach(async ({ page, bench }) => {
  await bench.use(FLATBED);
  await bench.how("Batch from the feeder");
  await bench.scan("A document");
  await expect(bench.pages).toHaveCount(3);
  await expect(page.getByRole("link", { name: "Edit and export" })).toBeVisible();
});

for (const colorScheme of ["light", "dark"] as const) {
  test(`nothing for axe to say, ${colorScheme}`, async ({ page }) => {
    await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
    const check = async () => {
      const { violations } = await new AxeBuilder({ page }).analyze();
      expect(
        violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`),
      ).toEqual([]);
    };
    await check();
    await page.getByRole("link", { name: "Edit and export" }).click();
    await expect(page.getByRole("region", { name: "Recipe" })).toBeVisible();
    await check();
    for (const view of VIEWS) {
      await page.goto(`/#/${view}`);
      await expect(page.getByRole("navigation").locator("[aria-current]")).toBeVisible();
      if (view === "presets") await page.getByRole("button", { name: /^Contract/ }).click();
      await page.waitForLoadState("networkidle");
      await check();
    }
  });
}

test("fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  const editor = await page.getByRole("link", { name: "Edit and export" }).getAttribute("href");
  for (const view of [...VIEWS.map((v) => `#/${v}`), editor ?? ""]) {
    await page.goto(`/${view}`);
    await page.waitForLoadState("networkidle");
    const over = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    expect(over, view).toBeLessThanOrEqual(0);
  }
});

test("a jam shows on a phone, where the results are below the form", async ({ page, bench }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await bench.hands(FLATBED, { load: 3, faults: { jam_after: 1 } });
  await bench.scan();
  await expect(page.getByRole("button", { name: "Go on" })).toBeInViewport();
});
