"""Serve the vendor UDP handshake on loopback, preserving Quest datagram boundaries."""
import asyncio
import os
import struct


class PoseBridge(asyncio.DatagramProtocol):
    def connection_made(self, transport):
        self.transport = transport
        self.task = None
        self.peer = None
        self.ack = None

    def datagram_received(self, data, peer):
        if data != b"hi":
            return
        self.peer = peer
        if self.task is None or self.task.done():
            self.ack = None
            self.task = asyncio.create_task(self.stream())
        elif self.ack is not None:
            # The receiver retries hi after a timeout. Keep the Quest UDP port stable.
            self.transport.sendto(self.ack, peer)

    async def stream(self):
        proc = await asyncio.create_subprocess_exec(
            os.environ["ADB"], "-d", "exec-out", "/data/local/tmp/kuavo_pose_stream",
            stdout=asyncio.subprocess.PIPE)
        try:
            while True:
                size, = struct.unpack("!H", await proc.stdout.readexactly(2))
                packet = await proc.stdout.readexactly(size)
                if packet == b"Message received":
                    self.ack = packet
                self.transport.sendto(packet, self.peer)
        except asyncio.IncompleteReadError:
            pass
        finally:
            if proc.returncode is None:
                try:
                    proc.terminate()
                except ProcessLookupError:
                    pass
            await proc.wait()


async def main():
    await asyncio.get_running_loop().create_datagram_endpoint(
        PoseBridge, local_addr=("127.0.0.1", 10019))
    await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
