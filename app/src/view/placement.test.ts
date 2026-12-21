import * as THREE from "three";
import { expect, test } from "vitest";
import turns from "../../../protocol/fixtures/robot/turns.json";
import type { Vec3 } from "../lib/robot";
import { placement } from "./placement";

interface Case {
  at: Vec3;
  turn: Vec3;
  point: Vec3;
  expected: Vec3;
}

test.for(turns.cases as Case[])("at $at turned $turn, $point is at $expected", ({ at, turn, point, expected }) => {
  const placed = new THREE.Vector3(...point).applyMatrix4(placement(at, turn)).toArray();
  placed.forEach((value, i) => expect(Math.abs(value - expected[i]), `${placed} ≠ ${expected}`).toBeLessThan(1e-9));
});
