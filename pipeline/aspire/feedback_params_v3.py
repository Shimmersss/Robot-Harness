"""ASPIRE 方块入盒闭环的参数约定，供离线策略、记忆和搜索复用。"""

# 各项单位均为米，dy 和 side 的正方向为所选手臂外侧。
DEFAULT_PARAMS = {
    "grasp_dx": 0.0, "grasp_dy": 0.0, "grasp_dz": 0.0,
    "approach_back": 0.06, "approach_side": 0.05, "approach_up": 0.04,
    "lift_clearance": 0.11, "release_clearance": 0.055,
    "release_dx": 0.0, "release_dy": 0.0,
}
PARAM_BOUNDS = {
    "grasp_dx": (-0.02, 0.02), "grasp_dy": (-0.02, 0.02), "grasp_dz": (-0.015, 0.02),
    "approach_back": (0.035, 0.095), "approach_side": (0.025, 0.085), "approach_up": (0.02, 0.085),
    "lift_clearance": (0.065, 0.155), "release_clearance": (0.035, 0.09),
    "release_dx": (-0.03, 0.03), "release_dy": (-0.03, 0.03),
}
DISTURBANCES = ("none", "offset", "empty_grasp", "drop")


def validate_params(params) -> dict:
    """返回合并默认值的独立参数集，原输入保持不变。"""
    if params is not None and not isinstance(params, dict):
        raise ValueError("闭环参数须为字典")
    result = DEFAULT_PARAMS.copy()
    for key, value in (params if params is not None else {}).items():
        if key not in PARAM_BOUNDS:
            raise ValueError(f"未知的闭环参数 {key}")
        low, high = PARAM_BOUNDS[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise ValueError(f"{key} 须在 [{low}, {high}] 米之间")
        result[key] = float(value)
    return result
