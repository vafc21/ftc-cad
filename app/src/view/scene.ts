/** What the 3D view and the pictures for the AI share: the model and its lights. */
import * as THREE from "three";
import { LineMaterial } from "three/addons/lines/LineMaterial.js";
import { LineSegments2 } from "three/addons/lines/LineSegments2.js";
import { LineSegmentsGeometry } from "three/addons/lines/LineSegmentsGeometry.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";

/** For parts that have no colour of their own. */
const PART_COLOUR = new THREE.Color("#b3bcc6");
/** Darker colours are drawn this light (0 to 1), because on pure black no light makes a shape. */
const DARKEST = 0.27;
const DARK_EDGE = "#161b21";
const LIGHT_EDGE = "#aab4bf";
const EDGE_WIDTH = 1.5;
/** Only corners sharper than this get a line. The engine makes round walls of steps up to 17°. */
const EDGE_ANGLE = 25;

/** The engine's files are in metres with Y up. The app uses millimetres with Z up. */
const TO_MM_Z_UP = new THREE.Matrix4().makeRotationX(Math.PI / 2).scale(new THREE.Vector3(1000, 1000, 1000));

/** A model that is ready to draw, in mm with Z up. */
export interface Model {
  object: THREE.Object3D;
  box: THREE.Box3;
  dispose(): void;
}

interface Part {
  colour: THREE.Color;
  faces: THREE.BufferGeometry[];
}

/** Reads a model file. Rejects if it is broken or empty. */
export async function readModel(glb: ArrayBuffer): Promise<Model> {
  // An AI-written design can write its model file itself. It must not make the app load
  // anything else.
  const manager = new THREE.LoadingManager();
  manager.setURLModifier(() => {
    throw new Error("The model refers to another file.");
  });
  const { scene, parser } = await new GLTFLoader(manager).parseAsync(glb, "");
  scene.applyMatrix4(TO_MM_Z_UP);
  scene.updateMatrixWorld(true);

  // Each face of a part is a mesh of its own in the file.
  const parts = new Map<string, Part>();
  scene.traverse((object) => {
    if (!(object instanceof THREE.Mesh)) return;
    const key = `${parser.associations.get(object)?.meshes} ${object.matrixWorld.elements}`;
    const hasColour = parser.associations.get(object.material) !== undefined;
    const colour = hasColour ? object.material.color : PART_COLOUR;
    const part: Part = parts.get(key) ?? { colour, faces: [] };
    part.faces.push(faceOf(object));
    parts.set(key, part);
  });
  if (parts.size === 0) throw new Error("The model is empty.");
  return build([...parts.values()]);
}

/** A face at its place in the model, without what is not drawn. */
function faceOf(mesh: THREE.Mesh): THREE.BufferGeometry {
  const face = mesh.geometry.clone().applyMatrix4(mesh.matrixWorld);
  if (!face.attributes.normal) face.computeVertexNormals();
  for (const name of Object.keys(face.attributes)) {
    if (name !== "position" && name !== "normal") face.deleteAttribute(name);
  }
  if (!face.index) face.setIndex(Array.from({ length: face.attributes.position.count }, (_, i) => i));
  return face;
}

/** Puts all parts in one mesh and all edges in one or two, because each one costs time to draw. */
function build(parts: Part[]): Model {
  const edges = { [DARK_EDGE]: [] as number[], [LIGHT_EDGE]: [] as number[] };
  const solids = parts.map((part) => {
    const solid = merge(part.faces);
    const { h, s, l } = part.colour.getHSL({ h: 0, s: 0, l: 0 }, THREE.SRGBColorSpace);
    const colour = new THREE.Color().setHSL(h, s, Math.max(l, DARKEST), THREE.SRGBColorSpace);
    const count = solid.attributes.position.count;
    const colours = new Float32Array(3 * count);
    for (let i = 0; i < count; i++) colour.toArray(colours, 3 * i);
    solid.setAttribute("color", new THREE.BufferAttribute(colours, 3));
    const list = edges[l <= DARKEST ? LIGHT_EDGE : DARK_EDGE];
    for (const value of new THREE.EdgesGeometry(solid, EDGE_ANGLE).attributes.position.array) list.push(value);
    return solid;
  });

  const geometry = merge(solids);
  geometry.computeBoundingBox();
  const box = geometry.boundingBox!;
  if (!Number.isFinite(box.getSize(new THREE.Vector3()).length())) throw new Error("The model has no size.");
  // The offset moves the faces back a little, so that edges are drawn in front of them.
  const material = new THREE.MeshLambertMaterial({
    vertexColors: true,
    polygonOffset: true,
    polygonOffsetFactor: 1,
    polygonOffsetUnits: 1,
  });
  const object = new THREE.Group().add(new THREE.Mesh(geometry, material));
  const used: { dispose(): void }[] = [geometry, material];
  for (const [color, positions] of Object.entries(edges)) {
    if (positions.length === 0) continue;
    const lines = new LineSegmentsGeometry().setPositions(positions);
    const lineMaterial = new LineMaterial({ color, linewidth: EDGE_WIDTH });
    object.add(new LineSegments2(lines, lineMaterial));
    used.push(lines, lineMaterial);
  }
  return { object, box, dispose: () => used.forEach((item) => item.dispose()) };
}

function merge(geometries: THREE.BufferGeometry[]): THREE.BufferGeometry {
  const merged = mergeGeometries(geometries);
  if (!merged) throw new Error("The faces of the model don't belong together.");
  return merged;
}

/** Light from above and from over the viewer's left shoulder, so that no visible side is black. */
export function addLights(scene: THREE.Scene, camera: THREE.Camera): void {
  const sky = new THREE.HemisphereLight("#ffffff", "#7d858f", 1.7);
  sky.position.set(0, 0, 1);
  const lamp = new THREE.DirectionalLight("#ffffff", 1.9);
  lamp.position.set(-0.5, 0.7, 1);
  lamp.target.position.set(0, 0, 0);
  camera.add(lamp, lamp.target); // both move with the camera
  scene.add(camera, sky);
}
