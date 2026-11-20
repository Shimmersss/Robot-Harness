"""生成本次会话的 launch，接入手柄路由和项目 IK 适配器。"""
from pathlib import Path
import sys
import xml.etree.ElementTree as ET


def render(source, destination):
    tree = ET.parse(source)
    nodes = tree.findall("./node[@type='monitor_quest3.py']")
    if len(nodes) != 1 or "launch-prefix" in nodes[0].attrib or nodes[0].find("remap") is not None or "$(dirname)" in Path(source).read_text():
        raise ValueError("下位机 launch 结构变化，需要重新核对手柄路由")
    nodes[0].set("respawn", "true")
    nodes[0].set("respawn_delay", "3")
    nodes[0].set("name", "quest_filtered_monitor")
    nodes[0].set("launch-prefix", str(Path(__file__).resolve().with_name("head_gesture.py")))
    ET.SubElement(nodes[0], "param", {"name": "limits", "value": "$(find noitom_hi5_hand_udp_python)/scripts/config.json"})
    ik = tree.findall("./node[@type='ik_ros_uni.py']")
    if len(ik) != 1 or "launch-prefix" in ik[0].attrib:
        raise ValueError("无法定位现场 Python IK 入口")
    ik[0].set("launch-prefix", str(Path(__file__).resolve().with_name("capture_ik.py")))
    tree.write(destination, encoding="utf-8", xml_declaration=True)


if __name__ == "__main__":
    render(*sys.argv[1:])
