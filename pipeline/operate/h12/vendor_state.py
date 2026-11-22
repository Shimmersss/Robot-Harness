#!/usr/bin/python3
"""Read-only state query in the factory node's own process, via a private mount."""

import hashlib
from pathlib import Path

source = Path(
    "/home/lab/kuavo-ros-opensource/src/humanoid-control/h12pro_controller_node/src/h12pro_node/ocs2_h12pro_node.py"
)
raw = source.read_bytes()
code = raw.decode()
anchor = '        rospy.loginfo("H12PRO Controller Node started successfully")'
if (
    hashlib.sha256(raw).hexdigest()
    == "8944107fc59794bf4ed356f3f8fe25b788a5e8c407daf99f6e469f081611b266"
    and code.count(anchor) == 1
):
    code = code.replace(
        anchor,
        """        from std_srvs.srv import Trigger, TriggerResponse
        def capture_state(_request):
            return TriggerResponse(not node._state_transition_executing, str(node.robot_state_machine.state))
        try:
            capture_state_service = rospy.Service('~capture_state', Trigger, capture_state)
        except Exception as error:
            rospy.logwarn("H12 capture state query unavailable: %s", error)
"""
        + anchor,
    )
# If the vendor upgrades, keep its controller running without the optional query.
exec(
    compile(code, str(source), "exec"),
    {"__file__": str(source), "__name__": "__main__"},
)
