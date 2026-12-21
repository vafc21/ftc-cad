import * as THREE from "three";
import type { Vec3 } from "../lib/robot";

const { degToRad } = THREE.MathUtils;

/**
 * Where an item of a robot is: turned by `turn` degrees about the fixed X, then Y, then Z axis, then moved
 * by `at` mm. So a point p is placed at `at + Rz·Ry·Rx·p`, as protocol/fixtures/robot/turns.json pins.
 */
export function placement(at: Vec3, turn: Vec3): THREE.Matrix4 {
  const [a, b, c] = turn.map(degToRad);
  // three.js's "ZYX" order is the matrix Rz·Ry·Rx.
  const rotation = new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(a, b, c, "ZYX"));
  return rotation.setPosition(...at);
}
