/* Leafy Digital Twin — 3D shop floor (Three.js).
 *
 * Each twin is a small 3D model anchored in a labelled plant zone. A CSS2D
 * "pin" label is parented to the asset, so it always sits above the asset's
 * bounding box regardless of camera angle.
 */

import * as THREE from "https://unpkg.com/three@0.160.0/build/three.module.js";
import { OrbitControls } from "https://unpkg.com/three@0.160.0/examples/jsm/controls/OrbitControls.js";
import { CSS2DRenderer, CSS2DObject } from "https://unpkg.com/three@0.160.0/examples/jsm/renderers/CSS2DRenderer.js";

// ---------------------------------------------------------------------------
// Color ramp by risk
// ---------------------------------------------------------------------------
const RISK_COLORS = {
  low: 0x00ed64,        // MongoDB green
  medium: 0xfbb83a,     // amber
  high: 0xf2613f,       // orange
  critical: 0xff3b30,   // red
};

function riskColor(score) {
  if (score == null) return RISK_COLORS.low;
  if (score >= 0.85) return RISK_COLORS.critical;
  if (score >= 0.65) return RISK_COLORS.high;
  if (score >= 0.4) return RISK_COLORS.medium;
  return RISK_COLORS.low;
}

function riskLabel(score) {
  if (score == null) return "low";
  if (score >= 0.85) return "critical";
  if (score >= 0.65) return "high";
  if (score >= 0.4) return "medium";
  return "low";
}

const ASSET_DISPLAY_NAMES = {
  welding_robot: "Welding Robot",
  paint_booth: "Paint Booth",
  conveyor: "Conveyor",
  cnc: "CNC Mill",
  agv: "AGV",
  inspection_station: "Inspection",
};

// ---------------------------------------------------------------------------
// Asset factories — each returns a THREE.Group with userData:
//   { riskMeshes: [Material], anim?: function(t), modelHeight: number }
// modelHeight is the approximate top-of-bounding-box in local Y so we can
// anchor labels at the correct height.
// ---------------------------------------------------------------------------

function makeWeldingRobot() {
  const g = new THREE.Group();
  const baseMat = new THREE.MeshStandardMaterial({ color: 0x222a33, metalness: 0.6, roughness: 0.4 });
  const accentMat = new THREE.MeshStandardMaterial({ color: RISK_COLORS.low, emissive: RISK_COLORS.low, emissiveIntensity: 0.4 });

  const base = new THREE.Mesh(new THREE.CylinderGeometry(1.4, 1.6, 0.6, 24), baseMat);
  base.position.y = 0.3;
  g.add(base);

  const column = new THREE.Mesh(new THREE.CylinderGeometry(0.7, 0.7, 2.6, 16), baseMat);
  column.position.y = 1.9;
  g.add(column);

  const shoulder = new THREE.Mesh(new THREE.SphereGeometry(0.75, 16, 12), accentMat);
  shoulder.position.set(0, 3.2, 0);
  g.add(shoulder);

  const upperArm = new THREE.Mesh(new THREE.BoxGeometry(0.6, 2.4, 0.6), baseMat);
  upperArm.position.set(0.0, 4.2, 0.4);
  upperArm.rotation.x = -0.5;
  g.add(upperArm);

  const elbow = new THREE.Mesh(new THREE.SphereGeometry(0.5, 12, 10), accentMat);
  elbow.position.set(0.0, 5.0, 1.4);
  g.add(elbow);

  const forearm = new THREE.Mesh(new THREE.BoxGeometry(0.5, 2.0, 0.5), baseMat);
  forearm.position.set(0.0, 4.6, 2.6);
  forearm.rotation.x = -1.2;
  g.add(forearm);

  const torch = new THREE.Mesh(new THREE.ConeGeometry(0.25, 0.7, 12), new THREE.MeshStandardMaterial({ color: 0xaaaaaa, metalness: 0.9 }));
  torch.position.set(0.0, 3.7, 3.4);
  torch.rotation.x = Math.PI;
  g.add(torch);

  g.userData.riskMeshes = [accentMat];
  g.userData.modelHeight = 5.6;
  g.userData.anim = (t) => {
    upperArm.rotation.x = -0.4 + 0.15 * Math.sin(t * 1.2);
    forearm.rotation.x = -1.1 + 0.2 * Math.sin(t * 1.5 + 1.1);
  };
  return g;
}

