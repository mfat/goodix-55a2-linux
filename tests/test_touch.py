"""Checks touch detection, baseline handling and sensor reopening with a fake sensor.

Run: python3 -m unittest discover -s tests
"""
import importlib.util
import os
import pathlib
import socket
import tempfile
import unittest

try:
    import cv2  # noqa: F401
    import numpy as np
    import usb.core
except ImportError:
    raise unittest.SkipTest("needs cv2, numpy and pyusb")
if not hasattr(np, "ndarray"):    # test_config.py stubbed it out because it is missing
    raise unittest.SkipTest("needs cv2, numpy and pyusb")

_path = pathlib.Path(__file__).resolve().parent.parent / "bridge" / "goodix55a2-bridge.py"
_spec = importlib.util.spec_from_loader("bridge_touch", loader=None)
bridge = importlib.util.module_from_spec(_spec)
exec(compile(_path.read_text(), str(_path), "exec"), bridge.__dict__)

H, W = 56, 176
EMPTY = np.full((H, W), 2000.0, np.float32)


def finger(period=6.0, shift=0.0):
    x = np.arange(W, dtype=np.float32)
    return EMPTY + 300 * np.sin(2 * np.pi * (x + shift) / period)[None, :]


class FakeSensor:
    """Replays frames; the last one repeats. An exception in the list is raised once."""

    config = b"cfg"

    def __init__(self, frames):
        self.frames = list(frames)

    def open(self):
        pass

    def close(self):
        pass

    def image(self):
        f = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        if isinstance(f, Exception):
            raise f
        return f.copy()


class TouchTest(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.TemporaryDirectory()
        os.makedirs(os.path.join(self.state.name, "templates"))
        self.saved = {k: getattr(bridge, k) for k in
                      ("STATE", "POLL", "RECALIBRATE_AFTER", "RESTING_MAX", "Sensor")}
        bridge.STATE = self.state.name
        bridge.POLL = 0.0
        bridge.time.sleep = lambda s: None
        self.conn, self.peer = socket.socketpair()
        self.peer.setblocking(False)

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(bridge, k, v)
        bridge.time.sleep = __import__("time").sleep
        self.conn.close()
        self.peer.close()
        self.state.cleanup()

    def make(self, *sessions):
        """A Bridge whose successive sensor opens replay the given frame lists."""
        sessions = list(sessions)
        bridge.Sensor = lambda: FakeSensor(sessions.pop(0))
        b = bridge.Bridge()
        b.matcher.prune = lambda *a, **k: None
        return b

    def test_settled_frame_skips_unsettled_frames(self):
        b = self.make([EMPTY + 500, EMPTY + 250 * np.random.rand(H, W).astype(np.float32),
                       EMPTY, EMPTY])
        b.ensure_sensor()
        np.testing.assert_array_equal(b.calib, EMPTY)

    def test_fresh_baseline_saved_only_once_confirmed(self):
        b = self.make([EMPTY])
        b.ensure_sensor()
        b.save_calib()
        self.assertFalse(os.path.exists(b.calib_path))
        b.calib_confirmed = True
        b.save_calib()
        self.assertTrue(os.path.exists(b.calib_path))

    def test_needs_lift_before_capture(self):
        b = self.make([EMPTY, EMPTY] + [finger()] * 3 + [EMPTY, finger(shift=2)])
        b.ensure_sensor()
        b.wait_touch(self.conn)
        lines = self.peer.recv(4096).decode().split()
        self.assertEqual(lines, ["FINGER", "0", "FINGER", "1"])

    def test_capture_waits_for_press_to_settle(self):
        rising = [EMPTY + k * (finger() - EMPTY) for k in (0.3, 0.6, 0.9, 1.0, 1.0)]
        b = self.make([EMPTY, EMPTY, EMPTY] + rising + [finger()])
        b.ensure_sensor()
        b.wait_touch(self.conn)
        np.testing.assert_allclose(b.last_capture, finger(), atol=1.0)

    def test_resting_finger_is_not_taken_as_baseline(self):
        bridge.RECALIBRATE_AFTER = 0.0
        bridge.RESTING_MAX = 3600.0
        b = self.make([EMPTY, EMPTY, EMPTY, finger(), finger(), finger()])
        b.ensure_sensor()
        b.wait_touch(self.conn)           # captures the finger
        calib = b.calib.copy()
        frames = b.sensor.frames
        frames[:] = [finger()] * 20 + [EMPTY, EMPTY, finger(shift=2)]
        b.wait_touch(self.conn)           # finger rests, then a real lift and press
        np.testing.assert_allclose(b.calib, calib, atol=1.0)

    def test_stale_baseline_recovers_without_a_lift(self):
        bridge.RECALIBRATE_AFTER = 0.0
        stale = finger(period=9.0)        # baseline that no longer matches the sensor
        b = self.make([EMPTY, EMPTY])
        b.ensure_sensor()
        b.calib, b.calib_confirmed = stale, True
        b.sensor.frames[:] = [EMPTY] * 5 + [finger(), finger()]
        b.wait_touch(self.conn)
        np.testing.assert_allclose(b.calib, EMPTY, atol=1.0)
        self.assertFalse(b.calib_confirmed)

    def test_reopens_sensor_lost_mid_request(self):
        lost = usb.core.USBError("No such device")
        b = self.make([EMPTY, EMPTY, lost], [EMPTY, EMPTY, EMPTY])
        b.ensure_sensor()
        b.sensor.frames[:] = [lost, EMPTY]
        img, e = b.frame()
        self.assertTrue(b.reopened)
        self.assertLess(e, bridge.FINGER_OFF)

    def test_second_loss_in_same_request_fails(self):
        lost = usb.core.USBError("No such device")
        b = self.make([EMPTY, EMPTY], [EMPTY, EMPTY])
        b.ensure_sensor()
        b.sensor.frames[:] = [lost, EMPTY]
        b.frame()
        b.sensor.frames[:] = [lost, EMPTY]
        with self.assertRaises(usb.core.USBError):
            b.frame()


if __name__ == "__main__":
    unittest.main()
