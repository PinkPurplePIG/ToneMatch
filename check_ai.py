"""Offline numeric smoke test. No input files, reference photos or preview output."""
import local_only  # activate the in-process network guard
import sys
from pathlib import Path
from device import pick_device
import check_win


def main():
    index, adapter = pick_device()
    print("Adapter:", adapter, flush=True)
    sys.argv = [sys.argv[0]] + (["--cpu"] if index is None else ["--device", str(index)])
    check_win.main()
    import numpy as np
    from parts import Parts
    from normals import Normals
    from materials42 import refine
    root = Path(__file__).resolve().parent
    directory = root / "models"
    # Neutral input for numerics only. No assumption that it depicts a car.
    tensor = np.full((192, 352, 3), 127, dtype=np.uint8)
    engine = Parts(directory / "parts.onnx")
    print("Testing the segmentation graph...", flush=True)
    boxes, scores, masks = engine.predict(tensor)
    if not (boxes.ndim == 2 and boxes.shape[1] == 4 and len(boxes) > 0 and
            len(boxes) == len(scores) == len(masks) and masks.ndim == 3 and
            all(np.isfinite(v).all() for v in (boxes, scores, masks))):
        raise RuntimeError("Unexpected segmentation graph outputs.")
    print("Segmentation:", boxes.shape, scores.shape, masks.shape, flush=True)
    _, meta = refine(tensor, np.zeros((5, *tensor.shape[:2]), dtype='<u2'), engine.info(), manual=True)
    print("Material routing:", meta['plan42']['kind'], flush=True)
    normal = Normals(directory)
    backend = 'optional / not installed'
    if normal.path.is_file():
        print("Testing the surface normal graph...", flush=True)
        vectors, _ = normal.estimate(tensor, [0, 0, 1, 1], 'fast')
        lengths = np.linalg.norm(vectors, axis=2)
        if vectors.shape[2] != 3 or not np.isfinite(vectors).all() or np.max(np.abs(lengths - 1)) > .0002:
            raise RuntimeError("Unexpected normal graph outputs.")
        backend = normal.mode
    print("PASS - ToneMatch 4.2.2 | masks", engine.mode, "| normals", backend)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print("FAIL:", type(exc).__name__, str(exc), file=sys.stderr)
        raise SystemExit(1)
