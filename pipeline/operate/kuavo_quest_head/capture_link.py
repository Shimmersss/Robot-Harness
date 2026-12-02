"""Read local capture-session interlocks. No ROS commands from this module."""

import json
from pathlib import Path
import time

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / ".h12-capture"


class CaptureLink:
    def __init__(self):
        self.enabled = (ROOT / "operate/h12_capture.json").is_file()
        self.next_check = 0
        self.epoch = None
        self.blocked = False

    def unavailable(self):
        now = time.monotonic()
        if not self.enabled or now < self.next_check:
            return self.blocked
        self.next_check = now + 0.05
        try:
            self.blocked = (RUN / "inhibit").exists() or (RUN / "estop").exists()
            if not self.blocked and (RUN / "session-request").read_text() == "h12":
                status = json.loads((RUN / "state.json").read_text())
                epoch = status.get("h12_epoch")
                reconnected = self.epoch is not None and epoch != self.epoch
                self.epoch = epoch
                self.blocked = reconnected or not (
                    status.get("h12") and 0 <= time.time() - status["time"] < 1.5
                )
        except FileNotFoundError:
            self.blocked = (RUN / "session-request").exists()
        except (ValueError, KeyError, OSError):
            self.blocked = True
        return self.blocked
