"""已知 3D Mesh 刚体物体管理库 + SAM 掩码点云桌面配准定位器（支持 .obj / .ply / .stl）。

核心流程（零重型 3D 库依赖，仅用 NumPy + SciPy + PIL）：
1. **Mesh 导入与规范化**（`MeshAssetStore`）：
   - 解析 `.obj`、`.stl`（ASCII & 二进制）与 `.ply`（ASCII & 二进制）；
   - 自动识别毫米/米单位（若最大包围盒 > 1.5 默认按 mm → m 缩放，也可显式指定 `unit_scale`），
     规范化为「底面贴 `z = 0`、XY 居中 `(0, 0)`」的局部刚体坐标系；
   - 均匀采样约 900 个表面点用于高效配准，并自动计算推荐抓取锚点（也可人工/按 CAD 配置自定义 `grasp_local_xyz`）。
2. **SAM 分割 + 深度反投影 + 可见半球面 3D Mesh 配准**（`locate_mesh_in_rgbd`）：
   - 调用 5090-2 轻量 SAM2 服务将转正头图中的 `point_1000` / `box_1000` 转为像素级二值掩码（若 SAM 离线自动回退局部深度高度掩码）；
   - 将掩码旋回 180° 倒装深度坐标系，反投影全部桌面上方有效深度点到 `base_link` 3D 点云 `P_obs`；
   - 将导入的 3D Mesh 底面贴合到标定桌面 `table_z_m`，仅取 Mesh **朝向相机的可见表面点**与 `P_obs` 做粗网格搜索 + 20 步 SE(2)（`tx, ty, yaw`）修剪 ICP 配准；
   - 彻底消除单视角深度只看到物体前表面导致的视线偏置，直接输出物体真实几何 3D 中心、朝向 `yaw_rad`、精确抓取点 `grasp_xyz` 与配准误差 `fit_rmse_mm`。
"""

from __future__ import annotations

import base64
from datetime import datetime
import io
import json
import math
from pathlib import Path
import re
import struct
from typing import Any

import numpy as np

from pipeline.aspire.sam_perception_service import request_sam_mask

DEFAULT_MESH_STORE_DIR = Path("runs/aspire/meshes")
MESH_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")
ALLOWED_MESH_EXTS = (".obj", ".stl", ".ply")


