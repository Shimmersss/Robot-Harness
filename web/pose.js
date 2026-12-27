import {
  Box3, BufferAttribute, BufferGeometry, Color, DirectionalLight, GridHelper,
  Group, HemisphereLight, Mesh, MeshStandardMaterial, OrbitControls, PerspectiveCamera,
  Scene, Vector3, WebGLRenderer,
} from "/assets/three/viewer.min.js";

const assetRoot = "/assets/kuavo-s45/";
const sensorOrder = [
  ...["l", "r"].flatMap(side => Array.from({length: 6}, (_, i) => `leg_${side}${i + 1}_joint`)),
  ...["l", "r"].flatMap(side => Array.from({length: 7}, (_, i) => `zarm_${side}${i + 1}_joint`)),
  "zhead_1_joint", "zhead_2_joint",
];
let model;
let latest;
let receivedAt;
let replayFrame;
let twinFrame;

function transform(object, [xyz, rpy]) {
  object.position.fromArray(xyz);
  object.rotation.set(...rpy, "ZYX");
}

async function loadModel() {
  const [spec, bytes] = await Promise.all([
    fetch(assetRoot + "model.json").then(response => {
      if (!response.ok) throw new Error("模型描述无法读取");
      return response.json();
    }),
    fetch(assetRoot + "meshes.bin").then(response => {
      if (!response.ok) throw new Error("模型网格无法读取");
      return response.arrayBuffer();
    }),
  ]);
  for (const visual of spec.visuals) {
    const geometry = new BufferGeometry();
    const {offset, vertices, triangles} = visual;
    geometry.setAttribute("position", new BufferAttribute(new Float32Array(bytes, offset, vertices * 3), 3));
    geometry.setIndex(new BufferAttribute(new Uint32Array(bytes, offset + vertices * 12, triangles * 3), 1));
    geometry.computeVertexNormals();
    visual.geometry = geometry;
    visual.material = new MeshStandardMaterial({
      color: new Color().setRGB(...visual.rgb), metalness: 0.25, roughness: 0.65,
    });
  }
  return spec;
}

// 工程网格只带头部边框。首页为它画一层弧形深色面罩，独立于现场、回放与双臂比对。
function addVisor(head) {
  const vertices = [], indices = [];
  const rows = 24, columns = 48;
  for (let row = 0; row <= rows; row++) {
    const latitude = Math.PI * (row / rows - .5);
    for (let column = 0; column <= columns; column++) {
      const angle = 2 * Math.PI * column / columns;
      const radius = Math.cos(latitude);
      vertices.push(.038 + .083 * radius * Math.cos(angle), .077 * radius * Math.sin(angle), .066 + .099 * Math.sin(latitude));
      const i = row * (columns + 1) + column, j = i + columns + 1;
      if (row < rows && column < columns) indices.push(i, i + 1, j, j, i + 1, j + 1);
    }
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(new Float32Array(vertices), 3));
  geometry.setIndex(indices);
  geometry.computeVertexNormals();
  head.add(new Mesh(geometry, new MeshStandardMaterial({color: 0x13223b, metalness: .42, roughness: .24})));
}

function buildRobot(spec, overlay, showcase = false) {
  const robot = new Group();
  robot.rotation.x = -Math.PI / 2;
  const links = new Map([["base_link", robot]]);
  const joints = new Map();
  for (const joint of spec.joints) links.set(joint.child, new Group());
  for (const joint of spec.joints) {
    const frame = new Group();
    transform(frame, joint.origin);
    const child = links.get(joint.child);
    frame.add(child);
    links.get(joint.parent).add(frame);
    if (joint.axis) joints.set(joint.name, [child, new Vector3().fromArray(joint.axis).normalize()]);
  }
  const graphite = showcase && new MeshStandardMaterial({color: 0x364665, metalness: .38, roughness: .45});
  if (showcase && links.has("zhead_2_link")) addVisor(links.get("zhead_2_link"));
  for (const visual of spec.visuals) {
    if (overlay && !/^(zarm_|[lr]_hand_)/.test(visual.link)) continue;
    const trim = showcase && /camera|radar|zhead_1|zarm_[lr][146]|leg_[lr][125]/.test(visual.link);
    const mesh = new Mesh(visual.geometry, overlay || (trim ? graphite : visual.material));
    transform(mesh, visual.origin);
    mesh.scale.fromArray(visual.scale);
    links.get(visual.link).add(mesh);
  }
  return {robot, joints: sensorOrder.map(name => joints.get(name))};
}

