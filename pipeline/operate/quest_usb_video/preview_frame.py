"""Optional latest-frame handoff in tmpfs; the USB track never waits for JPEG encoding."""

import concurrent.futures
import os
from pathlib import Path
import time

import cv2

from composite import compose

CACHE = Path("/dev/shm") / ("kuavo-h12-" + str(os.getuid()))


class PreviewFrame:
    def __init__(self):
        self.worker = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self.job = None
        self.last = 0

    def offer(self, source, fresh_or_text):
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
        if isinstance(source, dict):
            self.job = self.worker.submit(self.save_latest, source, fresh_or_text, now)
        else:
            self.job = self.worker.submit(self.save, source, fresh_or_text, now)

    @staticmethod
    def save_latest(snapshot, text, stamp):
        canvas, fresh = compose(snapshot, 0.5, rotate_head=True)
        if not fresh:
            return
        if text:
            cv2.putText(
                canvas, text, (18, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (255, 255, 255), 1
            )
        ok, jpg = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 60])
        if ok:
            CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
            temp = CACHE / ("quest-%d.tmp" % os.getpid())
            temp.write_bytes(
                ("%f %s\n" % (stamp, ",".join(fresh))).encode() + jpg.tobytes()
            )
            os.replace(temp, CACHE / "quest.jpg")

    @staticmethod
    def save(canvas, fresh, stamp):
        ok, jpg = cv2.imencode(
            ".jpg", cv2.resize(canvas, (480, 360)), [cv2.IMWRITE_JPEG_QUALITY, 60]
        )
        if ok:
            CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
            temp = CACHE / ("quest-%d.tmp" % os.getpid())
            temp.write_bytes(
                ("%f %s\n" % (stamp, ",".join(fresh))).encode() + jpg.tobytes()
            )
            os.replace(temp, CACHE / "quest.jpg")
