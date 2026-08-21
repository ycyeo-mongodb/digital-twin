"""CLI wrapper around the in-process Simulator in sim.py.

For interactive demos start/stop the simulator from the UI via
    POST /api/sim/start
    POST /api/sim/stop

This script is for headless runs (CI, perf benchmarks, dataset generation).

Usage:
    python simulator.py                 # default 1 ms interval
    python simulator.py --interval-ms 5
    python simulator.py --duration 60   # run for 60 s and stop
"""

from __future__ import annotations

import argparse
import signal
import sys
import time

from dotenv import load_dotenv

load_dotenv()

from db import get_client
from sim import SIM


def main() -> int:
    p = argparse.ArgumentParser(description="Leafy Digital Twin telemetry simulator")
    p.add_argument("--interval-ms", type=float, default=1.0, help="Tick interval in ms (default 1)")
    p.add_argument("--duration", type=float, default=0.0, help="Run for N seconds then stop (0 = forever)")
    args = p.parse_args()

    try:
        get_client().admin.command("ping")
    except Exception as e:
        print(f"MongoDB connection failed: {e}")
        return 1

    def _shutdown(*_):
        print("\n[sim] stopping...")
        st = SIM.stop()
        print(f"[sim] stopped. total writes={st['writesTotal']} writes/sec={st['writesPerSec']}")
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    print(f"[sim] starting at {args.interval_ms} ms interval...")
    st = SIM.start(interval_ms=args.interval_ms)
    print(f"[sim] running with {st['assetCount']} assets")

    started = time.time()
    try:
        while True:
            time.sleep(1)
            st = SIM.status()
            print(
                f"[sim] t={st['elapsedSec']}s  writes={st['writesTotal']:>9}  "
                f"rate={st['writesPerSec']:>7.0f}/s"
            )
            if args.duration and (time.time() - started) >= args.duration:
                _shutdown()
    except KeyboardInterrupt:
        _shutdown()


if __name__ == "__main__":
    sys.exit(main())
