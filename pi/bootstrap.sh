#!/usr/bin/env bash
# One-command DMS setup on a fresh Raspberry Pi 5 (Raspberry Pi OS 64-bit):
#   curl -fsSL https://raw.githubusercontent.com/chetantiw/AI-Fleet-Management-DMS/main/pi/bootstrap.sh | bash
# Downloads (or updates) the code into ~/AI-Fleet-Management-DMS and runs pi/install.sh.
# Everything is also written to ~/dms-install.log. Safe to run again to update.
set -euo pipefail
main() {
  local DIR="$HOME/AI-Fleet-Management-DMS" LOG="$HOME/dms-install.log"
  {
    echo "=== DMS bootstrap $(date) on $(hostname)"
    sudo apt-get update -qq
    sudo apt-get install -y git < /dev/null
    if [ -d "$DIR/.git" ]; then git -C "$DIR" pull --ff-only
    else git clone https://github.com/chetantiw/AI-Fleet-Management-DMS.git "$DIR"; fi
    git -C "$DIR" log --oneline -1
    bash "$DIR/pi/install.sh" < /dev/null
  } 2>&1 | tee "$LOG"
  echo "Log saved to $LOG"
}
main "$@"
