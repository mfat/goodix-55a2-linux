#!/usr/bin/python3
"""Measure matcher accuracy on touches recorded with tools/collect.py.

  python3 tools/evaluate.py captures [--enroll 10]

For every label the first --enroll touches become the template (as a 10-stage
fprintd enroll would) and the rest are probes. Each probe is scored against
its own template (genuine) and every other label's template (impostor). Each
matcher variant is reported with its false-reject rate at the bridge's
threshold and at the lowest threshold that no impostor reaches.
"""
import argparse
import importlib.util
import pathlib

import cv2
import numpy as np

_path = pathlib.Path(__file__).resolve().parent.parent / "bridge" / "goodix55a2-bridge.py"
_spec = importlib.util.spec_from_loader("bridge", loader=None)
bridge = importlib.util.module_from_spec(_spec)
exec(compile(_path.read_text(), str(_path), "exec"), bridge.__dict__)


class Variant(bridge.Matcher):
    """bridge.Matcher with the knobs worth tuning exposed."""

    def __init__(self, ratio=bridge.RATIO, fuse=1):
        self.sift = cv2.SIFT_create()
        self.clahe = cv2.createCLAHE(2.0, (8, 8))
        self.bf = cv2.BFMatcher()
        self.ratio, self.fuse = ratio, fuse

    def inliers(self, a, b):
        (pa, da), (pb, db) = a, b
        if len(da) < 3 or len(db) < 3:
            return 0
        good = [m for m, n in self.bf.knnMatch(da, db, k=2) if m.distance < self.ratio * n.distance]
        if len(good) < 4:
            return 0
        src = pa[[m.queryIdx for m in good]]
        dst = pb[[m.trainIdx for m in good]]
        M, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=6.0)
        if M is None:
            return 0
        scale = float(np.hypot(M[0, 0], M[1, 0]))
        rot = float(np.degrees(np.arctan2(M[1, 0], M[0, 0])))
        return int(inl.sum()) if 0.85 < scale < 1.18 and abs(rot) < 35 else 0

    def score_feats(self, feat, template):
        per = sorted((self.inliers(feat, t) for t in template), reverse=True)
        return sum(per[:self.fuse])


VARIANTS = {
    f"bridge (max, ratio {bridge.RATIO})": dict(),
    "max, ratio .75": dict(ratio=0.75),
    "max, ratio .85": dict(ratio=0.85),
    "top-2 sum": dict(fuse=2),
    "top-3 sum": dict(fuse=3),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("captures")
    ap.add_argument("--enroll", type=int, default=10)
    args = ap.parse_args()

    labels = {}
    for d in sorted(p for p in pathlib.Path(args.captures).iterdir() if p.is_dir()):
        imgs = [np.load(f) for f in sorted(d.glob("*.npy"))]
        labels[d.name] = imgs
    # A label with too few touches for a template still serves as impostor probes.
    enrolled = [k for k, v in labels.items() if len(v) > args.enroll]
    if not enrolled:
        raise SystemExit(f"need a label with more than {args.enroll} touches")
    if len(labels) < 2:
        print("note: only one label, impostor scores need a second finger")

    base = Variant()
    feats = {k: [base.features(u8) for u8 in v] for k, v in labels.items()}
    usable = {k: [f for f in (v[args.enroll:] if k in enrolled else v) if len(f[0]) >= bridge.MIN_KEYPOINTS]
              for k, v in feats.items()}
    for k in labels:
        print(f"{k}: {args.enroll if k in enrolled else 0} enroll, {len(usable[k])} probes")
    print()

    print(f"{'variant':28} {'genuine median':>14} {'impostor max':>12} "
          f"{'FRR @' + str(bridge.MATCH_INLIERS):>8} {'safe thr':>8} {'FRR @safe':>9}")
    for name, kw in VARIANTS.items():
        m = Variant(**kw)
        templates = {k: feats[k][:args.enroll] for k in enrolled}
        gen, imp = [], []
        for k, probes in usable.items():
            for p in probes:
                for tk, t in templates.items():
                    (gen if tk == k else imp).append(m.score_feats(p, t))
        gen = np.array(gen)
        imp_max = max(imp, default=0)
        safe = imp_max + 1
        frr = lambda thr: 100 * float((gen < thr).mean())  # noqa: E731
        print(f"{name:28} {np.median(gen):14.0f} {imp_max:12d} "
              f"{frr(bridge.MATCH_INLIERS):7.0f}% {safe:8d} {frr(safe):8.0f}%")


if __name__ == "__main__":
    main()
