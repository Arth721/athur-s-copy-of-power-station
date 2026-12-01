@echo off
REM ============================================================================
REM  20_Drone_Shooting_Range\host - the host checks.  Exit code 0 = every check passed.
REM
REM    test_health.c   the template's watchdog bookkeeping (health.c)
REM    test_app.py     the board's game - app.c + arena\arena.c, the SAME C the
REM                    firmware runs, as sitl.dll - driven as the shell would
REM    test_relay.py   the two-laptop route: board, station --host, --join
REM    test_fuzz.py    R9: 30 min of random input, 0 out-of-range states
REM  The rules themselves: ..\arena\test_arena.py.  Needs gcc and Python 3.
REM ============================================================================
setlocal
cd /d "%~dp0"
gcc -std=c11 -O2 -Wall -Wextra -I.. -o test_health.exe test_health.c ..\health.c
if errorlevel 1 exit /b 1
"%~dp0test_health.exe"
if errorlevel 1 exit /b 1
python "%~dp0test_app.py"
if errorlevel 1 exit /b 1
python "%~dp0test_relay.py"
if errorlevel 1 exit /b 1
python "%~dp0test_fuzz.py"
exit /b %errorlevel%
