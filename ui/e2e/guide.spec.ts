/** Takes the pictures in `docs/GUIDE.md`: `GUIDE=1 npm run e2e -- guide`. */
import { FLATBED, expect, test } from "./bench";

test.skip(!process.env.GUIDE, "only when the guide's pictures are wanted");

test("pictures for the guide", async ({ page, bench }) => {
  const picture = (name: string) =>
    page.screenshot({ path: `../docs/images/${name}.png`, animations: "disabled" });
  await page.setViewportSize({ width: 1200, height: 800 });
  await bench.hands(FLATBED, { glass: "photos" });
  await bench.use(FLATBED);
  await page.getByRole("button", { name: "Preview" }).click();
  await expect(page.getByAltText("What lies on the glass")).toBeVisible();
  const box = await page.getByTestId("glass").boundingBox();
  if (!box) throw new Error("the glass is not shown");
  await page.mouse.move(box.x + box.width * 0.08, box.y + box.height * 0.02);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.68, box.y + box.height * 0.3, { steps: 6 });
  await page.mouse.up();
  await page.waitForLoadState("networkidle");
  await picture("scan");

  await bench.how("Batch from the feeder");
  await bench.hands(FLATBED, { load: 4, faults: { jam_after: 2 } });
  await bench.scan("Lease");
  await expect(bench.pages).toHaveCount(2);
  await page.waitForLoadState("networkidle");
  await picture("jam");
  await bench.hands(FLATBED, { clear_jam: true });
  await page.getByRole("button", { name: "Go on" }).click();
  await expect(bench.pages).toHaveCount(4);

  await page.getByRole("link", { name: "Edit and export" }).click();
  const recipe = page.getByRole("region", { name: "Recipe" });
  await recipe.getByRole("combobox").first().selectOption("document-bw@1");
  await expect(recipe.getByText("Applied").first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  await picture("document");
  await page.getByRole("link", { name: "Presets" }).click();
  await page.getByRole("button", { name: /^Contract/ }).click();
  await page.waitForLoadState("networkidle");
  await picture("presets");
});
