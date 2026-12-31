"""手臂外壳贴合与桌面取样范围的离线检查。用合成曲面，不连接设备。"""

import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from pipeline.aspire.arm_surface import SurfacePose, arm_depth_points, refine_xy_yaw, surface_residuals
from pipeline.aspire.worktable import WORKTABLE_SOURCE, table_fit_region


def cylinder(center, direction, rng, n=40000, radius=0.045, length=0.24):
    """带锥度的圆柱，近似前臂。"""
    axis = np.asarray(direction, float) / np.linalg.norm(direction)
    e1 = np.cross(axis, [0, 0, 1.0])
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(axis, e1)
    a, s = rng.uniform(0, 2 * np.pi, n), rng.uniform(-0.5, 0.5, n)
    ring = np.cos(a)[:, None] * e1 + np.sin(a)[:, None] * e2
    slope = 0.02
    pts = np.asarray(center) + s[:, None] * length * axis + (radius - slope * s)[:, None] * ring
    nrm = ring + slope / length * axis
    return pts, nrm / np.linalg.norm(nrm, axis=1)[:, None]


def camera():
    t = np.eye(4)
    forward = np.array([0.7, 0.0, -0.714])
    forward /= np.linalg.norm(forward)
    right = np.array([0.0, 1.0, 0.0])
    t[:3, :3] = np.column_stack([right, np.cross(forward, right), forward])
    t[:3, 3] = [0.127, -0.022, 0.680]
    return t


def make_poses(true, rng, noise=0.001):
    out = []
    for tag, arm, c, d in [
        ("cal_l1", "left", [0.40, 0.20, 0.30], [1.0, -0.4, 0.1]),
        ("cal_l2", "left", [0.36, 0.14, 0.26], [0.7, -0.7, -0.1]),
        ("cal_r1", "right", [0.40, -0.20, 0.30], [1.0, 0.4, 0.1]),
        ("cal_r2", "right", [0.36, -0.14, 0.26], [0.7, 0.7, -0.1]),
    ]:
        surf, nrm = cylinder(c, d, rng)
        seen, sn = cylinder(c, d, rng, n=12000)
        seen = seen[np.einsum("ij,ij->i", sn, true[:3, 3] - seen) > 0]
        seen = seen + rng.normal(0, noise, seen.shape)
        out.append(SurfacePose(tag, arm, np.einsum("ji,nj->ni", true[:3, :3], seen - true[:3, 3]), surf, nrm))
    return out


class ArmSurfaceTest(unittest.TestCase):
    def test_recovers_xy_and_yaw_but_keeps_board_height_and_pitch(self):
        rng = np.random.default_rng(3)
        board = camera()
        true = board.copy()
        true[:3, :3] = Rotation.from_euler("z", 1.5, degrees=True).as_matrix() @ board[:3, :3]
        true[:2, 3] += [0.010, -0.008]
        poses = make_poses(true, rng)
        got = refine_xy_yaw(poses, board)
        self.assertLess(np.linalg.norm(got[:3, 3] - true[:3, 3]), 0.0025)
        turn = Rotation.from_matrix(got[:3, :3] @ true[:3, :3].T).magnitude()
        self.assertLess(np.degrees(turn), 0.3)
        self.assertEqual(got[2, 3], board[2, 3])
        np.testing.assert_allclose(got[2, :3], board[2, :3], atol=1e-9)
        res = surface_residuals(poses, got)
        self.assertTrue(all(abs(v["median_mm"]) < 1 and v["coverage"] > 0.9 for v in res.values()))

    def test_initial_pose_is_not_modified_and_too_few_matches_fail(self):
        rng = np.random.default_rng(4)
        board = camera()
        poses = make_poses(board, rng)
        before = board.copy()
        refine_xy_yaw(poses, board)
        np.testing.assert_array_equal(board, before)
        poses[0].points = poses[0].points + [0, 0, 1.0]
        with self.assertRaisesRegex(RuntimeError, "cal_l1"):
            refine_xy_yaw(poses, board)

    def test_depth_points_keep_arm_side_and_drop_background(self):
        k = np.array([[367.0, 0, 316], [0, 367.0, 239], [0, 0, 1]])
        bg = np.full((480, 640), 0.95)
        z = bg.copy()
        z[200:260, 300:400] = 0.5
        z[200:260, 40:120] = 0.5  # 左臂不应出现在这一侧
        pts = arm_depth_points(z, bg, k, "left")
        self.assertTrue(np.allclose(pts[:, 2], 0.5))
        self.assertGreater(pts[:, 0].min(), (290 - 316) * 0.5 / 367)
        with self.assertRaisesRegex(RuntimeError, "有效深度点不足"):
            arm_depth_points(bg, bg, k, "left")

    def test_table_region_is_shared_with_the_robot_side_source(self):
        pts = np.array([[0.36, 0, 0], [0.34, 0, 0], [0.71, 0.43, 0], [0.73, 0, 0], [0.5, -0.45, 0]])
        self.assertEqual(table_fit_region(pts).tolist(), [True, False, True, False, False])
        scope = {}
        exec(compile(WORKTABLE_SOURCE, "worktable", "exec"), scope)
        self.assertEqual(scope["table_fit_region"](pts).tolist(), [True, False, True, False, False])


if __name__ == "__main__":
    unittest.main()
