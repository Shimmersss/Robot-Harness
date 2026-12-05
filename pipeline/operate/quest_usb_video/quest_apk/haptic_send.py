#!/usr/bin/env python3
"""Send haptic frames to the patched Quest app over `adb forward tcp:18000`."""
import argparse
import socket
import struct
import time

MAGIC = b"KHPT"

def frame(controller: int, mode: int, frequency: float, amplitude: float,
          duration_ms: int, sequence: int) -> bytes:
    # <4sBBBBffHH = 20 bytes, exactly HapticPacket in haptic_bridge.c
    return struct.pack("<4sBBBBffHH", MAGIC, 1, controller, mode, 0,
                       frequency, amplitude, duration_ms, sequence & 0xFFFF)

def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=18000)
    p.add_argument("--controller", type=int, default=3, choices=(1, 2, 3),
                   help="1=left, 2=right, 3=both")
    p.add_argument("--mode", type=int, default=2, choices=(0, 1, 2),
                   help="0=stop, 1=continuous, 2=pulse")
    p.add_argument("--frequency", type=float, default=0.5)
    p.add_argument("--amplitude", type=float, default=0.6)
    p.add_argument("--duration-ms", type=int, default=120)
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--interval", type=float, default=0.15)
    args = p.parse_args()

    s = socket.create_connection((args.host, args.port), timeout=2.0)
    for seq in range(args.count):
        s.sendall(frame(args.controller, args.mode, args.frequency,
                        args.amplitude, args.duration_ms, seq))
        if args.count > 1:
            time.sleep(args.interval)
    s.close()

if __name__ == "__main__":
    main()
