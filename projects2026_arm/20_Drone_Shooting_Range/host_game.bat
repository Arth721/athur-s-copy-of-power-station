@echo off
REM ============================================================================
REM  20_Drone_Shooting_Range - HOST A GAME: POWER STATION WARS
REM  (simulate.bat until 2026-12-02 - renamed: it does more than simulate.
REM  It builds, starts the board in Wokwi and this PC's station as the host.)
REM
REM      host_game.bat             build; open this folder in VS Code (Wokwi
REM                                extension); start the station, --host
REM      host_game.bat Aziz        the same, and your player name is Aziz
REM      host_game.bat browser     build; the browser route (OLED only)
REM
REM  ALWAYS rebuilds first.  The AVR edition shipped a simulate.bat that only
REM  built when Main.hex was missing, so every fix after the first build was
REM  invisible and people debugged firmware they had already replaced.
REM  See CLAUDE.md section 9e.  Do not "optimise" this back.
REM ============================================================================
setlocal
call "%~dp0build.bat"
if errorlevel 1 exit /b 1
if /i "%~1"=="browser" goto browser

set "ROOT=%~dp0..\.."
set "NAME="
if not "%~1"=="" set "NAME=--name %~1"

echo.
echo ============================================================
echo  Power Station Wars - the board runs it in Wokwi, the
echo  station draws it.  Two steps:
echo ============================================================
echo.
echo   1. In VS Code:  F1 - "Wokwi: Select Config File" - pick
echo        projects2026_arm/20_Drone_Shooting_Range/wokwi.toml
echo      then  F1 - "Wokwi: Start Simulator".  Keep the Wokwi tab
echo      visible - Wokwi pauses a hidden one.
echo.
echo   2. The station is starting (its Python console starts
echo      minimised - leave it open).  The station says
echo        waiting for socket://localhost:4000
echo      until step 1 is done, then connects by itself and shows the
echo      city.  Click the picture; in the console box at the right:
echo          start         3, 2, 1, GO     (test = a match on your own)
echo      No bots on the board: up to three players, one a laptop.
echo.
echo   PLAYERS 2 AND 3, each on another PC on the same network, run there,
echo   from the repository root (it needs only tools\station):
echo          projects2026_arm\20_Drone_Shooting_Range\join_game.bat Bob
echo   (Bob: their name).  This station is the host (--host).
echo.

pushd "%ROOT%"
where uv >nul 2>nul
if errorlevel 1 (
    start "Power Station Wars - station (host)" /min python tools\station\station.py --host %NAME%
) else (
    start "Power Station Wars - station (host)" /min uv run tools\station\station.py --host %NAME%
)
popd
exit /b 0

:browser
echo.
echo ============================================================
echo  Simulate in the browser - free, no account, no licence
echo ============================================================
echo.
echo   1. A Wokwi tab is opening on the Nucleo-C031C6 board, and
echo      Notepad is opening this folder's diagram.json.
echo   2. In the Wokwi tab open its "diagram.json" tab, select all,
echo      and paste in the Notepad text: the app board - OLED (I2C,
echo      PB8/PB9), joystick (PA0/PA1, SEL PB3), buttons A (PB4) and
echo      B (PB5), knob (PA4), buzzer (PA6).
echo   3. Click into the code editor and press F1.
echo   4. Choose "Upload Firmware and Start Simulation..."
echo   5. Pick  Main.elf  from this folder:
echo.
echo        %CD%\Main.elf
echo.
echo   6. In the serial monitor:  bots 2  then  start .  The joystick
echo      flies your drone, A fires, the knob sets the altitude; the
echo      OLED shows the stations' HP.
echo.
echo   NOTE: the browser cannot reach the station, so this route has
echo   no 3D city and no 2nd player.  Run  host_game.bat  without
echo   "browser" for those (VS Code + the Wokwi extension).
echo.
start "" notepad "%~dp0diagram.json"
start "" "https://wokwi.com/projects/new/st-nucleo-c031c6"
exit /b 0
