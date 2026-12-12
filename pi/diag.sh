#!/usr/bin/env bash
# Finds which part crashes: camera alone, camera + AI HAT, camera + CPU models, everything.
# Each test runs 20 s under gdb, which prints the native stack if it crashes.
# Usage (sit in front of the camera for best results):  bash ~/AI-Fleet-Management-DMS/pi/diag.sh
APP="$(cd "$(dirname "$0")/.." && pwd)"
VPY="$HOME/dms-venv/bin/python"
OUT="$HOME/dms-diag.txt"
export LIBCAMERA_LOG_LEVELS="*:ERROR" GLOG_minloglevel=2 TF_CPP_MIN_LOG_LEVEL=2
sudo systemctl stop dms 2>/dev/null
command -v gdb >/dev/null || sudo apt-get install -y gdb < /dev/null > /dev/null
t() {   # name, python, mode
  echo "=== $1"
  timeout 150 gdb -q -batch -nx -ex "set pagination off" -ex "set print thread-events off" \
      -ex "handle SIGPIPE nostop noprint" -ex run -ex "bt 25" -ex "info threads" \
      --args "$2" "$APP/dms/diag_camera.py" "$3" 20 2>&1 \
    | grep -vE "^\[Thread debugging|^Using host libthread_db|^No stack\.|^No threads\.|Download failed|debuginfod|^warning: " \
    | tail -60
  echo
}
{
  echo "DMS diag $(date) on $(hostname), code $(git -C "$APP" log --oneline -1)"
  echo "venv numpy: $("$VPY" -c 'import numpy; print(numpy.__version__, numpy.__file__)' 2>&1)"
  echo "system numpy: $(python3 -c 'import numpy; print(numpy.__version__, numpy.__file__)' 2>&1)"
  "$VPY" -c 'import cv2; print("venv cv2:", cv2.__version__, cv2.__file__)' 2>&1
  t "1 camera only (system python)" python3 camera
  t "2 camera only (venv python)" "$VPY" camera
  t "3 camera + AI HAT (system python)" python3 hailo
  t "4 camera + AI HAT (venv python)" "$VPY" hailo
  t "5 camera + CPU models (venv)" "$VPY" models
  t "6 camera + everything (venv)" "$VPY" all
} 2>&1 | tee "$OUT"
echo "Saved to $OUT"
