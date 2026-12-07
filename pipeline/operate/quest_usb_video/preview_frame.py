"""Optional latest-frame handoff in tmpfs; the USB track never waits for JPEG encoding."""

import concurrent.futures
import os
from pathlib import Path
import time

import cv2

CACHE = Path("/dev/shm") / ("kuavo-h12-" + str(os.getuid()))


class PreviewFrame:
    def __init__(self):
        self.worker = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self.job = None
        self.last = 0

    def offer(self, canvas, fresh):
        now = time.monotonic()
        if now - self.last < 0.33 or self.job and not self.job.done():
            return
        self.last = now
        try:
            if time.time() - (CACHE / "requested").stat().st_mtime > 2:
                return
        except OSError:
            return
        # Frame bytes and the observation timestamp travel in the same atomic file.
        self.job = self.worker.submit(self.save, canvas, fresh, now)

    @staticmethod
    def save(canvas, fresh, stamp):
        height, width = canvas.shape[:2]
        out_w = 480
        out_h = max(1, int(round(height * out_w / width)))
        ok, jpg = cv2.imencode(
            ".jpg",
            cv2.resize(canvas, (out_w, out_h), interpolation=cv2.INTER_AREA),
            [cv2.IMWRITE_JPEG_QUALITY, 60],
        )
        if ok:
            CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
            temp = CACHE / ("quest-%d.tmp" % os.getpid())
            temp.write_bytes(
                ("%f %s\n" % (stamp, ",".join(fresh))).encode() + jpg.tobytes()
            )
            os.replace(temp, CACHE / "quest.jpg")
