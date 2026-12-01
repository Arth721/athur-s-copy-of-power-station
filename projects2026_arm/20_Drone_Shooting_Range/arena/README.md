# 20 - Power Station Wars (multiplayer)

> **The board runs this now (2026-11-29).** `../app.c` `#include`s `arena.c`,
> so the STM32C031 in Wokwi plays the match, with `build.bat`, `simulate.bat`
> and `station.py --host` (a second laptop joins with `--join`). See
> [../README.md](../README.md). `arena.c` was resized for the board: 24
> bullets, 12 events a cycle, the city as 49 five-byte blocks, packed drones,
> no 64-bit maths. `server.py` below still builds the same `arena.c` into a DLL.
> It is kept for `test_arena.py` (129/129 with the resized rules) and for trying
> rules quickly on a PC. It is no longer the course's route, because the board
> must compute the game.

Project 20's drone, for up to three players on separate PCs. Three power
stations, **YANDEX**, **BEELINE** and **UCELL**, stand on 40 m towers above a
modern city. Each player flies for one station, defends it and attacks the
other two. Every station can also have **0 to 2 bots**, set by the
administrator, so one player can face 6 bots, and a station nobody joined is
flown by its bots alone. With no players at all, the bots play each other
while everyone watches. **The bots hunt drones first, players before bots**:
an attacking bot lands 3 hits on enemy drones, then 1 on a station, and so
on.

The rules are in `arena.c`, integer C in the same style as the firmware's
`app.c`. A Python server compiles it with the PC's gcc and runs it. Every
player connects to it over a TCP socket from the ordinary station
(`tools/station/station.py`), and `views/l20_arena.py` draws the match. So
the course rule still holds: **the server computes, the PCs draw.** None of
this goes into the firmware: `build.bat` compiles only the project folder's
own `*.c`, and this folder sits one level below it.

## Play

**On the server PC** (it can also be one of the players):

```
python projects2026_arm/20_Drone_Shooting_Range/arena/server.py
```

Windows may ask whether to let Python through the firewall. Allow it on
private networks: the server uses TCP port 4100 for the game and UDP port 4100
to be found. Only one server can use port 4100; a second one says so and
stops.

**On every player's PC**, from the repository root:

```
python tools/station/station.py --join --name Aziz
```

`--join` asks the local network for the server and connects to whatever
answers. If the network blocks that (some school and guest Wi-Fi do), name
the server's address, which the server prints when it starts:

```
python tools/station/station.py --join 192.168.1.20 --name Aziz
```

A player's PC needs Python 3 and `pip install pyserial`, and only the
`tools/station` folder; gcc is needed only on the server PC. (Use `uv run` in
place of `python` if you set up uv.) Names may use Latin letters, digits, `_`
and `-`, up to 12 characters. All PCs must be on the same network.

Players join in order: the first takes Yandex, the second Beeline, the third
Ucell. In the lobby, type `team <station>` in the station's console box to
move to a station no player has. A fourth player watches the match.

## The administrator

The **first player to connect** is the administrator, and so is the server's
own terminal. The admin types these into the console box (or the terminal):

| Command | Does |
|---|---|
| `bots ucell 2` | Ucell gets 2 bots. **0 to 2 for each station** |
| `bots 2` | every station gets 2 bots |
| `bot ucell` / `unbot ucell` | one more / one fewer bot for Ucell |
| `start` | start the match: 3, 2, 1, GO. At least two stations need a defender, a player or a bot |
| `test` | a **test match**, for trying things out: one player is enough and no bots are needed. Every station's tower is in play; one nobody defends is just a target (it still mends itself). Shoot the others down and you win. The picture says TEST MATCH |
| `reset` | back to the lobby |
| `kick <name>`, `admin <name>` | remove a player; hand the admin role over |

Anyone can type `who`, `help`, `name <you>`, `team <station>`. Bots are set
only in the lobby. `server.py --bots 2` (every station) or `--bots 1,0,2`
(Yandex, Beeline, Ucell) starts the first lobby with bots placed.

