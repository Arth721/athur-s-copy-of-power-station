#!/usr/bin/env sh
# 20_Drone_Shooting_Range/host - the host checks.  Exit status 0 = every check
# passed.  See run.bat.
set -e
cd "$(dirname "$0")"
gcc -std=c11 -O2 -Wall -Wextra -I.. -o test_health test_health.c ../health.c
./test_health
python3 test_app.py
python3 test_relay.py
python3 test_fuzz.py
