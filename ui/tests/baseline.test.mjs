import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";

test("published response schema accepts the fixture and rejects unknown action fields", () => {
  const read = (name) => JSON.parse(readFileSync(new URL(name, import.meta.url), "utf8"));
  const schema = read("../../contracts/schemas/TurnResponse.json");
  const fixture = read("../../contracts/fixtures/turn-response.json");
  const ajv = new Ajv2020({ strictSchema: false, strictTypes: false });
  addFormats(ajv);
  const validate = ajv.compile(schema);
  assert.equal(validate(fixture), true, JSON.stringify(validate.errors));
  fixture.actions[0].data.url = "https://example.invalid/";
  assert.equal(validate(fixture), false);
});
