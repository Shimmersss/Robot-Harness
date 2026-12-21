#!/usr/bin/python3
"""Read-only state query & automatic live-state sync in the factory node's own process, via a private mount."""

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
        """        import subprocess as _h12_subproc
        import time as _h12_time
        from std_srvs.srv import Trigger, TriggerResponse
        from rospy.msg import AnyMsg as _H12AnyMsg
        _h12_last_mpc_ts = [0.0]
        def _h12_mpc_obs_cb(_msg):
            _h12_last_mpc_ts[0] = _h12_time.time()
        try:
            _h12_mpc_obs_sub = rospy.Subscriber("/humanoid_mpc_observation", _H12AnyMsg, _h12_mpc_obs_cb, queue_size=1)
        except Exception as _mpc_err:
            rospy.logwarn("H12 state sync mpc subscriber unavailable: %s", _mpc_err)
        def _detect_live_robot_state():
            if _h12_subproc.run(["pgrep", "-f", "nodelet_man[a]ger"], stdout=_h12_subproc.DEVNULL, stderr=_h12_subproc.DEVNULL).returncode != 0:
                return "initial"
            ps_out = _h12_subproc.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
            if "cali:=true" in ps_out or "cali_arm:=true" in ps_out:
                return "calibrate"
            if (_h12_time.time() - _h12_last_mpc_ts[0]) > 2.0:
                return "ready_stance"
            try:
                from kuavo_msgs.srv import getCurrentGaitName
                gait_res = rospy.ServiceProxy("/humanoid_get_current_gait_name", getCurrentGaitName)()
                gait = str(getattr(gait_res, "gait_name", "") or "").strip()
                if gait in ("stance", "walk", "trot"):
                    return gait
            except Exception:
                pass
            return "stance"
        def _sync_fsm_state(reason="timer"):
            if node._state_transition_executing:
                return False, str(node.robot_state_machine.state)
            live = _detect_live_robot_state()
            if not node._state_transition_lock.acquire(blocking=False):
                return False, str(node.robot_state_machine.state)
            try:
                cur = str(node.robot_state_machine.state)
                valid = getattr(node.robot_state_machine.machine, "states", {})
                if live not in valid:
                    return True, cur
                syncable = {"initial", "calibrate", "ready_stance", "stance", "walk", "trot"}
                if live == "initial" and cur != "initial":
                    node.robot_state_machine.machine.set_state("initial")
                    rospy.loginfo("[H12StateSync] %s -> initial (%s)", cur, reason)
                elif live in syncable and cur in syncable and cur != live:
                    node.robot_state_machine.machine.set_state(live)
                    rospy.loginfo("[H12StateSync] %s -> %s (%s)", cur, live, reason)
                return True, str(node.robot_state_machine.state)
            finally:
                node._state_transition_lock.release()
        def capture_state(_request):
            return TriggerResponse(not node._state_transition_executing, str(node.robot_state_machine.state))
        def sync_state_srv(_request):
            ok, st = _sync_fsm_state("service")
            return TriggerResponse(ok, st)
        try:
            capture_state_service = rospy.Service('~capture_state', Trigger, capture_state)
            sync_state_service = rospy.Service('~sync_state', Trigger, sync_state_srv)
            _h12_sync_timer = rospy.Timer(rospy.Duration(2.0), lambda _ev: _sync_fsm_state("auto_timer"))
        except Exception as error:
            rospy.logwarn("H12 capture/sync state service unavailable: %s", error)
"""
        + anchor,
    )
# If the vendor upgrades, keep its controller running without the optional query.
exec(
    compile(code, str(source), "exec"),
    {"__file__": str(source), "__name__": "__main__"},
)