function makePaintBooth() {
  const g = new THREE.Group();
  const shellMat = new THREE.MeshStandardMaterial({
    color: 0x2e3946, metalness: 0.3, roughness: 0.5, transparent: true, opacity: 0.55,
  });
  const innerMat = new THREE.MeshStandardMaterial({
    color: RISK_COLORS.low, emissive: RISK_COLORS.low, emissiveIntensity: 0.45,
    transparent: true, opacity: 0.35,
  });
  const shell = new THREE.Mesh(new THREE.BoxGeometry(8, 4.5, 5.5), shellMat);
  shell.position.y = 2.25; g.add(shell);
  const interior = new THREE.Mesh(new THREE.BoxGeometry(7.4, 3.8, 5.0), innerMat);
  interior.position.y = 2.25; g.add(interior);
  const roof = new THREE.Mesh(new THREE.BoxGeometry(8.4, 0.4, 5.8), new THREE.MeshStandardMaterial({ color: 0x1c232c }));
  roof.position.y = 4.7; g.add(roof);
  for (let i = -1; i <= 1; i += 2) {
    const noz = new THREE.Mesh(new THREE.CylinderGeometry(0.08, 0.08, 0.5, 8), new THREE.MeshStandardMaterial({ color: 0xcccccc }));
    noz.position.set(i * 1.5, 4.2, 0); g.add(noz);
  }
  g.userData.riskMeshes = [innerMat];
  g.userData.modelHeight = 5.0;
  g.userData.anim = (t) => { innerMat.opacity = 0.25 + 0.15 * (0.5 + 0.5 * Math.sin(t * 2.2)); };
  return g;
}

function makeConveyor() {
  const g = new THREE.Group();
  const frameMat = new THREE.MeshStandardMaterial({ color: 0x3a4452, metalness: 0.4, roughness: 0.6 });
  const beltMat = new THREE.MeshStandardMaterial({ color: 0x1e242c, metalness: 0.1, roughness: 0.9 });
  const sideMat = new THREE.MeshStandardMaterial({ color: RISK_COLORS.low, emissive: RISK_COLORS.low, emissiveIntensity: 0.5 });

  const belt = new THREE.Mesh(new THREE.BoxGeometry(14, 0.3, 2.0), beltMat);
  belt.position.y = 0.65; g.add(belt);
  const railL = new THREE.Mesh(new THREE.BoxGeometry(14, 0.25, 0.15), sideMat);
  railL.position.set(0, 0.85, 1.05); g.add(railL);
  const railR = new THREE.Mesh(new THREE.BoxGeometry(14, 0.25, 0.15), sideMat);
  railR.position.set(0, 0.85, -1.05); g.add(railR);
  for (let x = -6; x <= 6; x += 3) {
    const leg = new THREE.Mesh(new THREE.BoxGeometry(0.3, 0.6, 0.3), frameMat);
    leg.position.set(x, 0.3, 0.95); g.add(leg);
    const leg2 = leg.clone(); leg2.position.z = -0.95; g.add(leg2);
  }
  const carBody = new THREE.Mesh(new THREE.BoxGeometry(2.4, 0.9, 1.4), new THREE.MeshStandardMaterial({ color: 0xe2e8f0 }));
  carBody.position.y = 1.3; g.add(carBody);
  g.userData.riskMeshes = [sideMat];
  g.userData.modelHeight = 2.0;
  g.userData.anim = (t) => { carBody.position.x = ((t * 1.5) % 14) - 7; };
  return g;
}

function makeCNC() {
  const g = new THREE.Group();
  const bodyMat = new THREE.MeshStandardMaterial({ color: 0x394453, metalness: 0.5, roughness: 0.4 });
  const glassMat = new THREE.MeshStandardMaterial({
    color: RISK_COLORS.low, emissive: RISK_COLORS.low, emissiveIntensity: 0.45,
    transparent: true, opacity: 0.45,
  });
  const body = new THREE.Mesh(new THREE.BoxGeometry(4.5, 3.2, 4.0), bodyMat);
  body.position.y = 1.6; g.add(body);
  const window_ = new THREE.Mesh(new THREE.BoxGeometry(3.4, 1.6, 0.05), glassMat);
  window_.position.set(0, 2.2, 2.03); g.add(window_);
  const spindle = new THREE.Mesh(new THREE.CylinderGeometry(0.18, 0.18, 1.2, 12), new THREE.MeshStandardMaterial({ color: 0xcfd6df, metalness: 0.9 }));
  spindle.position.set(0, 2.4, 0); g.add(spindle);
  const beacon = new THREE.Mesh(new THREE.SphereGeometry(0.25, 12, 10), glassMat);
  beacon.position.set(1.9, 3.5, 0); g.add(beacon);
  g.userData.riskMeshes = [glassMat];
  g.userData.modelHeight = 3.8;
  g.userData.anim = (t) => { spindle.rotation.y = t * 8; };
  return g;
}