async function setup(stage) {
  const status = stage.querySelector(".pose-status");
  const canvas = stage.querySelector("canvas");
  const overview = stage.closest("#overview") !== null;
  const twin = stage.hasAttribute("data-twin");
  const replay = stage.hasAttribute("data-replay");
  const tools = stage.querySelector(".pose-tools");
  let renderer;
  try {
    const spec = await (model ??= loadModel());
    const {robot, joints} = buildRobot(spec, null, overview);
    renderer = new WebGLRenderer({canvas, alpha: true, antialias: true});
    renderer.setPixelRatio(overview ? 2 : Math.min(2, devicePixelRatio));
    const scene = new Scene();
    scene.add(robot, new HemisphereLight(0xe1f5ff, 0x75839a, 1.5));
    const ghost = twin ? buildRobot(spec, new MeshStandardMaterial({
      color:0xff8d22, transparent:true, opacity:.38, depthWrite:false,
    })) : null;
    if (ghost) scene.add(ghost.robot);
    const key = new DirectionalLight(0xffffff, 2);
    key.position.set(2, 3, 4);
    scene.add(key);
    const rim = new DirectionalLight(0x79bdff, 1.3);
    rim.position.set(-2, 1, -2);
    scene.add(rim);
    const bounds = new Box3().setFromObject(robot);
    const center = bounds.getCenter(new Vector3());
    const height = bounds.getSize(new Vector3()).y;
    const grid = new GridHelper(3.6, 18, 0x47677c, 0x274357);
    grid.position.y = bounds.min.y;
    grid.material.transparent = true;
    grid.material.opacity = 0.45;
    if (!overview) scene.add(grid);
    if (overview) {
      const fill = new DirectionalLight(0x8dbaff, 1.4);
      fill.position.set(1, 0, -3);
      key.position.set(3, 5, 2);
      rim.intensity = 2.8;
      scene.add(fill);
    }

    const camera = new PerspectiveCamera(38, 1, 0.02, 30);
    camera.position.copy(center).add(new Vector3(2.65, 0.45, 1.15));
    const orbit = new OrbitControls(camera, canvas);
    orbit.target.copy(center);
    orbit.enablePan = false;
    orbit.minDistance = 0.7;
    orbit.maxDistance = 7;
    const portrait = center.clone().add(new Vector3(0, height * .245, 0));
    function frameOverview(full) {
      const button = tools.querySelector('[data-pose-view="full"]');
      button.setAttribute("aria-pressed", String(full));
      button.querySelector("span").textContent = full ? "近景" : "全身";
      button.title = full ? "切换近景视图" : "切换全身视图";
      orbit.target.copy(full ? center : portrait);
      camera.position.copy(orbit.target).add(
        new Vector3(1, .13, .46).setLength(height * (full ? 2.19 : 1.22))
      );
    }
    if (overview) {
      frameOverview(false);
      // 首页滚轮用于页面滚动，放大和缩小由近景和全身按钮控制。
      orbit.enableZoom = false;
    }
    orbit.update();
    const initial = camera.position.clone();
    let oldWidth, oldHeight;
    let renderedPose;
    let wasLive;
    let dirty = true;

    function render() {
      if (document.hidden || stage.closest("[hidden]")) return;
      const angles = twin ? twinFrame?.joints : replay ? replayFrame?.joints : performance.now() - receivedAt < 2000 ? latest : null;
      const available = Boolean(angles);
      if (available !== wasLive) {
        wasLive = available;
        canvas.hidden = (replay || twin) && !available;
        stage.toggleAttribute("data-active", !canvas.hidden);
        if (tools) tools.hidden = canvas.hidden;
        const demo = document.documentElement.dataset.preview === "true";
        stage.toggleAttribute("data-live", available && !demo && !twin && !replay);
        status.textContent = twin ? "等待轨迹" : replay ? "等待录制关节数据"
          : available ? (demo ? "示例姿态 · 28 轴" : "实时关节 · 28 轴")
          : overview ? "参考姿态 · 无反馈" : "参考姿态 · 等待实时关节";
        dirty = true;
      }
      if (canvas.hidden) return;
      const {clientWidth: width, clientHeight: h} = stage;
      if (!width || !h) return;
      if (width !== oldWidth || h !== oldHeight) {
        camera.aspect = width / h;
        if (overview) {
          camera.fov = 28;
          camera.setViewOffset(width, h, -width * .105, 0, width, h);
        } else {
          camera.fov = camera.aspect < 1 ? Math.min(68, 38 / camera.aspect) : 38;
        }
        camera.updateProjectionMatrix();
        renderer.setSize(width, h, false);
        oldWidth = width;
        oldHeight = h;
        dirty = true;
      }
      if (angles && angles !== renderedPose) {
        joints.forEach(([node, axis], i) => node.quaternion.setFromAxisAngle(axis, angles[i]));
        renderedPose = angles;
        if (twin) {
          ghost.robot.visible = !!twinFrame.ghost;
          if (twinFrame.ghost) {
            ghost.joints.forEach(([node, axis], i) => node.quaternion.setFromAxisAngle(axis, twinFrame.ghost[i]));
          }
          status.textContent = "双臂 · " + twinFrame.time.toFixed(2) + " 秒";
        }
        if (replay) status.textContent = "录制关节 · " + replayFrame.time.toFixed(2) + " 秒";
        dirty = true;
      } else if (!angles && renderedPose) {
        joints.forEach(([node]) => node.quaternion.identity());
        renderedPose = undefined;
      }
      if (dirty) {
        renderer.render(scene, camera);
        dirty = false;
      }
    }

    orbit.addEventListener("change", () => {
      dirty = true;
      render();
    });
    stage.addEventListener("click", event => {
      const action = event.target.closest("[data-pose-view]")?.dataset.poseView;
      if (!action) return;
      if (overview) {
        frameOverview(action === "full" && event.target.closest("button").getAttribute("aria-pressed") !== "true");
      } else if (action === "reset") camera.position.copy(initial);
      else if (action === "front") camera.position.copy(center).add(new Vector3(height * 1.8, 0.09, 0));
      else if (action === "side") camera.position.copy(center).add(new Vector3(0, 0.09, height * 1.8));
      else {
        const offset = camera.position.clone().sub(center);
        const distance = offset.length() * (action === "closer" ? 0.83 : 1.2);
        offset.setLength(Math.max(orbit.minDistance, Math.min(orbit.maxDistance, distance)));
        camera.position.copy(center).add(offset);
      }
      orbit.update();
    });
    canvas.addEventListener("webglcontextrestored", () => {
      dirty = true;
      render();
    });
    new ResizeObserver(render).observe(stage);
    document.addEventListener(twin ? "kuavo-twin-pose" : replay ? "kuavo-replay-pose" : "kuavo-joints", render);
    document.addEventListener("kuavo-tab", render);
    document.addEventListener("visibilitychange", render);
    setInterval(render, 250);
    render();
  } catch (error) {
    renderer?.dispose();
    if (overview) {
      const fallback = stage.querySelector("[data-fallback]");
      canvas.hidden = tools.hidden = true;
      stage.removeAttribute("data-active");
      stage.removeAttribute("data-live");
      fallback.onload = () => { fallback.hidden = false; };
      fallback.src = fallback.dataset.fallback;
    }
    status.textContent = "3D 视图不可用 · " + error.message;
  }
}

document.addEventListener("kuavo-joints", ({detail}) => {
  if (detail?.age < 2 && Array.isArray(detail.value) && detail.value.length === 28 && detail.value.every(Number.isFinite)) {
    latest = detail.value;
    receivedAt = performance.now() - Math.max(0, detail.age) * 1000;
  } else {
    latest = undefined;
  }
});

document.addEventListener("kuavo-replay-pose", ({detail}) => { replayFrame = detail; });
document.addEventListener("kuavo-twin-pose", ({detail}) => { twinFrame = detail; });
document.querySelectorAll(".pose-stage").forEach(setup);
