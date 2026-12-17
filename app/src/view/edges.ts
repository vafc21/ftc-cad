import * as THREE from "three";
import { TOO_BIG } from "./glb";

/** Only corners sharper than this get a line. The engine makes round walls of steps up to 17°. */
const SHARP = Math.cos(THREE.MathUtils.degToRad(25));
/** Corners of triangles are the same if they are equal in steps of 0.0001 mm. */
const STEPS_PER_MM = 10_000;
const MATCHED = -1;
const UNKNOWN = -1;

/**
 * The lines of a part, as x, y and z of both ends: where two triangles meet at a sharp corner, and
 * where a surface ends. Finds the same lines as EdgesGeometry of three.js, but counts on the way and
 * throws `TOO_BIG` as soon as there are more than `most`.
 */
export function findEdges({ index, attributes: { position } }: THREE.BufferGeometry, most: number): number[] {
  const lines: number[] = [];
  const addLine = (from: number, to: number) => {
    for (const i of [from, to]) lines.push(position.getX(i), position.getY(i), position.getZ(i));
  };

  // One number for each place, because the faces of a part have their own copies of shared corners.
  const places = new Map<string, number>();
  const known = new Float64Array(position.count).fill(UNKNOWN);
  const placeOf = (corner: number): number => {
    if (known[corner] === UNKNOWN) {
      const [x, y, z] = [position.getX(corner), position.getY(corner), position.getZ(corner)].map((mm) =>
        Math.round(mm * STEPS_PER_MM),
      );
      const key = `${x},${y},${z}`;
      known[corner] = places.get(key) ?? places.size;
      places.set(key, known[corner]);
    }
    return known[corner];
  };

  const normals = new Float64Array(index!.count);
  const [a, b, c, normal] = [new THREE.Vector3(), new THREE.Vector3(), new THREE.Vector3(), new THREE.Vector3()];
  const turn = (first: number, second: number) =>
    normals[first] * normals[second] +
    normals[first + 1] * normals[second + 1] +
    normals[first + 2] * normals[second + 2];

  // Each edge, from one place to another, with where in the index it begins. The triangle on its
  // other side has the same edge the other way round.
  const edges = new Map<number, number>();
  let open = 0;
  for (let triangle = 0; triangle < index!.count; triangle += 3) {
    const corners = [index!.getX(triangle), index!.getX(triangle + 1), index!.getX(triangle + 2)];
    const at = corners.map(placeOf);
    if (at[0] === at[1] || at[1] === at[2] || at[2] === at[0]) continue; // it has no area
    a.fromBufferAttribute(position, corners[0]);
    b.fromBufferAttribute(position, corners[1]);
    c.fromBufferAttribute(position, corners[2]);
    THREE.Triangle.getNormal(a, b, c, normal).toArray(normals, triangle);
    for (let i = 0; i < 3; i++) {
      const next = (i + 1) % 3;
      const edge = at[i] * position.count + at[next];
      const back = at[next] * position.count + at[i];
      const other = edges.get(back) ?? MATCHED;
      if (other !== MATCHED) {
        if (turn(triangle, other - (other % 3)) <= SHARP) addLine(corners[i], corners[next]);
        edges.set(back, MATCHED);
        open--;
      } else if (!edges.has(edge)) {
        edges.set(edge, triangle + i);
        open++;
      }
    }
    if (lines.length / 6 + open > most) throw TOO_BIG;
  }
  for (const start of edges.values()) {
    if (start !== MATCHED) addLine(index!.getX(start), index!.getX(start - (start % 3) + ((start + 1) % 3)));
  }
  return lines;
}