function makeAGV() {
  const g = new THREE.Group();
  const bodyMat = new THREE.MeshStandardMaterial({ color: RISK_COLORS.low, emissive: RISK_COLORS.low, emissiveIntensity: 0.4 });
  const trayMat = new THREE.MeshStandardMaterial({ color: 0x2c3744, metalness: 0.5 });
  const body = new THREE.Mesh(new THREE.BoxGeometry(2.2, 0.6, 1.4), bodyMat);
  body.position.y = 0.4; g.add(body);
  const tray = new THREE.Mesh(new THREE.BoxGeometry(1.8, 0.15, 1.1), trayMat);
  tray.position.y = 0.78; g.add(tray);
  for (const x of [-0.8, 0.8]) {
    for (const z of [-0.55, 0.55]) {
      const w = new THREE.Mesh(new THREE.CylinderGeometry(0.22, 0.22, 0.2, 12), new THREE.MeshStandardMaterial({ color: 0x111418 }));
      w.position.set(x, 0.2, z); w.rotation.x = Math.PI / 2; g.add(w);
    }
  }
  const path = [
    new THREE.Vector3(0, 0, 0),
    new THREE.Vector3(8, 0, 0),
    new THREE.Vector3(8, 0, 8),
    new THREE.Vector3(0, 0, 8),
  ];
  g.userData.path = path;
  g.userData.pathPhase = Math.random();
  g.userData.riskMeshes = [bodyMat];
  g.userData.modelHeight = 1.2;
  g.userData.anim = (t) => {
    const segs = path.length;
    const total = (t * 0.15 + g.userData.pathPhase) % 1.0;
    const fSeg = total * segs;
    const i = Math.floor(fSeg);
    const f = fSeg - i;
    const a = path[i];
    const b = path[(i + 1) % segs];
    g.position.x = g.userData.basePos.x + a.x + (b.x - a.x) * f;
    g.position.z = g.userData.basePos.z + a.z + (b.z - a.z) * f;
    g.rotation.y = Math.atan2(b.x - a.x, b.z - a.z);
  };
  return g;
}

function makeInspectionStation() {
  const g = new THREE.Group();
  const frameMat = new THREE.MeshStandardMaterial({ color: 0x2e3743, metalness: 0.4, roughness: 0.5 });
  const camMat = new THREE.MeshStandardMaterial({ color: RISK_COLORS.low, emissive: RISK_COLORS.low, emissiveIntensity: 0.5 });
  for (const x of [-3, 3]) {
    const post = new THREE.Mesh(new THREE.BoxGeometry(0.35, 4.5, 0.35), frameMat);
    post.position.set(x, 2.25, 0); g.add(post);
  }
  const cross = new THREE.Mesh(new THREE.BoxGeometry(6.4, 0.35, 0.35), frameMat);
  cross.position.set(0, 4.4, 0); g.add(cross);
  const cam = new THREE.Mesh(new THREE.BoxGeometry(1.2, 0.7, 0.9), camMat);
  cam.position.set(0, 3.9, 0); g.add(cam);
  const lens = new THREE.Mesh(new THREE.CylinderGeometry(0.25, 0.25, 0.4, 16), new THREE.MeshStandardMaterial({ color: 0x111418 }));
  lens.position.set(0, 3.4, 0); lens.rotation.x = Math.PI / 2; g.add(lens);
  g.userData.riskMeshes = [camMat];
  g.userData.modelHeight = 4.6;
  g.userData.anim = (t) => { cam.rotation.y = 0.4 * Math.sin(t * 1.2); };
  return g;
}

const ASSET_FACTORIES = {
  welding_robot: makeWeldingRobot,
  paint_booth: makePaintBooth,
  conveyor: makeConveyor,
  cnc: makeCNC,
  agv: makeAGV,
  inspection_station: makeInspectionStation,
};

