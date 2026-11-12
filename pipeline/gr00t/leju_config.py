"""Kuavo 4 Pro 的 Isaac GR00T N1.7 本体配置。"""

from gr00t.configs.data.embodiment_configs import register_modality_config
from gr00t.data.embodiment_tags import EmbodimentTag
from gr00t.data.types import (
    ActionConfig,
    ActionFormat,
    ActionRepresentation,
    ActionType,
    ModalityConfig,
)


JOINT_GROUPS = ["left_arm", "left_hand", "right_arm", "right_hand"]

leju_config = {
    "video": ModalityConfig(
        delta_indices=[0],
        modality_keys=["head_cam_h", "wrist_cam_l", "wrist_cam_r"],
    ),
    "state": ModalityConfig(delta_indices=[0], modality_keys=JOINT_GROUPS),
    "action": ModalityConfig(
        delta_indices=list(range(16)),
        modality_keys=JOINT_GROUPS,
        action_configs=[
            ActionConfig(
                rep=ActionRepresentation.RELATIVE if key.endswith("_arm") else ActionRepresentation.ABSOLUTE,
                type=ActionType.NON_EEF,
                format=ActionFormat.DEFAULT,
                state_key=key,
            )
            for key in JOINT_GROUPS
        ],
    ),
    "language": ModalityConfig(
        delta_indices=[0],
        modality_keys=["annotation.human.action.task_description"],
    ),
}

register_modality_config(leju_config, embodiment_tag=EmbodimentTag.NEW_EMBODIMENT)
