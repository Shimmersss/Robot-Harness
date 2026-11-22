"""Read the factory FSM and compare the live ROS routes to the site configuration."""

import sys
import rospy
from std_srvs.srv import Trigger


def factory_route(config, pubs, subs, services):
    joy = set(subs.get("/joy", []))
    raw = set(subs.get("/h12pro_channel", []))
    factory = "unknown"
    if services.get("/joy_node/capture_state") == ["/joy_node"]:
        try:
            answer = rospy.ServiceProxy("/joy_node/capture_state", Trigger)()
            if answer.success:
                factory = answer.message
        except rospy.ServiceException:
            pass
    approved = (
        joy <= set(config.get("approved_joy_subscribers", []))
        and raw
        <= set(config.get("approved_channel_subscribers", []))
        | {"/kuavo_h12_capture", "/joy_node"}
        and "/joy_node" in raw
        and pubs.get("/joy") == ["/joy_node"]
        and pubs.get("/h12pro_channel") == ["/h12pro_channel_publisher"]
    )
    return factory, approved


if __name__ == "__main__":
    import rosgraph
    from common import CONFIG, read_json

    graph = rosgraph.Master("/kuavo_h12_gate").getSystemState()
    state, approved = factory_route(
        read_json(CONFIG), *(dict(items) for items in graph)
    )
    if state != "stance" or not approved:
        sys.exit("原厂状态或订阅路由已变化：" + state)
