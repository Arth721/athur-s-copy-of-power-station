@echo off
REM ============================================================================
REM  20_Drone_Shooting_Range - build: POWER STATION WARS, on the board
REM
REM  The board runs the whole match: app.c is the lobby and #includes
REM  arena\arena.c, the rules (the city, the drones, the bots).  Then
REM  host_game.bat starts it in the Wokwi VS Code extension, and from the
REM  repository root:   uv run tools/station/station.py --host   (README.md)
REM
REM  Every *.c in this folder is compiled: Main.c and shell.c (the template),
REM  app.c (the game), health.c, wdog.c, prof.c.  From _lib\:
REM    retarget  the C library stubs (its weak polled _write is replaced by uart's)
REM    os        the kernel          uart + proto   interrupt UART, $frames
REM    i2c oled  the display         adc pad        the controls
REM    beep      the buzzer, TIM3
REM  No kbd/keys/mirror: arena.c reads the station's $KEY frames itself.
REM ============================================================================
set TARGET=c031c6
REM  oled, uart: this folder's own copies - oled.c (oled_flush_some, unchanged pages
REM  not resent) and uart.c (a compiler barrier in tx_put; see there)
set LIBS=retarget os proto i2c adc pad beep
call "%~dp0..\_build\build-lesson.bat"
