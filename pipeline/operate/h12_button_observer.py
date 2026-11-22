"""Read H12 rostopic CSV from stdin. Only print observations, never send commands."""
import argparse
import csv
import sys


class ButtonObserver:
    def __init__(self, edge_log=False):
        self.edge_log = edge_log
        self.last_time = None
        self.ready = False
        self.pending = None

    def feed(self, stamp, switches, levels, sbus):
        # Edge-only logs omit steady frames and cannot prove link continuity.
        gap = self.last_time is not None and (
            stamp <= self.last_time or
            (not self.edge_log and stamp - self.last_time > 250_000_000)
        )
        self.last_time = stamp
        if gap or sbus != 1:
            self.ready = False
            self.pending = None
        if sbus != 1:
            return None
        if levels == (282,) * 4:
            event = None
            if self.pending:
                start, original, key = self.pending
                duration = stamp - start
                if switches == original and 0 < duration < 1_000_000_000:
                    event = (original, key, duration)
            self.pending = None
            self.ready = True
            return event
        if not self.ready:
            return None
        valid = switches in ((1002, 282), (282, 1002))
        keys = {(282, 1722, 282, 282): 'B', (282, 282, 282, 1722): 'D'}
        key = keys.get(levels)
        if valid and key and self.pending is None:
            self.pending = stamp, switches, key
        elif not valid or not key or self.pending[1:] != (switches, key):
            self.pending = None
            self.ready = False
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--edge-log', action='store_true')
    observer = ButtonObserver(parser.parse_args().edge_log)
    previous = None
    for row in csv.DictReader(sys.stdin):
        stamp = int(row['%time'])
        switches = tuple(int(row[f'field.channels{i}']) for i in (4, 5))
        levels = tuple(int(row[f'field.channels{i}']) for i in range(6, 10))
        sbus = int(row['field.sbus_state'])
        frame = switches, levels, sbus
        if not observer.edge_log and observer.last_time is not None:
            if stamp - observer.last_time > 250_000_000:
                print(stamp, 'gap_ns', stamp - observer.last_time, flush=True)
        event = observer.feed(stamp, switches, levels, sbus)
        if previous != frame:
            print(stamp, 'frame', *switches, *levels, sbus, flush=True)
            previous = frame
        if event:
            print(stamp, 'short_release', *event[0], *event[1:], flush=True)


if __name__ == '__main__':
    main()
