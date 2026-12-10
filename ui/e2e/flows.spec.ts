/** The flows of the design's Phase 4 gate, without the command line. */
import { readFile } from "node:fs/promises";
import { DUPLEX, FLATBED, expect, test } from "./bench";

test("preview, region, scan, review and export", async ({ page, bench }) => {
  await bench.use(FLATBED);
  await page.getByRole("button", { name: "Preview" }).click();
  await expect(page.getByAltText("What lies on the glass")).toBeVisible();
  const box = await page.getByTestId("glass").boundingBox();
  if (!box) throw new Error("the glass is not shown");
  await page.mouse.move(box.x + box.width * 0.1, box.y + box.height * 0.1);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.6, box.y + box.height * 0.4, { steps: 6 });
  await page.mouse.up();
  const region = page.getByRole("button", { name: /^Region 1/ });
  await expect(region).toHaveAccessibleName(/10[78] × 89 mm/);
  await bench.form.getByLabel("Resolution").selectOption("150x150");
  await bench.scan("Corner");
  await expect(bench.pages).toHaveCount(1);

  await page.getByRole("link", { name: "Edit and export" }).click();
  const recipe = page.getByRole("region", { name: "Recipe" });
  await recipe.getByRole("combobox").first().selectOption("document-bw@1");
  await expect(recipe.getByText("Applied").first()).toBeVisible();
  await page.getByRole("button", { name: "Use for all pages" }).click();
  await expect(page.getByRole("button", { name: "Use for all pages" })).toBeDisabled();
  const file = await bench.export("pdfa");
  expect(file.name).toBe("Corner.pdf");
  expect(file.data.subarray(0, 5).toString()).toBe("%PDF-");
  expect(file.data.includes("document-bw@1")).toBe(true);
});

for (const scanner of [FLATBED, DUPLEX]) {
  test(`a batch with a jam in the middle, on the ${scanner.name}`, async ({ page, bench }) => {
    await bench.hands(scanner, { load: 4, faults: { jam_after: 2 } });
    await bench.use(scanner);
    await bench.how("Batch from the feeder");
    await bench.scan("Stack");
    const job = page.getByRole("region", { name: "Job batch" });
    await expect(job.getByText("paper is jammed in the feeder")).toBeInViewport();
    await expect(bench.pages).toHaveCount(2);
    await bench.hands(scanner, { clear_jam: true });
    await job.getByRole("button", { name: "Go on" }).click();
    await expect(bench.pages).toHaveCount(4);
    await page.getByRole("link", { name: "Log" }).click();
    await expect(page.getByRole("listitem").filter({ hasText: "jam" }).first()).toBeVisible();
  });
}

test("both sides at once, on a scanner that can", async ({ bench }) => {
  await bench.hands(DUPLEX, { load: 2 });
  await bench.use(DUPLEX);
  await bench.how("Both sides");
  await bench.scan();
  await expect(bench.pages).toHaveCount(4);
});

test("both sides by turning the stack, with a sheet missed at first", async ({ page, bench }) => {
  await bench.use(FLATBED);
  await bench.how(/turning the stack/);
  await bench.form.getByLabel("Resolution").selectOption("150x150");
  await bench.scan("Lease");
  const guide = page.getByRole("region", { name: "Both sides" });
  await expect(guide.getByText("Fronts: 3 pages")).toBeVisible();
  const turned = guide.getByRole("button", { name: /^It is turned/ });
  await expect(turned).toBeVisible();
  await bench.hands(FLATBED, { load: 2 });
  await turned.click();
  await expect(guide.getByText("3 fronts but 2 backs.")).toBeVisible();
  await bench.hands(FLATBED, { load: 3 });
  await guide.getByRole("button", { name: "Scan the backs again" }).click();
  await expect(bench.pages).toHaveCount(6);
});

test("several photos from one scan", async ({ page, bench }) => {
  await bench.hands(FLATBED, { glass: "photos" });
  await bench.use(FLATBED);
  await bench.how("Several photos at once");
  await bench.form.getByLabel("Resolution").selectOption("150x150");
  await bench.scan("Trip");
  await expect(page.getByRole("heading", { name: "3 photos found" })).toBeVisible();
  await page.getByRole("button", { name: "Photo 2" }).click();
  await page.getByRole("button", { name: "Make 2 pages of them" }).click();
  await expect(bench.pages).toHaveCount(2);
  await page.getByRole("link", { name: "Documents" }).click();
  // The whole scan was only a step on the way.
  await expect(page.getByRole("link", { name: /Trip/ })).toHaveCount(1);
});

