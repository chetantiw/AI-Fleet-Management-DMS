#!/usr/bin/env python3
"""
Crash diagnosis for camera + AI HAT + models, one combination per run (see pi/diag.sh).

  python3 diag_camera.py camera [seconds]   camera only
  python3 diag_camera.py hailo  [seconds]   camera + AI HAT detector (no OpenCV / MediaPipe)
  python3 diag_camera.py models [seconds]   camera + CPU models (face, mesh, hands, CPU detector)
  python3 diag_camera.py all    [seconds]   camera + full live pipeline (AI HAT + CPU models)
"""
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
HEF = "/usr/share/hailo-models/yolov8s_h8l.hef"


def main():
    mode = sys.argv[1]
    secs = float(sys.argv[2]) if len(sys.argv) > 2 else 20
    perc = None
    if mode in ("models", "all"):
        sys.path.insert(0, HERE)
        import perception
        perc = perception.Perception(os.path.join(HERE, "models"), 320, HEF, mode == "all", log=print)
    from picamera2 import Picamera2
    cam = Picamera2()
    cam.configure(cam.create_video_configuration(main={"size": (1280, 960), "format": "RGB888"},
                                                 controls={"FrameRate": 15.0}, buffer_count=4))
    cam.start()
    h = None
    if mode == "hailo":
        from picamera2.devices import Hailo
        h = Hailo(HEF)
        mh, mw, _ = h.get_input_shape()
    n, faces, t0 = 0, 0, time.time()
    while time.time() - t0 < secs:
        f = cam.capture_array("main")
        n += 1
        if h is not None:                     # nearest-neighbour resize, RGB, no OpenCV needed
            ys = np.arange(mh) * f.shape[0] // mh
            xs = np.arange(mw) * f.shape[1] // mw
            h.run(np.ascontiguousarray(f[ys][:, xs][:, :, ::-1]))
        if perc is not None:
            feat, _ = perc(f[:, :, :3], time.time() - t0)
            faces += feat["face"]
    print(f"RESULT {mode}: {n} frames in {time.time() - t0:.1f} s, face in {faces}", flush=True)
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
