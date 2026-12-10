/** Takes the pictures in `docs/GUIDE.md`: `GUIDE=1 npm run e2e -- guide`. */
import { readFile } from "node:fs/promises";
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

  const target = await readFile(new URL("pictures/target.png", import.meta.url));
  await bench.hands(FLATBED, { picture: { png: target.toString("base64"), dpi: 150 } });
  await bench.use(FLATBED);
  await bench.how("Single page");
  await bench.form.getByLabel("Resolution").selectOption("150x150");
  await bench.scan("Target");
  await expect(bench.pages).toHaveCount(1);
  await page.getByRole("link", { name: "Edit and export" }).click();
  await page.getByRole("link", { name: "Use as a colour target" }).click();
  await page
    .getByLabel("The file that came with the target")
    .setInputFiles(new URL("pictures/reference.txt", import.meta.url).pathname);
  await page.getByRole("button", { name: /^Make the profile/ }).click();
  await expect(page.getByText("Done.")).toBeVisible();
  await page.getByRole("button", { name: "Corner at A1" }).scrollIntoViewIfNeeded();
  await page.evaluate(() => scrollTo(0, 0));
  await page.setViewportSize({ width: 1200, height: 1150 });
  await page.waitForLoadState("networkidle");
  await picture("colours");
});