**On your own, no bots (testing):** join, type `test`. **One player, 6
bots:** join, type `bots 2`, then `start`. **Nobody
connected:** type `bots 2` and `start` in the server's terminal, and anyone
who joins can watch.

A station's 1st bot attacks, its 2nd guards home. An attacker **hunts
drones** anywhere in the city, **players first**: it turns on an enemy bot
only when one is very close, or when no player is up. After **3 hits on
drones** it has earned a turn at a station: it flies to the weakest one and
fires single shots at the core until **1 hit** lands, then hunts again (its
count carries over when it is shot down). A bot's shot that strays into a
station's core before then does no harm. A guard fights whatever comes near
home and never leaves. Bots also go for a heal when hurt and for the gun
upgrade when no player is up to hunt, and sometimes dance after a kill.

## Keys

Click the picture first, so the keys go to your drone. They work on any
keyboard layout (on a Russian layout the W key is still W).

| Key | Does |
|---|---|
| W A S D | fly: forward, left, back, right (the drone tilts to travel) |
| ← → | turn |
| ↑ ↓ | tilt the gun up (to 35°) / down (to 22°) |
| Enter | fire; hold to keep firing |
| 1-5 | altitude: 6, 12, 18, 24, 30 m |
| Q / E | one altitude down / up |
| T | **dance**: the drone stands up and dances the lezginka for 2.6 s (no flying or shooting meanwhile) |
| `?` | the help, in the console |

Bands 1-3 fly in the streets between the buildings; 4 and 5 fly above the
roofs. Buildings stop drones and bullets alike. Green brackets mark an enemy
drone in your line of fire, and the crosshair turns red with **LOCK** when a
shot would hit a drone or a station's core.

## The rules

| | |
|---|---|
| a station | **100 HP**, and it **mends itself: +5 HP every 1.5 s**. Its core is 26-34 m up: fly at 30 m, or tilt the gun up from lower |
| hitting a station | **10 HP** with the basic gun, **15** at gun level 2, **20** at level 3 |
| a drone | **100 HP**. A hit costs **15**, at every gun level |
| the gun | a shot every **0.45 s** (a ring round the crosshair fills back up), 8 rounds a magazine, 2 s to reload. Bullets fly 44 m |
| gun upgrades | every **5 s** an upgrade appears over the centre of the city, 18 m up (one at a time). Fly into it: level 2; another: level 3. Upgraded drones carry gun barrels, side pods and, at level 3, a gold frame and an energy core |
| heals | every **3 s** a heal appears, **2 at most**, at the two heal points over the centre (12 m and 24 m up: the only points equally far from all three stations). A hurt drone that flies in gets **+40 HP** |
| shot down | your drone comes back at your station **2 s** later, **as long as your station stands**, with its gun back at **level 1**. It is shielded for 1.5 s |
| your station falls | you **lose**: your drones fall with it and do not come back |
| winning | the **last station standing** wins. After 10 minutes, the stations still standing are ranked by HP |
| friendly fire | none |

The city is 256 m across, twice the first version's: a 7 × 7 grid of blocks
with 10 m streets, an open square in the middle under the pickups, and the
towers 92 m from the centre. Drones fly at up to 15 m/s.

When the match ends, every station shows the **results table**: place,
station, its defender's name, its number of bots, the HP it has left, its
kills, and the damage it did to other stations. The admin
types `start` for a rematch.

A player who drops out mid-match keeps their place: their drone hovers where
it was. Reconnect with the **same `--name`** to take it back.

## The picture: graphics and frame rate

The top bar of the picture has three sets of buttons: GRAPHICS, FPS and
MUSIC. Click to change; the choice is remembered on that PC (in
`~/.power_station_wars.json`).