test("a preset is made, resolved and used", async ({ page, bench }) => {
  await bench.use(DUPLEX);
  await page.getByRole("link", { name: "Presets" }).click();
  await page.getByRole("button", { name: "New preset" }).click();
  const editor = page.getByRole("form", { name: "Preset" });
  await editor.getByLabel("Name").fill("Minutes");
  await editor.getByRole("button", { name: "Do not use Flatbed" }).click();
  await editor.getByLabel("Sides").selectOption("native");
  await editor.getByLabel("At least").fill("150");
  await editor.getByLabel("Best").fill("220");
  await editor.getByRole("button", { name: "Save" }).click();
  const here = page.getByRole("region", { name: "On this scanner" });
  await expect(here.getByText(/Feeder duplex, grey, 200 dpi/)).toBeVisible();

  await page.getByRole("link", { name: "Scan", exact: true }).click();
  await bench.form.getByRole("combobox").first().selectOption("minutes");
  await expect(bench.form.getByText("Why these settings")).toBeVisible();
  await bench.scan();
  await expect(bench.pages).toHaveCount(6);

  // The other scanner cannot do both sides by itself, and says what it can.
  await bench.use(FLATBED);
  await bench.form.getByRole("combobox").first().selectOption("minutes");
  await bench.form.getByRole("button", { name: /^Use the closest/ }).click();
  await expect(bench.form.getByRole("button", { name: "Scan", exact: true })).toBeEnabled();
});

test("closing the page cancels its scan on the scanner", async ({ page, bench }) => {
  await bench.hands(FLATBED, { load: 40, faults: { page_delay: 0.3 } });
  await bench.use(FLATBED);
  await bench.how("Batch from the feeder");
  await bench.scan();
  await expect(bench.pages.first()).toBeVisible();
  const state = async () =>
    (await (await page.request.get("/api/jobs?limit=1")).json()) as { state: string }[];
  await page.goto("about:blank");
  await expect.poll(async () => (await state())[0]?.state).toBe("cancelled_by_client");
});

test("reloading the page does not", async ({ page, bench }) => {
  await bench.hands(FLATBED, { load: 8, faults: { page_delay: 0.3 } });
  await bench.use(FLATBED);
  await bench.how("Batch from the feeder");
  await bench.scan();
  await expect(bench.pages.first()).toBeVisible();
  await page.reload();
  await expect(bench.form.getByRole("button", { name: "Scanning…" })).toBeVisible();
  await expect(bench.form.getByRole("button", { name: "Scan", exact: true })).toBeVisible();
  const [job] = (await (await page.request.get("/api/jobs?limit=1")).json()) as {
    state: string;
    pages: string[];
  }[];
  expect([job?.state, job?.pages.length]).toEqual(["completed", 8]);
});

/** A picture that the server has drawn, to lay on the glass. */
async function picture(name: string, dpi: number) {
  const data = await readFile(new URL(`pictures/${name}.png`, import.meta.url));
  return { picture: { png: data.toString("base64"), dpi } };
}

test("several scans are averaged into one page", async ({ page, bench }) => {
  await bench.hands(FLATBED, { glass: "photos" });
  await bench.use(FLATBED);
  await bench.how(/averaged/);
  await bench.form.getByLabel("Resolution").selectOption("150x150");
  await bench.form.getByLabel("How many scans").fill("3");
  await bench.scan("Quiet");
  await expect(page.getByText("3 scans averaged.")).toBeVisible();
  await expect(bench.pages).toHaveCount(1);
  await page.getByRole("link", { name: "Edit and export" }).click();
  await expect(
    page.getByRole("region", { name: "Recipe" }).getByText("Average", { exact: true }),
  ).toBeVisible();
});

test("a colour target makes a profile, which corrects the colours", async ({ page, bench }) => {
  await bench.hands(FLATBED, await picture("target", 150));
  await bench.use(FLATBED);
  await bench.form.getByLabel("Resolution").selectOption("150x150");
  await bench.scan("Target");
  await page.getByRole("link", { name: "Edit and export" }).click();
  await page.getByRole("link", { name: "Use as a colour target" }).click();
  await page
    .getByLabel("The file that came with the target")
    .setInputFiles(new URL("pictures/reference.txt", import.meta.url).pathname);
  await expect(page.getByText(/Likeness 9\d %/)).toBeVisible();
  const corner = page.getByRole("button", { name: "Corner at L22" });
  await corner.press("ArrowLeft");
  await page.getByRole("button", { name: /^Make the profile/ }).click();
  await expect(page.getByText("Done.")).toBeVisible();
  const mine = page.getByRole("region", { name: "Profiles of this scanner" });
  const [before, after] = await Promise.all(
    ["Without it", "With it"].map(async (term) =>
      Number(await mine.locator("dl div", { hasText: term }).locator("dd").innerText()),
    ),
  );
  expect(before).toBeGreaterThan(4);
  expect(after).toBeLessThan(1.5);

  await page.goBack();
  const recipe = page.getByRole("region", { name: "Recipe" });
  await recipe.getByRole("combobox").first().selectOption("photo-color@1");
  await expect(recipe.getByText("Applied")).toHaveCount(2);
  await page.getByRole("link", { name: "Colours" }).click();
  await mine.getByRole("button", { name: "Remove" }).click();
  await expect(mine.getByText("No profile yet.", { exact: false })).toBeVisible();
});

