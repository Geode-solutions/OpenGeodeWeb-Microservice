// Node imports
import assert from "node:assert/strict";
import path from "node:path";
import { describe, test } from "node:test";
import { fileURLToPath } from "node:url";

// Local imports
import { loadSchemaTypes } from "../schema_types.js";

const FIXTURE_PACKAGE = path.join(
  path.dirname(fileURLToPath(import.meta.url)),
  "fixtures",
  "shared_types_package",
);
const { useSharedPythonTypes } = loadSchemaTypes(FIXTURE_PACKAGE).sharedTypes();

const ROUTE_MODULE = `from dataclasses import dataclass
from dataclasses_json import DataClassJsonMixin


@dataclass
class CornersColorClass(DataClassJsonMixin):
    blue: int
    green: int
    red: int


@dataclass
class LinesColorClass(DataClassJsonMixin):
    blue: int
    green: int
    red: int


@dataclass
class BoxClass(DataClassJsonMixin):
    height: float
    width: float


@dataclass
class WeightClass(DataClassJsonMixin):
    blue: float
    green: float
    red: float


@dataclass
class SetColors(DataClassJsonMixin):
    blue: int
    green: int
    red: int
    corners: CornersColorClass
    lines: LinesColorClass

`;
const SHARED = useSharedPythonTypes(ROUTE_MODULE, new Set(["SetColors"]));

describe("shared Python types matched by their fields", () => {
  test("a dataclass named after a field is the shared type with exactly its fields", () => {
    assert.match(SHARED, /^from shared_types_package\.schema_types import Color$/m);
    assert.doesNotMatch(SHARED, /class CornersColorClass\(/);
    assert.match(SHARED, /^ {4}corners: Color$/m);
  });

  test("the params and response classes of the route are only matched by name", () => {
    assert.match(SHARED, /^class SetColors\(/m);
  });

  test("a dataclass with the fields of several shared types stays declared", () => {
    assert.match(SHARED, /^class BoxClass\(/m);
    assert.doesNotMatch(SHARED, /import .*\b(Size|Extent)\b/);
  });

  test("a dataclass with the field names of a shared type but other types stays declared", () => {
    assert.match(SHARED, /^class WeightClass\(/m);
  });
});