| GRAPHICS | What it draws |
|---|---|
| **AUTO** (the first time on a PC) | picks the level itself: it starts at LOW, drops (as far as a plainer level than LOW) when the frame rate stays under 80 % of the FPS cap for 2 s, and climbs when it holds the cap with time to spare. The button shows the level it chose. Best for a PC you do not know, weak or strong |
| **LOW** | the city as the first version drew it: lit floors, a skyline, cars, trees, neon, the stations' emblems |
| **MEDIUM** | glass towers, rooftop helipads, air conditioners and big screens showing the stations' logos; the towers' LED strips, decks and spinning holo-logos; stars and the moon; lamp light on the streets; upgraded drones' detail and navigation lights; smoke from damaged drones; music notes for the dance |
| **HIGH** | all that, and searchlights from every station, electric arcs at the cores, clouds, a second skyline, wet-street reflections and headlight beams, light halos, more cars, longer tracers, bigger explosions |

**FPS**: 15, 30 (the default) or 45 frames a second at most; AUTO aims at it.
On the command line: `--quality auto|low|medium|high|lowest`,
`--fps 15|30|45` and `--music off|low|high`.

**MUSIC**: OFF, LOW (the default) or HIGH. Each station plays its own:

| When | The tune |
|---|---|
| lobby | a calm night-city tune: pads, an arpeggio, a quiet beat, a melody in the second half (92 bpm, loops every 42 s) |
| countdown and match | a driving one: four-on-the-floor drums, an octave bass, a fast arpeggio, a lead (132 bpm, loops every 29 s) |
| game over, your station won (or you were watching) | a brass fanfare with timpani and a last chord (12 s), then the lobby tune |
| game over, your station lost | a short falling line (6 s), then the lobby tune |

There are no sound files: `tools/station/views/arena_music.py` writes the
tunes as notes and synthesises them with numpy (about a second, the first
time on a PC) into WAV files in the temp folder; Windows plays them in the
background (`winsound`), so the music costs the picture nothing. macOS uses
`afplay`, Linux `paplay` or `aplay`. Without numpy or a player the MUSIC
buttons do not appear and the game is silent. To listen to one tune alone:
`python tools/station/views/arena_music.py match high` (also `lobby`, `win`,
`lose`). Several stations on one PC each play their own copy - set MUSIC OFF
on all but one.

The station draws with Tk's canvas, which has no GPU: every shape is an item
Tk must create and paint, 25-70 µs each, and text the slowest. Measured on
the PC this was written on, in a fight: LOW about 25 frames a second, MEDIUM
about 21, HIGH about 18 at a quiet moment; with other programs busy (the same
plain test then painted half as fast) LOW gave about 17, and AUTO settled on
its plainest level and held about 28 of a 30 cap. What keeps it quick:
- AUTO, above;
- the side panel's text (the top bar, the station cards, the feed) is redrawn
  only when it changes; only the map's moving parts refresh, 5 times a
  second;
- far buildings are drawn as one shape each (the fog has flattened them);
  the towers' steel lattice, the power lines and the skyline are one item
  each, not dozens; windows close up are one dashed line a floor;
- the picture is clipped just past its edge, so Tk repaints only the picture,
  not the panels beside it, each frame;
- the station reads the game's socket in large pieces (it used to read a few
  bytes at a time, tens of thousands of times a second, which starved the
  window);
- the panels refresh about 7 times a second, the map's buildings only when
  the window changes size, and items go to Tk through direct Tcl calls.

### The logos

**Yandex**, the red circle with a white Я; **Beeline**, the black circle with
two yellow bands; **Ucell**, the purple rounded square with a white "Ucell".
They appear on the
towers, the holo-logos, the screens on the roofs, the lobby, the cards, the
map and the table.

## The network

The server is one thread with `select()` over every socket, and nothing in it
waits for one player:

| What goes wrong | What the server does |
|---|---|
| a player's PC stops reading (frozen, slow Wi-Fi) | it skips their picture frames (they are stale anyway) instead of piling them up |
| a connection goes silent (Wi-Fi gone, lid shut) | closed after 20 s without the station's once-a-second heartbeat; TCP keepalive also probes |
| a line longer than 512 B, or 4 KB with no newline | closed |
| a flood of lines | keys and commands are rate-limited; a flood closes the connection |
| junk bytes, broken or forged `$KEY` frames | ignored (frames carry a checksum) |
| a web browser on the port | closed |
| more than 16 connections | the rest are told the server is full |
| a reset connection, an error in one client | that client is dropped; the game goes on |
| a second server on the same port | it refuses to start and says why (Windows used to let two share the port) |
| a server still running while `arena.c` changed | the new server builds a new `arena.dll` and moves the one in use aside (`arena.old-*.dll`, deleted once no server holds it) |

