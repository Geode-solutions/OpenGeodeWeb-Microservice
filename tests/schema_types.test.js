// Node imports
import assert from "node:assert/strict";
import path from "node:path";
import { describe, test } from "node:test";
import { fileURLToPath } from "node:url";

// Local imports
import {
  loadSchemaTypes,
  routePythonModule,
  withModernTyping,
  withUnionOptionals,
} from "../schema_types.js";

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


__all__ = ["CornersColorClass", "LinesColorClass", "SetColors"]
`;
const SHARED = useSharedPythonTypes(ROUTE_MODULE, new Set(["SetColors"]));

describe("shared Python types matched by their fields", () => {
  test("a dataclass named after a field is the shared type with exactly its fields", () => {
    assert.match(
      SHARED,
      /^from shared_types_package\.schema_types import Color$/m,
    );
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

describe("route Python modules", () => {
  test("each exported name is listed once", () => {
    assert.match(
      routePythonModule(SHARED),
      /^__all__ = \["Color", "SetColors"\]$/m,
    );
  });

  test("optional fields are written X | None with builtin generics, without their typing imports", () => {
    const module = routePythonModule(
      "from typing import Optional, List\n\n    ids: Optional[List[GeodeId]] = None\n",
    );
    assert.equal(module, "\n    ids: list[GeodeId] | None = None\n");
  });

  test("the typing imports are merged into one, keeping what is still used", () => {
    const module = routePythonModule(
      "from typing import List\nimport x\nfrom typing import Dict, Any\n\n    a: Dict[str, Any]\n    b: List[int]\n",
    );
    assert.equal(
      module,
      "from typing import Any\nimport x\n\n    a: dict[str, Any]\n    b: list[int]\n",
    );
  });

  test("the typing import is dropped once it imports nothing", () => {
    const module = routePythonModule(
      "from typing import Optional\n\n    name: Optional[str] = None\n",
    );
    assert.equal(module, "\n    name: str | None = None\n");
  });
});

describe("modern typing", () => {
  test("unions are written X | Y, nested generics included", () => {
    assert.equal(
      withModernTyping("Optional[Dict[str, Union[float, List[float]]]]"),
      "dict[str, float | list[float]] | None",
    );
  });
});

describe("union optionals", () => {
  test("nested brackets stay inside the union", () => {
    assert.equal(
      withUnionOptionals("Optional[dict[str, list[int]]]"),
      "dict[str, list[int]] | None",
    );
  });
});
