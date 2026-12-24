r"""Offline smoke test. Use runtime\tmhost.exe -B check_win.py [--cpu | --device 0]."""
import local_only  # activate the in-process network guard
import argparse
import os
from pathlib import Path
import sys

# Tiny ONNX Add(A, B) -> C on two 2x2 float inputs, IR 8 / opset 13.
# Both inputs are dynamic at run time, so the graph cannot fold to a constant.
def _test_graph():
    # Construct the small ONNX graph with one-byte protobuf keys and sizes.
    def field(number, value):
        assert 0 < number < 16 and len(value) < 128
        return bytes([number * 8 + 2, len(value)]) + value

    def integer(number, value):
        return bytes([number * 8, value])

    def tensor(name):
        dim = field(1, integer(1, 2))  # one dimension of length 2
        matrix = integer(1, 1) + field(2, dim + dim)  # FLOAT, shape (2, 2)
        return field(1, name) + field(2, field(1, matrix))

    add = field(1, b'A') + field(1, b'B') + field(2, b'C') + field(4, b'Add')
    graph = field(1, add) + field(2, b'DML')
    graph += field(11, tensor(b'A')) + field(11, tensor(b'B')) + field(12, tensor(b'C'))
    opset = field(1, b'') + integer(2, 13)
    return integer(1, 8) + field(7, graph) + field(8, opset)


ADD_MODEL = _test_graph()

def main():
    parser = argparse.ArgumentParser(description="Run an offline NumPy, OpenCV and ONNX runtime check.")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--device", type=int, default=0, help="DirectML adapter index")
    target.add_argument("--cpu", action="store_true", help="Only check CPU execution")
    args = parser.parse_args()
    print("Python", sys.version.split()[0], sys.executable)
    if os.name == 'nt':
        import ctypes
        for dll in ("msvcp140.dll", "msvcp140_1.dll"):
            try:
                ctypes.WinDLL(dll)
            except OSError as err:
                raise RuntimeError(
                    f"Missing {dll}. Install Microsoft Visual C++ x64 Redistributable "
                    "from https://aka.ms/vc14/vc_redist.x64.exe and retry."
                ) from err
        try:
            ctypes.WinDLL("MFPlat.dll")
        except OSError as err:
            raise RuntimeError(
                "Missing Media Foundation. On Windows N install Media Feature Pack under Optional features."
            ) from err
        if Path(__file__).resolve().parent not in [Path(d).resolve() for d in sys.path]:
            raise RuntimeError("Backend module directory is missing from python312._pth.")
    import numpy as np
    import cv2
    import onnxruntime as ort
    ort.disable_telemetry_events()
    print("NumPy", np.__version__, "| OpenCV", cv2.__version__, "| ONNX Runtime", ort.__version__)
    a = np.arange(4, dtype=np.float32).reshape(2,2)
    b = np.array([[1,2],[4,8]], dtype=np.float32)
    image = np.array([[0,257],[32767,65535]], dtype=np.uint16)
    ok, buf = cv2.imencode('.png', image)
    if not ok or not np.array_equal(cv2.imdecode(buf, cv2.IMREAD_UNCHANGED), image):
        raise RuntimeError("OpenCV 16-bit PNG check failed")
    available = ort.get_available_providers()
    print("Available providers", ", ".join(available))
    opts = ort.SessionOptions()
    opts.enable_mem_pattern = False
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    if args.cpu:
        provider = "CPUExecutionProvider"
        providers = [provider]
    else:
        provider = "DmlExecutionProvider"
        providers = [(provider, {"device_id": str(args.device)})]
        if provider not in available:
            raise RuntimeError("DirectML unavailable. Try --cpu or check your graphics driver.")
        opts.add_session_config_entry("session.disable_cpu_ep_fallback", "1")
    session = ort.InferenceSession(ADD_MODEL, sess_options=opts, providers=providers)
    if session.get_providers()[0] != provider:
        raise RuntimeError("Requested provider unavailable, received " + repr(session.get_providers()))
    session.disable_fallback()
    result = session.run(None, {"A": a, "B": b})[0]
    if not np.array_equal(result,a+b):
        raise RuntimeError("ONNX numerical test failed")
    print("PASS", provider, "and 16-bit PNG round trip")
    return 0

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("FAIL", type(exc).__name__, str(exc), file=sys.stderr)
        sys.exit(1)
