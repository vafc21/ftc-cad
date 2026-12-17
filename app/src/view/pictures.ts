import * as THREE from "three";
import { addLights, readModel } from "./scene";

const SIZE = 768;
const MARGIN = 1.08;
const BACKGROUND = "#f4f6f8";

type View = "iso" | "front" | "top" | "right";

/** Where the camera is, as seen from the model. */
const VIEWS: Record<View, [x: number, y: number, z: number]> = {
  iso: [1, -1, 1],
  front: [0, -1, 0],
  top: [0, 0, 1],
  right: [1, 0, 0],
};

/**
 * Takes one picture from each side for the AI, 768 x 768 and fitted to the model. They are drawn
 * out of sight, without perspective, and don't depend on the theme. Rejects with an `EngineError` if
 * the file is broken or too big.
 */
export async function takePictures(glb: ArrayBuffer): Promise<{ view: View; png_base64: string }[]> {
  const model = readModel(glb);
  let renderer: THREE.WebGLRenderer | undefined;
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    renderer.setPixelRatio(1);
    renderer.setSize(SIZE, SIZE, false);
    renderer.setClearColor(BACKGROUND);
    const scene = new THREE.Scene().add(model.object);
    const camera = new THREE.OrthographicCamera();
    addLights(scene, camera);

    const pictures = [];
    for (const view of Object.keys(VIEWS) as View[]) {
      lookAt(camera, model.box, view);
      renderer.render(scene, camera);
      pictures.push({ view, png_base64: renderer.domElement.toDataURL("image/png").split(",")[1] });
    }
    return pictures;
  } finally {
    model.dispose();
    renderer?.dispose();
    renderer?.forceContextLoss(); // a browser allows only a few drawings at once
  }
}

function lookAt(camera: THREE.OrthographicCamera, box: THREE.Box3, view: View): void {
  const center = box.getCenter(new THREE.Vector3());
  camera.up.set(0, view === "top" ? 1 : 0, view === "top" ? 0 : 1);
  camera.position.set(...VIEWS[view]).add(center);
  camera.lookAt(center);
  camera.updateMatrixWorld();
  const seen = box.clone().applyMatrix4(camera.matrixWorldInverse);
  const half = Math.max(seen.max.x, seen.max.y) * MARGIN;
  [camera.left, camera.right, camera.bottom, camera.top] = [-half, half, -half, half];
  [camera.near, camera.far] = [-seen.max.z - half, -seen.min.z + half];
  camera.updateProjectionMatrix();
}