// ---------------------------------------------------------------------------
// Zones and twin positions
// ---------------------------------------------------------------------------
const ZONES = [
  { id: "BIW-L3",    label: "Body in White",  color: 0x14283a, x: -22, z: -10, w: 24, d: 16 },
  { id: "PAINT-L1",  label: "Paint Shop",      color: 0x2a1c3a, x:   6, z: -10, w: 22, d: 16 },
  { id: "MACH-L2",   label: "Machining",       color: 0x1f2d2a, x: -22, z:  10, w: 24, d: 14 },
  { id: "FA-L1",     label: "Final Assembly",  color: 0x1c2d3a, x:   6, z:  10, w: 22, d: 14 },
  { id: "LOGISTICS", label: "Logistics",       color: 0x2c281c, x:  32, z:   0, w: 18, d: 26 },
];

const TWIN_POSITIONS = {
  "WELD-A12":  { line: "BIW-L3",    x: -28, z: -12 },
  "CONV-C3":   { line: "BIW-L3",    x: -16, z:  -6 },
  "PAINT-B2":  { line: "PAINT-L1",  x:  11, z: -10 },
  "CNC-M07":   { line: "MACH-L2",   x: -20, z:  12 },
  "INSP-S5":   { line: "FA-L1",     x:  10, z:  12 },
  "AGV-12":    { line: "LOGISTICS", x:  30, z:  -4 },
};

// ---------------------------------------------------------------------------
// Build a CSS2D pin label that lives above the asset
// ---------------------------------------------------------------------------
function buildPinElement(twin) {
  const root = document.createElement("div");
  root.className = "asset-pin";
  root.dataset.twinId = twin._id;
  root.dataset.risk = riskLabel((twin.predictedRisk || {}).score || 0);
  root.innerHTML = `
    <div class="pin-card">
      <span class="pin-type"></span>
      <span class="pin-id">${twin._id}</span>
      <span class="pin-risk"></span>
    </div>
    <div class="pin-stem"></div>
    <div class="pin-tip"></div>
  `;
  return root;
}

function updatePinElement(root, twin) {
  const pr = twin.predictedRisk || {};
  const score = pr.score ?? 0;
  const lvl = riskLabel(score);
  root.dataset.risk = lvl;
  root.querySelector(".pin-type").textContent = ASSET_DISPLAY_NAMES[twin.type] || twin.type;
  root.querySelector(".pin-id").textContent = twin._id;
  root.querySelector(".pin-risk").textContent = `${Math.round(score * 100)}%`;
}

// ---------------------------------------------------------------------------
// ShopFloorScene
// ---------------------------------------------------------------------------
export class ShopFloorScene {
  constructor(container) {
    this.container = container;
    this.twinObjects = new Map();  // id -> THREE.Group
    this.twinLabels = new Map();   // id -> CSS2DObject
    this.twinData = new Map();     // id -> last twin doc
    this._raycaster = new THREE.Raycaster();
    this._pointer = new THREE.Vector2();
    this._hovered = null;
    this._selected = null;
    this._init();
  }

  _init() {
    const c = this.container;
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x070b10);
    this.scene.fog = new THREE.Fog(0x070b10, 90, 220);

    this.camera = new THREE.PerspectiveCamera(45, c.clientWidth / c.clientHeight, 0.1, 1000);
    this.camera.position.set(38, 52, 60);

    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.setSize(c.clientWidth, c.clientHeight);
    this.renderer.domElement.style.position = "absolute";
    this.renderer.domElement.style.inset = "0";
    c.appendChild(this.renderer.domElement);

    // CSS2DRenderer renders DOM "label" nodes positioned in 3D world space.
    this.labelRenderer = new CSS2DRenderer();
    this.labelRenderer.setSize(c.clientWidth, c.clientHeight);
    this.labelRenderer.domElement.style.position = "absolute";
    this.labelRenderer.domElement.style.inset = "0";
    this.labelRenderer.domElement.style.pointerEvents = "none";
    c.appendChild(this.labelRenderer.domElement);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.target.set(0, 0, 0);
    this.controls.maxPolarAngle = Math.PI / 2.05;
    this.controls.minDistance = 18;
    this.controls.maxDistance = 150;
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.update();

    this._setupLights();
    this._setupFloor();
    this._setupZones();
    this._setupHoverRing();

    this.renderer.domElement.addEventListener("pointermove", (e) => this._onPointerMove(e));
    this.renderer.domElement.addEventListener("click", () => this._onClick());
    window.addEventListener("resize", () => this._onResize());

