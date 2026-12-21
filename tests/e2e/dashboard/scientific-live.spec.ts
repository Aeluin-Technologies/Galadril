import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { cookies, record, stringField } from "./wire.ts";

/** Observe only GraphQL responses initiated by the real Studio client. */
async function projection(page: Page, field: string, peer: string) {
  const operation =
    field === "acquisitionSources" ? "query AcquisitionSources" : field + "(";
  const response = await page.waitForResponse((response) => {
    const request = response.request();
    return (
      request.method() === "POST" &&
      new URL(response.url()).pathname === "/graphql" &&
      stringField(record(request.postDataJSON()).query).includes(operation)
    );
  });
  expect(response.status()).toBe(200);
  const payload = record(await response.json());
  expect(payload.errors).toBeUndefined();
  const value = record(payload.data)[field];
  const result =
    field === "acquisitionSources"
      ? record(value)
      : record(JSON.parse(stringField(value)));
  expect(JSON.stringify(result).includes(peer)).toBe(false);
  return result;
}

function records(input: unknown): Record<string, unknown>[] {
  if (!Array.isArray(input)) throw new Error("Missing scientific rows");
  return input.map(record);
}

test("a private source and its measured event stay in the signed-in lane", async ({
  context,
  page,
}) => {
  const fixture = record(JSON.parse(readFileSync("live-fixture.json", "utf8")));
  const source = stringField(fixture.source);
  const revision = stringField(fixture.revision);
  const ontology = stringField(fixture.ontology);
  const peer = stringField(fixture.peer);
  const title = "Scientific " + ontology;
  await context.addCookies(cookies(fixture.cookies));
  const session = await context.request.get("/auth/session", {
    maxRedirects: 0,
  });
  expect(session.status()).toBe(200);
  const account = record(await session.json());
  expect(account.tenant === fixture.tenant).toBe(true);
  expect(account.subject === fixture.user).toBe(true);
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );

  const [view] = await Promise.all([
    projection(page, "acquisitionSources", peer),
    page.goto("/settings/sources"),
  ]);
  const matches = records(view.items).filter((item) => item.id === source);
  expect(matches.length).toBe(1);
  const spec = record(record(matches[0]).spec);
  expect(spec.ontologyId).toBe(ontology);
  expect(spec.pipelineId).toBe(fixture.pipeline);
  expect(spec.revisionId).toBe(fixture.publication);
  const card = page.getByRole("article").filter({
    has: page.getByText(source, { exact: true }),
  });
  await expect(card).toContainText(ontology, { timeout: 30_000 });
  await expect(card).toBeVisible();
  await expect(page.locator("body")).not.toContainText(peer);

  const params = new URLSearchParams({ id: source, revision });
  const [index, envelope] = await Promise.all([
    projection(page, "analyticalDashboards", peer),
    projection(page, "analyticalDashboard", peer),
    page.goto("/analytics?" + params.toString()),
  ]);
  expect(
    records(index.items).some(
      (item) =>
        item.id === source &&
        item.revision === revision &&
        item.title === title,
    ),
  ).toBe(true);
  const dashboard = record(envelope.dashboard);
  expect(dashboard.id).toBe(source);
  expect(dashboard.revision).toBe(revision);
  expect(dashboard.owned).toBe(true);
  expect(dashboard.shared).toBe(false);
  const sources = record(record(envelope.projection).sources);
  const events = record(sources.events);
  expect(events.snapshot === fixture.snapshot).toBe(true);
  expect(events.generation === fixture.generation).toBe(true);
  const rows = records(events.rows);
  if (rows.length !== 1) throw new Error("Unexpected scientific projection");
  const row = record(rows[0]);
  expect(row.eventKey === fixture.event).toBe(true);
  expect(row.coordinate === fixture.coordinate).toBe(true);
  expect(row.eventKind).toBe("measurement");

  await expect(page.getByText(title, { exact: true }).first()).toBeVisible({
    timeout: 30_000,
  });
  const pivot = page.locator('[data-analytics-widget="byCoordinate"]');
  const heading = stringField(fixture.coordinate) + " · Event count · count";
  await expect(
    pivot.getByRole("columnheader", {
      name: heading,
      exact: true,
    }),
  ).toBeVisible();
  const measurement = pivot.getByRole("row").filter({
    has: page.getByText("measurement", { exact: true }),
  });
  const count = measurement.getByRole("button", {
    name: "Select measurement " + heading + " 1",
    exact: true,
  });
  await expect(count).toBeVisible();
  await expect(count).toHaveText("1");
  await expect(page.locator("body")).not.toContainText(peer);
});
