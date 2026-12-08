import { test } from "node:test";
import { deepEqual, equal } from "node:assert/strict";
import { adjacent, findObjects, objects, relations } from "./knowledge.ts";

test("graph traversal preserves relationship direction and excludes unrelated objects", () => {
  const edge = relations.at(0);
  if (!edge) throw new Error("Missing knowledge relationship fixture");

  equal(
    adjacent(edge.from).find((link) => link.edge === edge)?.direction,
    "out",
  );
  equal(adjacent(edge.to).find((link) => link.edge === edge)?.direction, "in");
  deepEqual(adjacent("unknown"), []);
});

test("object discovery combines catalog, collection and query filters", () => {
  const site = objects.find((object) => object.type === "site");
  if (!site) throw new Error("Missing site fixture");

  deepEqual(
    findObjects({
      type: "site",
      query: site.id,
      sort: "name",
      members: [site.id],
    }),
    [site],
  );
  deepEqual(
    findObjects({
      type: "product",
      query: site.id,
      sort: "name",
      members: [site.id],
    }),
    [],
  );
});
