@echo off
REM ============================================================================
REM  20_Drone_Shooting_Range - PLAYER 2 or 3, on another PC on the network
REM
REM      join_game.bat Bob            find the host's station on the network
REM      join_game.bat Bob 192.168.1.20  ... or name its address (some school and
REM                                   guest Wi-Fi block finding it)
REM
REM  The host runs host_game.bat: the board plays in Wokwi on that PC, and its
REM  station (--host) passes your keys to the board as player 2 or 3 (the
REM  first two PCs to connect play; later ones watch).  This PC
REM  needs Python 3 with pyserial (or uv) and the tools\station folder only.
REM ============================================================================
setlocal
set "NAME=%~1"
if "%NAME%"=="" set "NAME=Player2"
set "WHERE=--join"
if not "%~2"=="" set "WHERE=--join %~2"
pushd "%~dp0..\.."
where uv >nul 2>nul
if errorlevel 1 (
    python tools\station\station.py %WHERE% --name %NAME%
) else (
    uv run tools\station\station.py %WHERE% --name %NAME%
)
popd
