import assert from "node:assert/strict";
import { test } from "node:test";
import {
  registryChanges,
  registryResources,
  transitionReview,
} from "../app/components/registry/registry.ts";

test("the complex review links its ontology, pipeline and dashboard by stable ID", () => {
  const change = registryChanges.find(({ id }) => id === "sales-quality");
  assert.ok(change);
  for (const resource of change.resources) {
    assert.ok(registryResources.some(({ id }) => id === resource));
  }
  assert.equal(change.resources.length, 3);
  assert.equal(transitionReview("conflict", "validate"), "conflict");
});

test("validation and publication cannot be skipped before a simulated deployment", () => {
  assert.equal(transitionReview("draft", "deploy"), "draft");
  assert.equal(transitionReview("pending", "validate"), "pending");
  assert.equal(transitionReview("pending", "approve"), "accepted");
  assert.equal(transitionReview("accepted", "validate"), "validated");
  assert.equal(transitionReview("draft", "validate"), "validated");
  assert.equal(transitionReview("validated", "publish"), "published");
  assert.equal(transitionReview("published", "deploy"), "deployed");
});
