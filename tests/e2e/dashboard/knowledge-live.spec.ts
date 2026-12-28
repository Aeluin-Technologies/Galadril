/** Compare Studio's fresh and recovered conclusions to the independent SDK client. */
import { expect, test, type Page, type Response } from "@playwright/test";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { cookies, operation, record, stringField, stringList } from "./wire.ts";

const fixture = record(JSON.parse(readFileSync("live-fixture.json", "utf8")));
const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });

const knowledgeExchange = (response: Response) => {
  const request = response.request();
  if (
    request.method() !== "POST" ||
    new URL(response.url()).pathname !== "/graphql"
  )
    return false;
  const { query, variables } = operation(request.postDataJSON());
  return (
    query.includes("pluginContext(") &&
    typeof variables.request === "string" &&
    record(JSON.parse(variables.request)).operation === "knowledge"
  );
};

const checkConclusion = async (page: Page, previous?: string) => {
  const [response] = await Promise.all([
    page.waitForResponse(knowledgeExchange),
    button(
      page,
      previous === undefined ? "Evaluate" : "Recheck saved proof",
    ).click(),
  ]);
  expect(response.status()).toBe(200);
  const { variables } = operation(response.request().postDataJSON());
  expect(variables.capabilityId).toBe("paths.algorithm.edges");
  expect(variables.version).toBe("1.0.0");
  expect(variables.revision).toBe(stringField(fixture.activation));
  expect(variables.workspaceId).toBe(stringField(fixture.workspace));
  const select = record(JSON.parse(stringField(variables.request)));
  expect(select.instance_id).toBe(stringField(fixture.instance));
  expect(select.expected_revision).toBe(stringField(fixture.revision));
  expect(select.program).toBe("Paths");
  expect(select.predicate).toBe("Reach");
  expect(stringList(select.arguments)).toEqual(["A", "C"]);
  expect(select.proof === previous && select.previous_proof === undefined).toBe(
    true,
  );

  const envelope = record(await response.json());
  expect(envelope.errors === undefined).toBe(true);
  const value = record(
    JSON.parse(stringField(record(envelope.data).pluginContext)),
  );
  expect(value.status).toBe("conflicting");
  expect(value.revision).toBe(stringField(fixture.revision));
  const digest = createHash("sha256")
    .update(stringField(value.certificate), "ascii")
    .digest("hex");
  expect(digest).toBe(stringField(fixture.certificateDigest));
  const handle = stringField(value.proof);
  expect(
    handle.length > 0 && (previous === undefined || previous === handle),
  ).toBe(true);
  await expect(
    page.getByText("Evidence both supports and refutes this conclusion.", {
      exact: true,
    }),
  ).toBeVisible();
  return handle;
};

test("Studio reads the contradictory graph after restart and recovers its own proof", async ({
  context,
  page,
}) => {
  await context.addCookies(cookies(fixture.cookies));
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
  await page.goto("/extensions/paths");
  const workspace = page.getByRole("textbox", { name: "Workspace ID" });
  await expect(workspace).toBeVisible({ timeout: 30000 });
  await workspace.fill(stringField(fixture.workspace));
  await button(page, "Load records").click();
  const graph = page.getByRole("table", { name: "Graph", exact: true });
  await expect(graph).toContainText(stringField(fixture.instance), {
    timeout: 30000,
  });
  await graph.getByRole("button", { name: "Related records" }).click();
  await button(page, "Check a conclusion").click();
  await page.getByRole("textbox", { name: "Rule program" }).fill("Paths");
  await page.getByRole("textbox", { name: "Predicate" }).fill("Reach");
  await page.getByRole("textbox", { name: "Arguments" }).fill("A, C");
  const proof = await checkConclusion(page);
  await checkConclusion(page, proof);
  await expect(
    page.getByText(
      "Saved proof verified for revision " +
        stringField(fixture.revision) +
        ".",
      { exact: true },
    ),
  ).toBeVisible();
  await page.setViewportSize({ width: 390, height: 820 });
  await button(page, "Ask Pengolo").click();
  const choice = page.getByRole("checkbox", {
    name: /Conclusion only.*canReach.*Reach/,
  });
  await expect(choice).not.toBeChecked();
  await choice.check();
  const send = button(page, "Send question");
  await expect(send).toBeDisabled();
  const approve = page.getByRole("checkbox", {
    name: /I agree to share only the status/,
  });
  await approve.check();
  await page
    .getByRole("textbox", { name: "Question for Pengolo" })
    .fill("Check this conclusion");
  await expect(approve).not.toBeChecked();
  await expect(send).toBeDisabled();
});