test("the dots of a printed picture are taken out", async ({ page, bench }) => {
  await bench.hands(FLATBED, await picture("printed", 600));
  await bench.use(FLATBED);
  await bench.form.getByLabel("Resolution").selectOption("600x600");
  await page.getByRole("button", { name: "Preview" }).click();
  await expect(page.getByAltText("What lies on the glass")).toBeVisible();
  const box = await page.getByTestId("glass").boundingBox();
  if (!box) throw new Error("the glass is not shown");
  await page.mouse.move(box.x + 1, box.y + 1);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.23, box.y + box.height * 0.165, { steps: 5 });
  await page.mouse.up();
  await bench.scan("Print");
  await page.getByRole("link", { name: "Edit and export" }).click();
  await page.getByLabel("Add a stage").selectOption("descreen");
  await expect(page.getByText(/Applied \(lpi 13\d/)).toBeVisible();
});

test("a jam while the backs are scanned, with the page left meanwhile", async ({ page, bench }) => {
  await bench.use(FLATBED);
  await bench.how(/turning the stack/);
  await bench.scan("Both");
  await page.getByRole("button", { name: /^It is turned/ }).waitFor();
  await bench.hands(FLATBED, { load: 3, faults: { jam_after: 1 } });
  await page.getByRole("button", { name: /^It is turned/ }).click();
  const goOn = page.getByRole("region", { name: /^Job/ }).getByRole("button", { name: "Go on" });
  await expect(goOn).toBeVisible();
  // Elsewhere, and back; and then as someone who comes back another day.
  await page.getByRole("link", { name: "Log" }).click();
  await expect(page.getByRole("button", { name: "Go on" }).first()).toBeVisible();
  await page.getByRole("link", { name: "Scan", exact: true }).click();
  await expect(goOn).toBeVisible();
  await page.evaluate(() => sessionStorage.clear());
  await page.getByRole("link", { name: "Documents" }).click();
  await page.getByRole("link", { name: /Both/ }).first().click();
  await page.reload();
  await bench.hands(FLATBED, { clear_jam: true, load: 2, faults: { jam_after: null } });
  await goOn.click();
  await expect(bench.pages).toHaveCount(6);
});

test("several areas of the glass, on a scanner that takes one at a time", async ({
  page,
  bench,
}) => {
  await bench.use(FLATBED);
  await page.getByRole("button", { name: "Preview" }).click();
  await expect(page.getByAltText("What lies on the glass")).toBeVisible();
  const box = await page.getByTestId("glass").boundingBox();
  if (!box) throw new Error("the glass is not shown");
  for (const top of [0.1, 0.6]) {
    await page.mouse.move(box.x + box.width * 0.2, box.y + box.height * top);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.7, box.y + box.height * (top + 0.25), { steps: 4 });
    await page.mouse.up();
  }
  await bench.scan("Areas");
  await expect(bench.pages).toHaveCount(2);
});

test("many passes leave room to cancel them all", async ({ page, bench }) => {
  await bench.hands(FLATBED, { faults: { page_delay: 2 } });
  await bench.use(FLATBED);
  await bench.how(/averaged/);
  await bench.form.getByLabel("How many scans").fill("10");
  await bench.scan("Many");
  const cancel = page.getByRole("button", { name: "Cancel" });
  await expect(page.getByText("1 scan so far…")).toBeVisible();
  await cancel.last().click();
  await expect(page.getByText(/of 10 scans arrived/)).toBeVisible({ timeout: 8000 });
  await expect(cancel).toHaveCount(0);
});

test("a scan that someone else started is left alone", async ({ page, bench }) => {
  await bench.use(FLATBED);
  await bench.hands(FLATBED, { faults: { page_delay: 2.5 } });
  const { devices } = (await (await page.request.get("/api/devices")).json()) as {
    devices: { device: { id: string; name: string } }[];
  };
  const id = devices.find(({ device }) => device.name === FLATBED.name)?.device.id ?? "";
  const request: unknown = await (
    await page.request.post(`/api/devices/${id}/suggest`, { data: { source: "flatbed" } })
  ).json();
  const accepted = await page.request.post("/api/scans", { data: { device: id, request } });
  const { jobs } = (await accepted.json()) as { jobs: { id: string }[] };
  await page.reload();
  await expect(bench.form.getByRole("button", { name: "Scanning…" })).toBeVisible();
  await page.goto("about:blank");
  const state = async () => {
    const answer = await page.request.get(`/api/jobs/${jobs[0]?.id ?? ""}`);
    return ((await answer.json()) as { job: { state: string } }).job.state;
  };
  await expect.poll(state, { timeout: 10000 }).toBe("completed");
});