def _parse_obj_vertices_faces(raw_bytes: bytes) -> tuple[np.ndarray, np.ndarray]:
    verts: list[list[float]] = []
    faces: list[list[int]] = []
    for line in raw_bytes.decode("utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split()
        if parts[0] == "v" and len(parts) >= 4:
            verts.append([float(parts[1]), float(parts[2]), float(parts[3])])
        elif parts[0] == "f" and len(parts) >= 4:
            idxs: list[int] = []
            for tok in parts[1:]:
                vi = int(tok.split("/")[0])
                idxs.append(vi - 1 if vi > 0 else len(verts) + vi)
            for k in range(1, len(idxs) - 1):
                faces.append([idxs[0], idxs[k], idxs[k + 1]])
    if not verts:
        raise ValueError("OBJ 文件未解析到有效顶点")
    v_arr = np.asarray(verts, dtype=np.float64)
    f_arr = np.asarray(faces, dtype=np.int64) if faces else np.zeros((0, 3), dtype=np.int64)
    return v_arr, f_arr


def _parse_stl_vertices_faces(raw_bytes: bytes) -> tuple[np.ndarray, np.ndarray]:
    # 先判断是否二进制 STL（80 字节头 + 4 字节三角形数 + 50*N 字节）
    if len(raw_bytes) >= 84:
        tri_count = struct.unpack("<I", raw_bytes[80:84])[0]
        if len(raw_bytes) == 84 + tri_count * 50 and tri_count > 0:
            verts = np.empty((tri_count * 3, 3), dtype=np.float64)
            offset = 84
            for i in range(tri_count):
                floats = struct.unpack_from("<12f", raw_bytes, offset)
                verts[3 * i] = floats[3:6]
                verts[3 * i + 1] = floats[6:9]
                verts[3 * i + 2] = floats[9:12]
                offset += 50
            faces = np.arange(tri_count * 3, dtype=np.int64).reshape(tri_count, 3)
            return verts, faces

    # ASCII STL
    verts_list: list[list[float]] = []
    for line in raw_bytes.decode("utf-8", errors="ignore").splitlines():
        s = line.strip().lower()
        if s.startswith("vertex "):
            parts = s.split()
            if len(parts) >= 4:
                verts_list.append([float(parts[1]), float(parts[2]), float(parts[3])])
    if len(verts_list) < 3:
        raise ValueError("STL 文件未解析到有效三角面片")
    n_tri = len(verts_list) // 3
    v_arr = np.asarray(verts_list[: n_tri * 3], dtype=np.float64)
    f_arr = np.arange(n_tri * 3, dtype=np.int64).reshape(n_tri, 3)
    return v_arr, f_arr


def _parse_ply_vertices_faces(raw_bytes: bytes) -> tuple[np.ndarray, np.ndarray]:
    header_end = raw_bytes.find(b"end_header\n")
    hdr_sep_len = len(b"end_header\n")
    if header_end < 0:
        header_end = raw_bytes.find(b"end_header\r\n")
        hdr_sep_len = len(b"end_header\r\n")
    if header_end < 0:
        raise ValueError("PLY 文件缺少 end_header")
    header_text = raw_bytes[:header_end].decode("ascii", errors="ignore")
    body = raw_bytes[header_end + hdr_sep_len :]

    fmt = "ascii"
    n_verts = 0
    in_vertex = False
    vertex_props: list[tuple[str, str]] = []
    for line in header_text.splitlines():
        parts = line.strip().split()
        if not parts:
            continue
        if parts[0] == "format" and len(parts) >= 2:
            fmt = parts[1]
        elif parts[0] == "element":
            in_vertex = (len(parts) >= 3 and parts[1] == "vertex")
            if in_vertex:
                n_verts = int(parts[2])
        elif parts[0] == "property" and in_vertex and len(parts) >= 3 and parts[1] != "list":
            vertex_props.append((parts[1], parts[2]))

    if n_verts <= 0:
        raise ValueError("PLY 文件顶点数为 0")

    if fmt == "ascii":
        lines = body.decode("utf-8", errors="ignore").splitlines()
        verts = []
        for ln in lines[:n_verts]:
            p = ln.strip().split()
            if len(p) >= 3:
                verts.append([float(p[0]), float(p[1]), float(p[2])])
        if not verts:
            raise ValueError("ASCII PLY 未读取到顶点")
        return np.asarray(verts, dtype=np.float64), np.zeros((0, 3), dtype=np.int64)

    if fmt in ("binary_little_endian", "binary_big_endian"):
        endian = "<" if fmt == "binary_little_endian" else ">"
        type_map = {
            "char": "b", "int8": "b", "uchar": "B", "uint8": "B",
            "short": "h", "int16": "h", "ushort": "H", "uint16": "H",
            "int": "i", "int32": "i", "uint": "I", "uint32": "I",
            "float": "f", "float32": "f", "double": "d", "float64": "d",
        }
        fmt_str = endian + "".join(type_map.get(t, "f") for t, _ in vertex_props)
        stride = struct.calcsize(fmt_str)
        prop_names = [name for _, name in vertex_props]
        ix = prop_names.index("x") if "x" in prop_names else 0
        iy = prop_names.index("y") if "y" in prop_names else 1
        iz = prop_names.index("z") if "z" in prop_names else 2
        verts = np.empty((n_verts, 3), dtype=np.float64)
        for i in range(n_verts):
            vals = struct.unpack_from(fmt_str, body, i * stride)
            verts[i] = (float(vals[ix]), float(vals[iy]), float(vals[iz]))
        return verts, np.zeros((0, 3), dtype=np.int64)

    raise ValueError(f"不支持的 PLY 格式：{fmt}")


def parse_mesh_bytes(raw_bytes: bytes, filename: str) -> tuple[np.ndarray, np.ndarray]:
    """解析 .obj / .stl / .ply 字节流，返回 (vertices [N,3], faces [M,3])。"""
    ext = Path(filename).suffix.lower()
    if ext == ".obj":
        return _parse_obj_vertices_faces(raw_bytes)
    if ext == ".stl":
        return _parse_stl_vertices_faces(raw_bytes)
    if ext == ".ply":
        return _parse_ply_vertices_faces(raw_bytes)
    raise ValueError(f"暂不支持的 3D Mesh 格式 {ext!r}（支持 .obj / .stl / .ply）")


def sample_mesh_surface_points(
    verts: np.ndarray,
    faces: np.ndarray,
    *,
    n_samples: int = 900,
    seed: int = 42,
) -> tuple[np.ndarray, np.ndarray]:
    """按三角面片面积均匀采样表面点与近似外法向（无面片时退化为点云下采样+径向法向）。"""
    rng = np.random.default_rng(seed)
    valid_faces = faces[(faces[:, 0] < len(verts)) & (faces[:, 1] < len(verts)) & (faces[:, 2] < len(verts))] if len(faces) else faces
    if len(valid_faces) > 0:
        v0 = verts[valid_faces[:, 0]]
        v1 = verts[valid_faces[:, 1]]
        v2 = verts[valid_faces[:, 2]]
        cross = np.cross(v1 - v0, v2 - v0)
        areas = 0.5 * np.linalg.norm(cross, axis=1)
        total_area = float(areas.sum())
        if total_area > 1e-12:
            probs = areas / total_area
            chosen = rng.choice(len(valid_faces), size=n_samples, p=probs)
            r1 = np.sqrt(rng.random(n_samples))[:, None]
            r2 = rng.random(n_samples)[:, None]
            pts = (1.0 - r1) * v0[chosen] + (r1 * (1.0 - r2)) * v1[chosen] + (r1 * r2) * v2[chosen]
            normals = cross[chosen] / np.maximum(np.linalg.norm(cross[chosen], axis=1, keepdims=True), 1e-9)
            # 统一外法向朝外（若大多数指向质心内侧则翻转）
            ctr = pts.mean(axis=0)
            if float(np.mean(np.sum((pts - ctr) * normals, axis=1))) < 0.0:
                normals = -normals
            return pts.astype(np.float64), normals.astype(np.float64)

    # 仅顶点（如 PLY 点云）
    if len(verts) > n_samples:
        idx = rng.choice(len(verts), size=n_samples, replace=False)
        pts = verts[idx].astype(np.float64)
    else:
        pts = verts.astype(np.float64)
    ctr = pts.mean(axis=0)
    diff = pts - ctr
    normals = diff / np.maximum(np.linalg.norm(diff, axis=1, keepdims=True), 1e-9)
    return pts, normals


def generate_box_obj_bytes(sx: float, sy: float, sz: float) -> bytes:
    """生成指定米制尺寸 (sx, sy, sz) 的标准长方体 OBJ（底面 z=0、XY 居中）。"""
    hx, hy = sx * 0.5, sy * 0.5
    verts = [
        (-hx, -hy, 0.0), (hx, -hy, 0.0), (hx, hy, 0.0), (-hx, hy, 0.0),
        (-hx, -hy, sz), (hx, -hy, sz), (hx, hy, sz), (-hx, hy, sz),
    ]
    faces = [
        (1, 3, 2), (1, 4, 3),  # bottom
        (5, 6, 7), (5, 7, 8),  # top
        (1, 2, 6), (1, 6, 5),
        (2, 3, 7), (2, 7, 6),
        (3, 4, 8), (3, 8, 7),
        (4, 1, 5), (4, 5, 8),
    ]
    lines = ["# Kuavo ASPIRE generated primitive box mesh (meters)"]
    lines.extend(f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in verts)
    lines.extend(f"f {a} {b} {c}" for a, b, c in faces)
    return ("\n".join(lines) + "\n").encode("utf-8")


class MeshAssetStore:
    """本机 3D Mesh 物体资产库（持久化于 `runs/aspire/meshes/`）。"""

    def __init__(self, root_dir: Path = DEFAULT_MESH_STORE_DIR) -> None:
        self.root_dir = Path(root_dir)
        self.index_path = self.root_dir / "meshes_index.json"

    def _read_index(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [x for x in data if isinstance(x, dict) and x.get("id")]
        except (OSError, ValueError):
            pass
        return []

    def _write_index(self, items: list[dict[str, Any]]) -> None:
        self.root_dir.mkdir(parents=True, exist_ok=True)
        pending = self.index_path.with_name(self.index_path.name + ".tmp")
        pending.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(self.index_path)

    def ensure_default_meshes(self) -> list[dict[str, Any]]:
        """若资产库为空，自动内置一块实机 55mm 泡棉方块 Mesh 方便即开即测。"""
        items = self._read_index()
        if items:
            return items
        self.import_mesh(
            name="foam_cube_55mm",
            display_name="泡棉方块 (55mm 标准件)",
            raw_bytes=generate_box_obj_bytes(0.055, 0.055, 0.055),
            filename="foam_cube_55mm.obj",
            unit_scale=1.0,
            grasp_z_above_bottom_m=0.022,
            description="内置 55×55×55 mm 实机泡棉方块标准刚体 Mesh",
        )
        return self._read_index()

    def list_meshes(self) -> list[dict[str, Any]]:
        return self.ensure_default_meshes()

    def get_mesh(self, mesh_id_or_name: str) -> dict[str, Any] | None:
        key = str(mesh_id_or_name or "").strip().lower()
        for item in self.list_meshes():
            if item["id"].lower() == key or str(item.get("display_name", "")).lower() == key:
                return item
        return None

    def load_surface_samples(self, mesh_id: str) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
        meta = self.get_mesh(mesh_id)
        if meta is None:
            raise FileNotFoundError(f"未找到名为 {mesh_id!r} 的 3D Mesh（请先在网页导入）")
        npz_path = self.root_dir / meta["samples_file"]
        if not npz_path.is_file():
            raise FileNotFoundError(f"Mesh 采样缓存缺失：{npz_path}")
        d = np.load(npz_path)
        return d["points"].astype(np.float64), d["normals"].astype(np.float64), meta

    def import_mesh(
        self,
        *,
        name: str,
        raw_bytes: bytes,
        filename: str,
        display_name: str = "",
        unit_scale: float | str = "auto",
        grasp_z_above_bottom_m: float | None = None,
        grasp_offset_local_m: list[float] | tuple[float, float, float] | None = None,
        description: str = "",
    ) -> dict[str, Any]:
        clean_id = re.sub(r"[^a-zA-Z0-9_.-]+", "_", str(name or Path(filename).stem).strip()).strip("_.")[:60]
        if not clean_id or not MESH_ID_RE.fullmatch(clean_id):
            clean_id = f"mesh_{int(datetime.now().timestamp())}"

        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_MESH_EXTS:
            raise ValueError(f"仅支持 {', '.join(ALLOWED_MESH_EXTS)} 格式的 3D Mesh")
        if len(raw_bytes) > 40 * 1024 * 1024:
            raise ValueError("单个 Mesh 文件不能超过 40 MB")

        verts, faces = parse_mesh_bytes(raw_bytes, filename)
        if not np.all(np.isfinite(verts)):
            verts = verts[np.all(np.isfinite(verts), axis=1)]
        if len(verts) < 4:
            raise ValueError("Mesh 有效顶点过少（< 4）")

        # 单位缩放（自动判断：若包围盒最大边 > 1.5 默认视为毫米 mm → m）
        raw_span = np.ptp(verts, axis=0)
        max_raw = float(raw_span.max())
        if unit_scale == "auto":
            scale = 0.001 if max_raw > 1.5 else 1.0
        else:
            scale = float(unit_scale)
            if not (1e-5 <= scale <= 100.0):
                raise ValueError("unit_scale 必须在 1e-5 到 100 之间")
        verts = verts * scale

        # 规范化局部坐标系：XY 居中 (0,0)，底面贴 z = 0
        vmin = verts.min(axis=0)
        vmax = verts.max(axis=0)
        center_xy = 0.5 * (vmin[:2] + vmax[:2])
        verts[:, 0] -= center_xy[0]
        verts[:, 1] -= center_xy[1]
        verts[:, 2] -= vmin[2]
        size_xyz = (vmax - vmin).astype(np.float64)
        if float(size_xyz.max()) < 0.005 or float(size_xyz.max()) > 1.2:
            raise ValueError(
                f"规范化后的物体尺寸异常：{np.round(size_xyz, 4).tolist()} m（请检查单位是否为 mm 或 m，调整 unit_scale）"
            )

        pts, normals = sample_mesh_surface_points(verts, faces, n_samples=900)
        self.root_dir.mkdir(parents=True, exist_ok=True)
        raw_file = f"{clean_id}{ext}"
        samples_file = f"{clean_id}_samples.npz"
        (self.root_dir / raw_file).write_bytes(raw_bytes)
        np.savez_compressed(self.root_dir / samples_file, points=pts.astype(np.float32), normals=normals.astype(np.float32))

        gz = float(grasp_z_above_bottom_m) if grasp_z_above_bottom_m is not None else float(min(0.045, max(0.016, size_xyz[2] * 0.45)))
        if grasp_offset_local_m is not None and len(grasp_offset_local_m) == 3:
            grasp_local = [round(float(v), 5) for v in grasp_offset_local_m]
        else:
            grasp_local = [0.0, 0.0, round(gz, 5)]

        record = {
            "id": clean_id,
            "display_name": str(display_name or clean_id).strip()[:80],
            "filename": raw_file,
            "samples_file": samples_file,
            "vertex_count": int(len(verts)),
            "face_count": int(len(faces)),
            "unit_scale": scale,
            "size_xyz_m": [round(float(v), 5) for v in size_xyz],
            "grasp_local_xyz": grasp_local,
            "graspable_width_ok": bool(min(float(size_xyz[0]), float(size_xyz[1])) <= 0.105),
            "description": str(description or "").strip()[:200],
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

        items = [x for x in self._read_index() if x.get("id") != clean_id]
        items.insert(0, record)
        self._write_index(items)
        return record

    def delete_mesh(self, mesh_id: str) -> list[dict[str, Any]]:
        items = self._read_index()
        target = next((x for x in items if x.get("id") == mesh_id), None)
        if target is None:
            return items
        for key in ("filename", "samples_file"):
            fn = target.get(key)
            if fn:
                (self.root_dir / fn).unlink(missing_ok=True)
        kept = [x for x in items if x.get("id") != mesh_id]
        self._write_index(kept)
        return kept

    def summary_for_prompt(self) -> list[dict[str, Any]]:
        return [
            {
                "id": m["id"],
                "name": m["display_name"],
                "size_xyz_m": m["size_xyz_m"],
                "grasp_local_xyz": m["grasp_local_xyz"],
                "description": m.get("description", ""),
            }
            for m in self.list_meshes()[:15]
        ]


def _extract_masked_cloud_base(
    mask_upright: np.ndarray,
    depth_m: np.ndarray,
    *,
    intr: Any,
    t_c2b: np.ndarray,
    depth_scale: float,
    table_z_m: float,
) -> np.ndarray:
    """将转正二值掩码旋回 180° 倒装深度坐标系，并反投影所有桌面上方有效点到 base_link。"""
    h, w = depth_m.shape[:2]
    if mask_upright.shape[:2] != (h, w):
        from PIL import Image

        m_img = Image.fromarray((mask_upright.astype(np.uint8) * 255), mode="L").resize((w, h), Image.NEAREST)
        mask_upright = np.asarray(m_img) > 127
    # Kuavo 头部相机倒装 180°，转正图与原始深度图互为 180° 翻转
    mask_raw = mask_upright[::-1, ::-1]
    ys, xs = np.where(mask_raw & (depth_m > 0.20) & (depth_m < 1.60))
    if len(xs) < 12:
        return np.zeros((0, 3), dtype=np.float64)

    d = depth_m[ys, xs] * float(depth_scale)
    xc = (xs.astype(np.float64) - intr.cx) * d / intr.fx
    yc = (ys.astype(np.float64) - intr.cy) * d / intr.fy
    pts_c = np.stack([xc, yc, d], axis=-1)
    pts_b = pts_c @ t_c2b[:3, :3].T + t_c2b[:3, 3]

    # 只保留桌面以上物体点（剔除掩码边缘漏进来的桌面与异常飞点）
    above = pts_b[(pts_b[:, 2] >= table_z_m + 0.008) & (pts_b[:, 2] <= table_z_m + 0.45)]
    if len(above) < 10:
        above = pts_b[(pts_b[:, 2] >= table_z_m - 0.005) & (pts_b[:, 2] <= table_z_m + 0.45)]
    if len(above) < 10:
        return np.zeros((0, 3), dtype=np.float64)

    # MAD 去离群噪点
    med = np.median(above, axis=0)
    dist_xy = np.hypot(above[:, 0] - med[0], above[:, 1] - med[1])
    mad = float(np.median(dist_xy)) + 0.015
    clean = above[dist_xy <= max(0.12, 3.5 * mad)]
    return clean if len(clean) >= 10 else above


def align_mesh_to_point_cloud(
    mesh_points: np.ndarray,
    mesh_normals: np.ndarray,
    obs_points: np.ndarray,
    *,
    table_z_m: float,
    cam_origin_base: np.ndarray,
    grasp_local_xyz: list[float] | tuple[float, float, float],
) -> dict[str, Any]:
    """自适应支撑面高度 SE(2)+z + 全向 15° 粗搜 + Top-4 多初值修剪 ICP 配准。"""
    if len(obs_points) < 10:
        raise ValueError("观测物体有效 3D 点云不足（< 10 点），无法配准 Mesh")

    # 下采样观测点至 <= 400 点保持毫秒级求解
    if len(obs_points) > 400:
        step = max(1, len(obs_points) // 400)
        obs = obs_points[::step][:400].astype(np.float64)
    else:
        obs = obs_points.astype(np.float64)

    # 自适应支撑面高度 z_bottom：桌面物体吸回 table_z_m，放在托盘/高台上的物体自动采用 top_z - mesh_h
    mesh_z_min = float(mesh_points[:, 2].min())
    mesh_z_max = float(mesh_points[:, 2].max())
    mesh_h = max(0.005, mesh_z_max - mesh_z_min)
    obs_top_z = float(np.percentile(obs[:, 2], 95))
    est_support_z = obs_top_z - mesh_h
    if est_support_z > table_z_m + 0.018:
        support_z_m = est_support_z
    else:
        support_z_m = float(table_z_m)

    obs_med_xy = np.median(obs[:, :2], axis=0)
    # 沿相机到物体的视线方向做初始粗偏移（补偿只看到前表面）
    view_dir_xy = obs_med_xy - cam_origin_base[:2]
    v_norm = float(np.linalg.norm(view_dir_xy))
    unit_v = view_dir_xy / v_norm if v_norm > 1e-6 else np.array([1.0, 0.0])
    mesh_half_r = 0.25 * float(np.max(np.ptp(mesh_points[:, :2], axis=0)))
    init_xy = obs_med_xy + unit_v * mesh_half_r

    from scipy.spatial import cKDTree

    def _visible_mesh_pts(tx: float, ty: float, yaw: float) -> np.ndarray:
        c, s = math.cos(yaw), math.sin(yaw)
        rot = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
        pts_w = mesh_points @ rot.T + np.array([tx, ty, support_z_m], dtype=np.float64)
        nrm_w = mesh_normals @ rot.T
        to_cam = cam_origin_base[None, :] - pts_w
        # 只保留朝向相机的可见半球面与顶面点，避免背面点拉偏配准中心
        vis = (np.sum(nrm_w * to_cam, axis=1) > -0.05) | (nrm_w[:, 2] > 0.35)
        return pts_w[vis] if int(vis.sum()) >= 40 else pts_w

    # 1) 全向 360° 粗搜 yaw（每 15° 共 24 档），选出 Top-4 候选初值防止局部极小（如正方体 45° 陷阱）
    coarse_scores: list[tuple[float, float]] = []
    for deg in range(0, 360, 15):
        yaw_c = math.radians(deg)
        vis_pts = _visible_mesh_pts(float(init_xy[0]), float(init_xy[1]), yaw_c)
        tree = cKDTree(vis_pts)
        dists, _ = tree.query(obs, k=1)
        trim = np.sort(dists)[: max(8, int(len(dists) * 0.8))]
        coarse_scores.append((float(np.mean(trim)), yaw_c))
    coarse_scores.sort(key=lambda pair: pair[0])

    seed_yaws: list[float] = []
    for _err, yaw_c in coarse_scores:
        if all(abs(((yaw_c - y0 + math.pi) % (2.0 * math.pi)) - math.pi) >= math.radians(25.0) for y0 in seed_yaws):
            seed_yaws.append(yaw_c)
        if len(seed_yaws) >= 4:
            break
    if not seed_yaws:
        seed_yaws = [0.0]

    def _run_icp(start_yaw: float) -> tuple[float, float, float, float, float]:
        tx_i, ty_i, yaw_i = float(init_xy[0]), float(init_xy[1]), float(start_yaw)
        rmse_i = 1e9
        inlier_i = 0.0
        for _ in range(20):
            vis_pts = _visible_mesh_pts(tx_i, ty_i, yaw_i)
            tree = cKDTree(vis_pts)
            dists, idx = tree.query(obs, k=1)
            thresh = max(0.020, float(np.percentile(dists, 80)))
            mask_in = dists <= thresh
            if int(mask_in.sum()) < 8:
                break
            src_m = vis_pts[idx[mask_in]]
            dst_o = obs[mask_in]
            c_src = src_m[:, :2].mean(axis=0)
            c_dst = dst_o[:, :2].mean(axis=0)
            p_s = src_m[:, :2] - c_src
            p_d = dst_o[:, :2] - c_dst
            cov = p_s.T @ p_d
            u_mat, _, vt_mat = np.linalg.svd(cov)
            r2 = vt_mat.T @ u_mat.T
            if np.linalg.det(r2) < 0:
                vt_mat[-1, :] *= -1
                r2 = vt_mat.T @ u_mat.T
            dyaw = math.atan2(float(r2[1, 0]), float(r2[0, 0]))
            dyaw = max(-0.25, min(0.25, dyaw))
            rel_c = np.array([tx_i, ty_i]) - c_src
            c_r, s_r = math.cos(dyaw), math.sin(dyaw)
            r_step = np.array([[c_r, -s_r], [s_r, c_r]])
            new_t = c_dst + r_step @ rel_c
            step_shift = float(np.hypot(new_t[0] - tx_i, new_t[1] - ty_i))
            tx_i, ty_i = float(new_t[0]), float(new_t[1])
            yaw_i = (yaw_i + dyaw + math.pi) % (2.0 * math.pi) - math.pi

            rmse_i = float(np.sqrt(np.mean(dists[mask_in] ** 2)))
            inlier_i = float(np.mean(dists <= 0.015))
            if step_shift < 5e-4 and abs(dyaw) < 2e-3:
                break
        return rmse_i, inlier_i, tx_i, ty_i, yaw_i

    # 2) 从 Top-4 粗搜初值分别跑 20 步修剪 ICP，取全局最低 RMSE
    best_fit = min((_run_icp(y0) for y0 in seed_yaws), key=lambda item: (item[0], -item[1]))
    final_rmse, inlier_ratio, tx, ty, yaw = best_fit

    c, s = math.cos(yaw), math.sin(yaw)
    rot3 = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    g_local = np.asarray(grasp_local_xyz, dtype=np.float64)
    grasp_xyz = rot3 @ g_local + np.array([tx, ty, support_z_m], dtype=np.float64)
    z_mid = float(0.5 * (mesh_z_min + mesh_z_max))
    center_xyz = np.array([tx, ty, support_z_m + z_mid], dtype=np.float64)

    return {
        "center_xyz": [round(float(v), 5) for v in center_xyz],
        "grasp_xyz": [round(float(v), 5) for v in grasp_xyz],
        "table_xy": [round(tx, 5), round(ty, 5)],
        "support_z_m": round(float(support_z_m), 5),
        "top_z_m": round(float(support_z_m + mesh_h), 5),
        "above_table_m": round(float(support_z_m - table_z_m), 5),
        "yaw_rad": round(float(yaw), 4),
        "yaw_deg": round(float(math.degrees(yaw)), 1),
        "fit_rmse_mm": round(final_rmse * 1000.0, 2),
        "inlier_ratio": round(inlier_ratio, 3),
        "obs_points": int(len(obs)),
    }


def _snap_prompt_to_elevated_pixel(
    u_1000: float,
    v_1000: float,
    depth_m: np.ndarray,
    *,
    intr: Any,
    t_c2b: np.ndarray,
    depth_scale: float,
    table_z_m: float,
    radius_px: int = 75,
) -> tuple[float, float, bool]:
    """若 VLM 给出的粗提示点落在平坦桌面上，自动在局部邻域吸附到最近的高出桌面物体像素，显著提升 SAM2 掩码命中率。"""
    h, w = depth_m.shape[:2]
    u_up = int(round(np.clip(u_1000 / 1000.0 * w, 0, w - 1)))
    v_up = int(round(np.clip(v_1000 / 1000.0 * h, 0, h - 1)))
    # 原始深度图与转正图互为 180° 翻转
    u_raw0 = w - 1 - u_up
    v_raw0 = h - 1 - v_up

    # 先检查当前点 ±6px 是否已落在物体上（高于桌面 > 1.2cm）
    def _px_z(ur: int, vr: int) -> float | None:
        y0, y1 = max(0, vr - 4), min(h, vr + 5)
        x0, x1 = max(0, ur - 4), min(w, ur + 5)
        patch = depth_m[y0:y1, x0:x1]
        valid = patch[(patch > 0.20) & (patch < 1.60)]
        if len(valid) < 3:
            return None
        d = float(np.median(valid)) * float(depth_scale)
        pc = np.array([(ur - intr.cx) * d / intr.fx, (vr - intr.cy) * d / intr.fy, d], dtype=np.float64)
        pb = t_c2b[:3, :3] @ pc + t_c2b[:3, 3]
        return float(pb[2])

    cur_z = _px_z(u_raw0, v_raw0)
    if cur_z is not None and cur_z >= table_z_m + 0.014:
        return u_1000, v_1000, False

    # 在 ±radius_px 内找高出桌面 > 1.6cm 且距离原提示点最近的物体连通区域质心
    y0, y1 = max(0, v_raw0 - radius_px), min(h, v_raw0 + radius_px + 1)
    x0, x1 = max(0, u_raw0 - radius_px), min(w, u_raw0 + radius_px + 1)
    sub_d = depth_m[y0:y1, x0:x1]
    yy, xx = np.mgrid[y0:y1, x0:x1]
    valid = (sub_d > 0.20) & (sub_d < 1.60)
    if int(valid.sum()) < 20:
        return u_1000, v_1000, False
    d_s = sub_d[valid] * float(depth_scale)
    xs_v = xx[valid].astype(np.float64)
    ys_v = yy[valid].astype(np.float64)
    pts_c = np.stack([(xs_v - intr.cx) * d_s / intr.fx, (ys_v - intr.cy) * d_s / intr.fy, d_s], axis=-1)
    pts_b = pts_c @ t_c2b[:3, :3].T + t_c2b[:3, 3]
    elev = (pts_b[:, 2] >= table_z_m + 0.016) & (pts_b[:, 2] <= table_z_m + 0.35)
    if int(elev.sum()) < 15:
        return u_1000, v_1000, False

    ex = xs_v[elev]
    ey = ys_v[elev]
    # 取距离原提示点最近的前 30% 高起像素的中位中心（避免跳到远处纸盒）
    dist2 = (ex - u_raw0) ** 2 + (ey - v_raw0) ** 2
    order = np.argsort(dist2)
    near = order[: max(15, min(200, len(order) // 3))]
    new_u_raw = float(np.median(ex[near]))
    new_v_raw = float(np.median(ey[near]))
    new_u_up = (w - 1.0 - new_u_raw) / float(w) * 1000.0
    new_v_up = (h - 1.0 - new_v_raw) / float(h) * 1000.0
    return new_u_up, new_v_up, True


def segment_3d_with_sam(
    raw_rgb_path: Path,
    depth_m: np.ndarray,
    *,
    u_1000: float,
    v_1000: float,
    box_1000: list[float] | None = None,
    intr: Any,
    t_c2b: np.ndarray,
    depth_scale: float,
    table_z_m: float,
    sam_base_url: str | None = None,
) -> dict[str, Any]:
    """调用 5090-2 轻量 SAM 服务分割目标，并反投影出 base_link 3D 点云与精确几何中心。"""
    u_prompt, v_prompt = float(u_1000), float(v_1000)
    snapped = False
    if box_1000 is None:
        u_prompt, v_prompt, snapped = _snap_prompt_to_elevated_pixel(
            u_prompt,
            v_prompt,
            depth_m,
            intr=intr,
            t_c2b=t_c2b,
            depth_scale=depth_scale,
            table_z_m=table_z_m,
        )
    from PIL import Image

    im_up = Image.open(raw_rgb_path).convert("RGB").rotate(180)
    buf = io.BytesIO()
    im_up.save(buf, format="JPEG", quality=92)
    sam_res = request_sam_mask(
        buf.getvalue(),
        point_1000=[u_prompt, v_prompt],
        box_1000=box_1000,
        base_url=sam_base_url,
    )
    mask_bytes = base64.b64decode(sam_res["mask_png_b64"])
    mask_up = np.asarray(Image.open(io.BytesIO(mask_bytes)).convert("L")) > 127
    obs_pts = _extract_masked_cloud_base(
        mask_up,
        depth_m,
        intr=intr,
        t_c2b=t_c2b,
        depth_scale=depth_scale,
        table_z_m=table_z_m,
    )
    if len(obs_pts) < 10:
        raise RuntimeError(f"SAM 掩码内有效桌面物体深度点过少（{len(obs_pts)} 点，面积 {sam_res.get('area_px')} px）")
    med = np.median(obs_pts, axis=0)
    top_z = float(np.percentile(obs_pts[:, 2], 95))
    return {
        "obs_points": obs_pts,
        "mask_upright": mask_up,
        "prompt_snapped": snapped,
        "prompt_1000_used": [round(u_prompt, 1), round(v_prompt, 1)],
        "sam_score": sam_res.get("score"),
        "sam_area_px": sam_res.get("area_px"),
        "sam_bbox_px": sam_res.get("bbox_px"),
        "sam_latency_ms": sam_res.get("latency_ms"),
        "sam_model": sam_res.get("model"),
        "cloud_median_xyz": [round(float(v), 5) for v in med],
        "cloud_top_z_m": round(top_z, 5),
    }


def locate_mesh_in_rgbd(
    mesh_id: str,
    raw_rgb_path: Path,
    depth_m: np.ndarray,
    *,
    u_1000: float,
    v_1000: float,
    box_1000: list[float] | None = None,
    intr: Any,
    t_c2b: np.ndarray,
    depth_scale: float,
    table_z_m: float,
    mesh_store: MeshAssetStore | None = None,
    sam_base_url: str | None = None,
) -> dict[str, Any]:
    """端到端：5090-2 轻量 SAM 分割（自动回退本地局部高度掩码）→ 3D 点云 → 导入 Mesh 精确配准与抓取点解算。"""
    store = mesh_store or MeshAssetStore()
    mesh_pts, mesh_normals, meta = store.load_surface_samples(mesh_id)

    used_sam = False
    sam_meta: dict[str, Any] = {}
    sam_error = ""
    try:
        seg = segment_3d_with_sam(
            raw_rgb_path,
            depth_m,
            u_1000=u_1000,
            v_1000=v_1000,
            box_1000=box_1000,
            intr=intr,
            t_c2b=t_c2b,
            depth_scale=depth_scale,
            table_z_m=table_z_m,
            sam_base_url=sam_base_url,
        )
        obs_pts = seg["obs_points"]
        used_sam = True
        sam_meta = {
            "score": seg["sam_score"],
            "area_px": seg["sam_area_px"],
            "bbox_px": seg["sam_bbox_px"],
            "latency_ms": seg["sam_latency_ms"],
            "model": seg["sam_model"],
        }
    except Exception as exc:
        sam_error = str(exc)
        # 回退方案：在提示像素附近 ±70px 窗内取高于桌面 1.2cm 的局部连通深度点云
        h, w = depth_m.shape[:2]
        u_up = float(np.clip(u_1000 / 1000.0 * w, 0, w - 1))
        v_up = float(np.clip(v_1000 / 1000.0 * h, 0, h - 1))
        yy, xx = np.mgrid[0:h, 0:w]
        local_mask = (np.abs(xx - u_up) <= 75) & (np.abs(yy - v_up) <= 75)
        obs_pts = _extract_masked_cloud_base(
            local_mask,
            depth_m,
            intr=intr,
            t_c2b=t_c2b,
            depth_scale=depth_scale,
            table_z_m=table_z_m,
        )
        if len(obs_pts) < 10:
            raise RuntimeError(f"SAM 分割失败（{sam_error}），且局部深度点云不足（{len(obs_pts)} 点）")

    fit = align_mesh_to_point_cloud(
        mesh_pts,
        mesh_normals,
        obs_pts,
        table_z_m=table_z_m,
        cam_origin_base=t_c2b[:3, 3],
        grasp_local_xyz=meta["grasp_local_xyz"],
    )
    return {
        "mesh_id": meta["id"],
        "mesh_name": meta["display_name"],
        "size_xyz_m": meta["size_xyz_m"],
        "used_sam": used_sam,
        "sam": sam_meta,
        "sam_fallback_reason": sam_error,
        **fit,
    }
