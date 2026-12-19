"""同步发步时序回归测试，不加载 ROS。"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .upper_node import PolicyError, UpperNode


class SyncTimingTest(unittest.TestCase):
    def setUp(self):
        self.clock = 0.0
        self.sent = []
        self.stop = False
        self.node = UpperNode.__new__(UpperNode)
        self.node.args = SimpleNamespace(action_hz=5.0, healthy_s=2.0)
        self.node.rospy = Mock()
        self.node.rospy.is_shutdown.side_effect = lambda: self.stop
        self.node._snapshot = lambda: ({}, (0, None), (0, None), {})
        self.node._record = Mock()
        self.node._publish = lambda step: self.sent.append((self.clock, step))
        self.node.core = Mock()
        self.node.core.check_fresh.return_value = []
        self.timer = patch("pipeline.deploy.groot.upper_node.time")
        t = self.timer.start()
        self.addCleanup(self.timer.stop)
        t.time.side_effect = lambda: self.clock
        t.sleep.side_effect = self.advance

    def advance(self, seconds):
        self.clock += seconds

    def replay(self, *replies):
        pending = iter(replies)

        def request(*args):
            result = next(pending, None)
            if result is None:
                self.stop = True
                return {"steps": ["停止后禁止发出"]}
            duration, steps = result
            self.advance(duration)
            if isinstance(steps, Exception):
                raise steps
            return {"steps": steps}

        self.node.core.request.side_effect = request
        self.node._run_sync()

    def test_slow_request_no_catchup(self):
        self.replay((0.41, [1, 2, 3, 4]), (0.45, [5, 6]))
        self.assertEqual([step for _, step in self.sent], [1, 2, 3, 4, 5, 6])
        self.assertEqual(
            [round(t, 3) for t, _ in self.sent], [0.41, 0.61, 0.81, 1.01, 1.66, 1.86]
        )

    def test_stale_observation_and_timeout(self):
        self.node.core.check_fresh.side_effect = [["stale"], [], [], []]
        self.replay((3, PolicyError("timeout")), (0.1, [1]))
        self.assertEqual(len(self.sent), 1)
        self.assertAlmostEqual(self.sent[0][0], 3.5)

    def test_expired_remainder_dropped(self):
        def publish(step):
            self.sent.append(step)
            self.advance(2.1)

        self.node._publish = publish
        self.replay((0.4, [1, 2, 3]), (0.4, [4, 5]))
        self.assertEqual(self.sent, [1, 4])

    def test_shutdown_during_request(self):
        self.replay()
        self.assertEqual(self.sent, [])
