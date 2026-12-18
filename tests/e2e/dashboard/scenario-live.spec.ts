import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { cookies, record, stringField } from "./wire.ts";

test("replay an intervention from the signed reference", async ({
  context,
  page,
}) => {
  const fixture = record(JSON.parse(readFileSync("live-fixture.json", "utf8")));
  const run = stringField(fixture.run);
  const query = new URLSearchParams({
    pipeline: stringField(fixture.pipeline),
    step: "infer",
    run,
  });
  await context.addCookies(cookies(fixture.cookies));
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.goto("/analytics?" + query.toString());
  const lab = page.locator("[data-scenario-lab]");
  const results = lab.locator("[data-scenario-results]");
  await expect(lab).toHaveAttribute("data-run", run, { timeout: 30000 });
  const studio = lab.locator("[data-optimization-studio]");
  if (fixture.decision === true) {
    const explorer = lab.locator("[data-decision-explorer]");
    await expect(explorer).toHaveAttribute("data-phase", "evaluated");
    await expect(explorer).toHaveAttribute("data-sequence", "6");
    const evaluation = explorer.locator("[data-decision-evaluation]");
    await expect(evaluation).toHaveAttribute("data-stage", "validation");
    await expect(evaluation).toHaveAttribute("data-review", "improved");
    await expect(
      evaluation
        .locator('[data-decision-calibration][data-drift="true"]')
        .first(),
    ).toBeVisible();
    await expect(
      evaluation.locator('[data-decision-policy="contextual"]'),
    ).toBeVisible();
    await explorer.locator("[data-decision-evidence] > summary").click();
    await expect(explorer.locator("[data-decision-proof]")).toHaveText(
      stringField(fixture.proof),
    );
    await expect(explorer.locator("[data-decision-threshold]")).toHaveText("2");
    return;
  }
  await expect(studio).toHaveAttribute("data-evaluated", "2");
  await expect(studio).toHaveAttribute("data-selected", "");
  const evidence = studio.locator("details[data-optimization-proof]");
  await evidence.locator("summary").click();
  await expect(evidence.locator("[data-proof-digest]")).toHaveText(
    stringField(fixture.proof),
  );
  await evidence.locator("summary").click();
  await expect(results).toContainText("stress");
  await expect(results).toContainText("P05");
  await expect(results).toContainText("P95");
  await expect(results).toContainText("inflow");
  await lab.getByLabel("Scenario name", { exact: true }).fill("alternative");
  const input = lab.getByLabel("Intervention value", { exact: true });
  const submit = lab.getByRole("button", { name: "Run scenarios" });
  await input.fill("101");
  await expect(submit).toBeDisabled();
  await input.fill("4");
  const filename = lab.getByLabel("Replay filename", { exact: true });
  await filename.fill("e2e-record-01.txt");
  const submission = lab.locator("[data-submission]");
  await submit.click();
  await expect(submission).toHaveAttribute(
    "data-submission",
    /^(waiting|received)$/,
    { timeout: 30000 },
  );
  await expect(results).toContainText("alternative", { timeout: 120000 });
  await expect(lab).toHaveAttribute("data-run", /^[a-f0-9]{64}$/);
  await expect(lab).not.toHaveAttribute("data-run", run);
  await expect(studio).toHaveAttribute("data-evaluated", "4");
  await expect(studio).toHaveAttribute("data-selected", /.+/);
  const selected = stringField(await studio.getAttribute("data-selected"));
  await expect(
    studio.locator("[data-solutions] tbody tr[data-candidate]"),
  ).toHaveCount(3);
  await expect(studio.locator("[data-frontier] svg")).toBeVisible();
  const replay = stringField(await lab.getAttribute("data-run"));
  const pin = lab.locator("header a[href*='run=" + replay + "']");
  await expect(pin).toHaveAttribute("href", /^\/analytics\?/);
  await pin.click();
  await page.waitForURL((url) => url.searchParams.get("run") === replay);
  await page.reload();
  await expect(lab).toHaveAttribute("data-run", replay, { timeout: 30000 });
  await expect(results).toContainText("alternative");
  await expect(results).not.toContainText("stress");
  await expect(input).toHaveValue("4");
  await expect(studio).toHaveAttribute("data-selected", selected);
  await filename.fill("e2e-record-02.txt");
  await submit.click();
  await expect(submission).toHaveAttribute(
    "data-submission",
    /^(waiting|received)$/,
    { timeout: 30000 },
  );
  await expect(lab).not.toHaveAttribute("data-run", replay, {
    timeout: 120000,
  });
  await expect(lab).toHaveAttribute("data-run", /^[a-f0-9]{64}$/);
  await expect(results).toContainText("alternative");
  await expect(studio).toHaveAttribute("data-selected", selected);
  await expect(studio).toHaveAttribute("data-evaluated", "4");
});
