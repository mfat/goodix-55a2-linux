#!/usr/bin/python3
"""Record labelled touches for tuning the matcher offline (see tools/evaluate.py).

Stop the bridge first, it holds the sensor:

  sudo systemctl stop goodix55a2-bridge
  sudo python3 tools/collect.py captures right-index 30
  sudo python3 tools/collect.py captures right-index 30 10   # + 10 frames after each capture
  sudo python3 tools/collect.py captures left-index 30
  sudo systemctl start goodix55a2-bridge

Each touch is saved as captures/<label>/<n>.npy, the same 8-bit image the
bridge matches. Lift the finger between touches and vary the placement a bit,
as you would when unlocking. With a burst count, the frames that follow each
capture (finger still down) go to captures/<label>/<n>.burst.npz, to check
whether a later frame would match better than the one the bridge takes.
"""
import os
import pathlib
import socket
import sys
import tempfile
import time

out, label, count = sys.argv[1], sys.argv[2], int(sys.argv[3])
burst = int(sys.argv[4]) if len(sys.argv) > 4 else 0
# Keep the baseline and templates away from the live state in /var/lib/goodix55a2.
os.environ["GOODIX_STATE"] = tempfile.mkdtemp(prefix="goodix55a2-collect-")
os.environ.pop("GOODIX_DEBUG_DIR", None)

import importlib.util  # noqa: E402
import logging  # noqa: E402

import numpy as np  # noqa: E402

_path = pathlib.Path(__file__).resolve().parent.parent / "bridge" / "goodix55a2-bridge.py"
_spec = importlib.util.spec_from_loader("bridge", loader=None)
bridge = importlib.util.module_from_spec(_spec)
exec(compile(_path.read_text(), str(_path), "exec"), bridge.__dict__)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
dest = pathlib.Path(out) / label
dest.mkdir(parents=True, exist_ok=True)
start = len(list(dest.glob("*.npy")))

b = bridge.Bridge()
b.ensure_sensor()

# Show what wait_touch sees, so a touch that never registers can be diagnosed.
_frame, _last = b.frame, [0.0, None]


def frame():
    img, e = _frame()
    prev, _last[1] = _last[1], img
    if time.monotonic() - _last[0] > 0.25:
        _last[0] = time.monotonic()
        moving = bridge.ridge_energy(img - prev) if prev is not None else 0.0
        print(f"\r  energy {e:6.1f}  change {moving:5.1f}  "
              f"(lift <{bridge.FINGER_OFF:.0f}, touch >{bridge.FINGER_ON:.0f}, "
              f"static <{bridge.STILL_MAX:.0f})   ", end="", flush=True)
    return img, e


b.frame = frame
conn, peer = socket.socketpair()   # wait_touch wants a client connection to report to
peer.setblocking(False)
try:
    for i in range(start, start + count):
        print(f"[{label}] touch {i - start + 1}/{count}: lift, then place the finger", flush=True)
        u8 = b.wait_touch(conn)
        try:
            peer.recv(4096)            # discard FINGER 0/1 lines
        except BlockingIOError:
            pass
        np.save(dest / f"{i:03d}.npy", u8)
        if burst:
            t0, frames, energy, times = time.monotonic(), [], [], []
            for _ in range(burst):
                img, e = _frame()
                frames.append(bridge.to_u8(img - b.calib))
                energy.append(e)
                times.append(time.monotonic() - t0)
            np.savez(dest / f"{i:03d}.burst.npz", frames=np.array(frames),
                     energy=np.array(energy), times=np.array(times))
        n = len(b.matcher.features(u8)[0])
        print(f"\n  saved {dest / f'{i:03d}.npy'} ({n} keypoints)", flush=True)
finally:
    b.release()
