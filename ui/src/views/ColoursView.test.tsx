import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it } from "vitest";
import { devices, requestOf } from "../test/devices";
import { fakeService, refuse, type Routes } from "../test/service";
import { ColoursView } from "./ColoursView";

const adf = devices["flatbed-adf"];
const { id } = adf.device;
const corners = {
  points: [
    [20, 30],
    [180, 30],
    [180, 110],
    [20, 110],
  ],
};
const profile = {
  device: id,
  source: "flatbed",
  page: "p1",
  made: "2026-12-10T00:00:00Z",
  corners,
  likeness: 0.98,
  before_mean: 6.2,
  before_max: 14,
  after_mean: 1.1,
  after_max: 4,
  held_out_mean: 1.4,
};

function open(more: Routes = {}) {
  localStorage.setItem("device", id);
  const service = fakeService({
    [`GET /devices/${id}/profiles`]: [],
    "GET /pages/p1": { width: 2550, height: 3508, request: requestOf(adf, "flatbed") },
    "POST /pages/p1/target": { corners, likeness: 0.98 },
    "POST /pages/p1/profile": profile,
    ...more,
  });
  render(<ColoursView />);
  return service;
}

const give = async () =>
  userEvent.upload(
    await screen.findByLabelText("The file that came with the target"),
    new File(["IT8.7/2"], "R.txt", { type: "text/plain" }),
  );

beforeEach(() => {
  location.hash = "#/colours/p1";
});

it("makes a profile with the corners as a person has put them", async () => {
  const service = open();
  await give();
  expect(await screen.findByText("Likeness 98 %")).toBeTruthy();
  const corner = screen.getByRole("button", { name: "Corner at A22" });
  fireEvent.keyDown(corner, { key: "ArrowRight" });
  fireEvent.keyDown(corner, { key: "ArrowDown" });
  await userEvent.click(screen.getByRole("button", { name: /scanner's flatbed$/ }));
  expect(await screen.findByText("Done.")).toBeTruthy();
  expect(service.last("POST", "/pages/p1/profile")?.body).toMatchObject({
    reference: "IT8.7/2",
    corners: {
      points: [
        [20, 30],
        [180.5, 30.5],
        [180, 110],
        [20, 110],
      ],
    },
  });
  expect(screen.getByText("1.4")).toBeTruthy();
});

it("says when there is no target on the page", async () => {
  open({ "POST /pages/p1/target": refuse(409, "target_not_found") });
  await give();
  expect((await screen.findByRole("alert")).textContent).toContain("target_not_found");
  expect(screen.queryByRole("button", { name: /^Make the profile/ })).toBeNull();
});

it("shows how good a scanner's profiles are, and removes one", async () => {
  location.hash = "#/colours";
  const service = open({
    [`GET /devices/${id}/profiles`]: [profile],
    [`DELETE /devices/${id}/profiles/flatbed`]: undefined,
  });
  expect(await screen.findByText("6.2")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Remove" }));
  expect(service.last("DELETE", `/devices/${id}/profiles/flatbed`)).toBeTruthy();
});