Keys and frames go with Nagle off (no batching delay). The station reconnects
by itself if the link drops, and with `--join` it searches the network again
if the server it found has gone.

## Files

| File | What |
|---|---|
| `arena.h`, `arena.c` | the match: the city, flight, the tilting gun, damage, upgrades, heals, mending, respawn, the bots and their priorities, the keys, telemetry. Integers only |
| `server.py` | TCP server: the lobby, commands, admin, keys → drones, frames → everyone, the results table; answers `--join` on UDP |
| `test_arena.py` | 129 checks: a test match on your own, the city, the lobby and 6 bots, every key, damage at each gun level, the tilted gun, respawn, the shield, places, mending, pickups, the dance, bots going for the player first and 3 drone hits before each station hit, four whole bot matches, the server over real TCP with three players, one player with 6 bots, the network going wrong (split frames, junk, floods, resets, silence, a full server, a peer that does not read), and `--join` finding it |
| `../../../tools/station/views/l20_arena.py` | the 3D city view |
| `../../../tools/station/views/arena_music.py` | the music: four tunes as notes, synthesised with numpy, played in the background |

All the numbers are `#define`s at the top of `arena.h` (the rules) and
`arena.c` (the gun, the drone, the bots).

### The frames

Every 50 ms each player gets a cycle:

```
$YOU,slot,admin,name                  who you are (slot 255 = watching)
$PLR,slot,team,bot,online,name        the roster      $LOB,admin,can_start,watching
$ARN,ms,phase,count_ds,play_ds,standing,winner,test
$TWR,team,active,hp,place             x 3
$PIK,heal12,upgrade,heal24,heal_ds,upgrade_ds          the pickups out now, the next in 0.1 s
$DRN,slot,team,bot,alive,x,y,z,hdg,af,ar,hp,flags,band,respawn_ds,ammo,kills,deaths,tdmg,lvl,pitch,dance_ds,cool_cs
$AEV,type,a,b,v,x,y,z                 HIT KILL TOWER FALL SPAWN START GO OVER HEAL UPGRADE PICKUP
$ABL,id,team,x,y,z,lvl[,...]          bullets
$AEN,ms
$RES,place,team,active,hp,bots,kills,tdmg,defender      after the match
$CITY,i,n,x0,y0,x1,y1,h  /  $TWP,...  /  $PKP,i,kind,x,y,z      the map: on joining, then every 5 s
```

Units are cm, 0.1°, and cm/s². Flags: 2 reloading, 4 shielded, 8 dancing.
Slots 0-2 are the players, 3-8 the bots. Keys arrive as `$KEY,<key>,<1|0>*CS`: `w a s d`, `UP DOWN LEFT RIGHT`
and `ENTER` are held (renewed every 200 ms, let go after 0.6 s unrenewed);
`1-5 q e t ?` act once, when pressed. To be found, a station sends
`POWERSTATIONWARS?` to UDP 4100 (broadcast); the server answers
`POWERSTATIONWARS!,<tcp port>,<players>,<phase>`.

## Status (2026-11-25)

- `test_arena.py`: 129 of 129 checks pass. `arena.c` builds with zero warnings
  (`-Wall -Wextra`).
- The real station joined a real server (one player, 6 bots): AUTO, the
  buttons, W and T all work; settings are remembered.
- Matches played only by bots now run to the 10-minute limit and are ranked
  by HP: bots hit a station once for every 3 hits on drones, and a station
  mends 5 HP every 1.5 s. A player with an upgraded gun takes a station down
  in seconds.
- **Not yet played across separate PCs on a network**, and not yet run on a
  genuinely old laptop.
