/** The steps a person takes, and the hands at the scanner. */
import { test as base, expect, type Page } from "@playwright/test";

export const FLATBED = { name: "Synthetic Flatbed ADF", address: "127.0.0.1:8521" };
export const DUPLEX = { name: "Synthetic Duplex ADF", address: "127.0.0.1:8522" };
export type Scanner = typeof FLATBED;

export class Bench {
  constructor(readonly page: Page) {}

  /** Puts paper in, clears a jam, and the like: see `fixtures/README.md`. */
  async hands(scanner: Scanner, change: object) {
    const answer = await this.page.request.put(`http://${scanner.address}/fake`, { data: change });
    expect(answer.ok()).toBe(true);
  }

  async use(scanner: Scanner) {
    await this.page.goto("/#/scan");
    const picker = this.page.getByRole("region", { name: "Scanner", exact: true });
    const known = picker.getByRole("combobox");
    await expect(picker.getByText(/Looking…/)).toHaveCount(0);
    if (!(await known.locator("option", { hasText: scanner.name }).count())) {
      const details = picker.locator("details");
      if ((await details.getAttribute("open")) === null)
        await picker.getByText("Find scanners").click();
      await picker.getByLabel("Or by its address").fill(scanner.address);
      await picker.getByRole("button", { name: "Connect" }).click();
    }
    await known.selectOption({ label: scanner.name });
    await expect(picker.getByText(/Idle/)).toBeVisible();
  }

  get form() {
    return this.page.getByRole("region", { name: "What to scan" });
  }

  get pages() {
    return this.page.getByRole("list", { name: "Pages" }).getByRole("listitem");
  }

  async how(way: string | RegExp) {
    await this.form.getByRole("radio", { name: way }).check();
    await expect(this.form.getByLabel("Resolution")).toBeVisible();
  }

  async scan(name = "") {
    await this.form.getByLabel("Name of the document").fill(name);
    await this.form.getByRole("button", { name: "Scan", exact: true }).click();
  }

  /** Makes the file, downloads it, and returns its name and first bytes. */
  async export(format: string) {
    const panel = this.page.getByRole("region", { name: "Export" });
    await panel.getByLabel("File", { exact: false }).first().selectOption(format);
    await panel.getByRole("button", { name: "Make the file" }).click();
    const link = panel.getByRole("link").first();
    await expect(link).toBeVisible();
    const [download] = await Promise.all([this.page.waitForEvent("download"), link.click()]);
    const stream = await download.createReadStream();
    const chunks: Buffer[] = [];
    for await (const chunk of stream) chunks.push(chunk as Buffer);
    return { name: download.suggestedFilename(), data: Buffer.concat(chunks) };
  }
}

const NOTHING_WRONG = {
  busy: 0,
  jam_after: null,
  cover_open: false,
  abort_after: null,
  page_delay: 0,
  deliver_dpi: null,
};

export const test = base.extend<{ bench: Bench; problems: string[] }>({
  // Anything the page itself complains about fails the test; a refusal by the service is not that.
  problems: [
    async ({ page }, provide) => {
      const problems: string[] = [];
      page.on("pageerror", (error) => problems.push(error.message));
      page.on("console", (message) => {
        const text = message.text();
        if (message.type() === "error" && !text.includes("the server responded with a status of")) {
          problems.push(text);
        }
      });
      await provide(problems);
      expect(problems).toEqual([]);
    },
    { auto: true },
  ],
  bench: async ({ page }, provide) => {
    const bench = new Bench(page);
    for (const scanner of [FLATBED, DUPLEX]) {
      await bench.hands(scanner, {
        clear_jam: true,
        load: 3,
        glass: "text",
        faults: NOTHING_WRONG,
      });
    }
    await provide(bench);
  },
});
export { expect };