    this._tStart = performance.now();
    this._animate();
  }

  _setupLights() {
    this.scene.add(new THREE.AmbientLight(0xffffff, 0.4));
    const sun = new THREE.DirectionalLight(0xffffff, 0.85);
    sun.position.set(40, 80, 30);
    this.scene.add(sun);
    const back = new THREE.DirectionalLight(0x6cf3a0, 0.22);
    back.position.set(-60, 50, -30);
    this.scene.add(back);
  }

  _setupFloor() {
    const floor = new THREE.Mesh(
      new THREE.PlaneGeometry(180, 110),
      new THREE.MeshStandardMaterial({ color: 0x0d141c, roughness: 1, metalness: 0 }),
    );
    floor.rotation.x = -Math.PI / 2;
    floor.position.y = -0.01;
    this.scene.add(floor);

    const grid = new THREE.GridHelper(180, 36, 0x1a2735, 0x121b25);
    grid.position.y = 0;
    this.scene.add(grid);
  }

  _setupZones() {
    for (const z of ZONES) {
      const m = new THREE.Mesh(
        new THREE.PlaneGeometry(z.w, z.d),
        new THREE.MeshStandardMaterial({
          color: z.color, roughness: 1, metalness: 0, transparent: true, opacity: 0.7,
        }),
      );
      m.rotation.x = -Math.PI / 2;
      m.position.set(z.x, 0.01, z.z);
      this.scene.add(m);

      const edge = new THREE.LineSegments(
        new THREE.EdgesGeometry(new THREE.PlaneGeometry(z.w, z.d)),
        new THREE.LineBasicMaterial({ color: 0x223346 }),
      );
      edge.rotation.x = -Math.PI / 2;
      edge.position.set(z.x, 0.02, z.z);
      this.scene.add(edge);

      // Zone label as CSS2DObject pinned to the far edge of the zone.
      const labelDiv = document.createElement("div");
      labelDiv.className = "zone-label";
      labelDiv.textContent = z.label;
      const lblObj = new CSS2DObject(labelDiv);
      lblObj.position.set(z.x, 0.1, z.z + z.d / 2 - 1);
      this.scene.add(lblObj);
    }
  }

  _setupHoverRing() {
    const ring = new THREE.Mesh(
      new THREE.RingGeometry(2.2, 2.6, 48),
      new THREE.MeshBasicMaterial({ color: 0x00ed64, transparent: true, opacity: 0.0, side: THREE.DoubleSide }),
    );
    ring.rotation.x = -Math.PI / 2;
    ring.position.y = 0.03;
    ring.visible = false;
    this.scene.add(ring);
    this._hoverRing = ring;

    const selRing = new THREE.Mesh(
      new THREE.RingGeometry(2.6, 3.0, 48),
      new THREE.MeshBasicMaterial({ color: 0x6cf3a0, transparent: true, opacity: 0.0, side: THREE.DoubleSide }),
    );
    selRing.rotation.x = -Math.PI / 2;
    selRing.position.y = 0.04;
    selRing.visible = false;
    this.scene.add(selRing);
    this._selRing = selRing;
  }

  // ---------------------- public API -----------------------------------------

  setTwins(twins) {
    // Remove dropped twins
    for (const [id, obj] of this.twinObjects) {
      if (!twins.find((t) => t._id === id)) this._removeTwin(id);
    }
    for (const t of twins) this._upsertTwin(t);
  }

  updateTwin(twin) {
    this._upsertTwin(twin);
  }

  focusOn(twinId) {
    const obj = this.twinObjects.get(twinId);
    if (!obj) return;
    this._selected = twinId;
    if (this._selRing) {
      this._selRing.position.x = obj.position.x;
      this._selRing.position.z = obj.position.z;
      this._selRing.visible = true;
      this._selRing.material.opacity = 0.55;
    }
    const targetCam = obj.position.clone().add(new THREE.Vector3(14, 16, 20));
    this._tween(this.camera.position, targetCam, 750);
    this._tween(this.controls.target, obj.position.clone(), 750, () => this.controls.update());
  }

  clearSelection() {
    this._selected = null;
    if (this._selRing) this._selRing.visible = false;
  }

  // ---------------------- internals ------------------------------------------

  _removeTwin(id) {
    const obj = this.twinObjects.get(id);
    if (obj) this.scene.remove(obj);
    this.twinObjects.delete(id);
    this.twinLabels.delete(id);
    this.twinData.delete(id);
  }

  _upsertTwin(twin) {
    if (!twin || !twin._id) return;
    let obj = this.twinObjects.get(twin._id);
    if (!obj) {
      const factory = ASSET_FACTORIES[twin.type];
      if (!factory) return;
      obj = factory();
      const pos = TWIN_POSITIONS[twin._id] || { x: 0, z: 0 };
      obj.position.set(pos.x, 0, pos.z);
      obj.userData.basePos = obj.position.clone();
      obj.userData.twinId = twin._id;
      obj.userData.type = twin.type;
      this.scene.add(obj);
      this.twinObjects.set(twin._id, obj);

      // CSS2D pin label
      const el = buildPinElement(twin);
      el.style.pointerEvents = "auto";
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        this._emitSelected(twin._id);
      });
      const pin = new CSS2DObject(el);
      pin.position.set(0, (obj.userData.modelHeight || 3) + 1.5, 0);
      obj.add(pin);
      this.twinLabels.set(twin._id, pin);
    }

    this._applyRisk(obj, twin);
    const el = this.twinLabels.get(twin._id)?.element;
    if (el) updatePinElement(el, twin);
    this.twinData.set(twin._id, twin);
  }

  _applyRisk(obj, twin) {
    const pr = (twin.predictedRisk || {}).score || 0;
    const c = new THREE.Color(riskColor(pr));
    for (const m of obj.userData.riskMeshes || []) {
      if (!m) continue;
      m.color = c;
      if (m.emissive) {
        m.emissive = c;
        m.emissiveIntensity = 0.4 + 0.5 * pr;
      }
    }
    obj.userData.riskScore = pr;
  }

  _animate() {
    requestAnimationFrame(() => this._animate());
    const t = (performance.now() - this._tStart) / 1000;
    for (const obj of this.twinObjects.values()) {
      if (obj.userData.anim) obj.userData.anim(t);
    }
    // Pulse the hover ring + selection ring
    if (this._hoverRing && this._hoverRing.visible) {
      this._hoverRing.material.opacity = 0.35 + 0.2 * (0.5 + 0.5 * Math.sin(t * 4));
    }
    if (this._selRing && this._selRing.visible) {
      this._selRing.material.opacity = 0.45 + 0.2 * (0.5 + 0.5 * Math.sin(t * 2.4));
    }
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
    this.labelRenderer.render(this.scene, this.camera);
  }

  _onPointerMove(e) {
    const rect = this.renderer.domElement.getBoundingClientRect();
    this._pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
    this._pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
    this._raycaster.setFromCamera(this._pointer, this.camera);
    const hits = this._raycaster.intersectObjects([...this.twinObjects.values()], true);
    let twinId = null;
    if (hits.length) {
      let p = hits[0].object;
      while (p && !p.userData?.twinId) p = p.parent;
      twinId = p?.userData?.twinId || null;
    }
    if (twinId !== this._hovered) {
      this._hovered = twinId;
      this.renderer.domElement.style.cursor = twinId ? "pointer" : "default";
      if (twinId) {
        const obj = this.twinObjects.get(twinId);
        this._hoverRing.position.x = obj.position.x;
        this._hoverRing.position.z = obj.position.z;
        this._hoverRing.visible = true;
      } else {
        this._hoverRing.visible = false;
      }
    }
  }

  _onClick() {
    if (this._hovered) this._emitSelected(this._hovered);
  }

  _emitSelected(id) {
    this.focusOn(id);
    this.container.dispatchEvent(new CustomEvent("twin-selected", { detail: { id } }));
  }

  _onResize() {
    const c = this.container;
    this.camera.aspect = c.clientWidth / c.clientHeight;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(c.clientWidth, c.clientHeight);
    this.labelRenderer.setSize(c.clientWidth, c.clientHeight);
  }

  _tween(vec, target, ms, onDone) {
    const start = vec.clone();
    const startT = performance.now();
    const step = (now) => {
      const k = Math.min(1, (now - startT) / ms);
      const ease = k < 0.5 ? 2 * k * k : -1 + (4 - 2 * k) * k;
      vec.x = start.x + (target.x - start.x) * ease;
      vec.y = start.y + (target.y - start.y) * ease;
      vec.z = start.z + (target.z - start.z) * ease;
      if (k < 1) requestAnimationFrame(step);
      else if (onDone) onDone();
    };
    requestAnimationFrame(step);
  }
}
