# Silent Hill 3 Restored

PS2 audio, HD Collection pictures and movies for Silent Hill 3 PC — built from your own discs.

**Silent Hill 3 on PC never sounded like the PlayStation 2 original. This project fixes that — not with a sound pack,
but by reverse-engineering the PS2's own sound driver and re-implementing it.** It also brings the HD Collection's 16:9
pictures to the PC game. Tools only: every sound, picture and movie is built at install time from discs you own; no
Konami data is included.

## Why the PC version sounds wrong
The 2003 PC port replaced the PS2's sound engine with fixed WAV files and DirectSound, and lost a lot on the way:
- **Wrong pitch.** Many effects play at the wrong rate. The footstep, for example, plays at 29,426 Hz on the PS2 (measured in PCSX2) but
  22,050 Hz on PC — about five semitones too low.
- **No reverb.** The PC kept the PS2's per-area reverb table and even calls its reverb function on every room change,
  but only stores two values; the PC never turns them into reverb, so every room sounds dry.
- **Doubled creature pitch spread.** The PS2 detunes creature sounds by up to +1 semitone; the PC by up to +2.
- **Frozen sequences.** On PS2, ambiences and the radio static are played live by a sequencer, with random pitch
  movement; the PC has short fixed recordings, some of them of the wrong sound.

## What we rebuilt
| | How | Verified against |
|---|---|---|
| **Pitch** | Sony's `sceSdNote2Pitch` and the driver's own scaling, re-implemented in the same integer math | PCSX2 logs: every single-sound pitch register matches **exactly** |
| **359 of 378 sound effects** | rendered from the PS2 disc's own sound banks, with the driver's envelopes, volume and pan laws | PCSX2's recorded voice output: spot checks correlate **0.999–1.000** |
| **Sequenced sounds** | our own player for the PS2's KDT1 sequence format, including the driver's random pitch LFO | PCSX2 logs: radio static **27 of 27** pitch registers exact, for all 8 voices |
| **Reverb** | the PS2's SPU2 reverb algorithm running live inside the PC game, with the presets the game programs per area | PCSX2's recorded reverb output: reproduced at **r = 0.99994** |
| **Creature pitch** | the PC's random range halved to the PS2's, in memory | PCSX2 logs: within ≈4 cents of the PS2 range |
| **Loop intros** | PS2 sounds that play an intro once and then loop, streamed by the plugin | the PS2 driver's loop points from the disc |

**How we know it's right:** the PS2 sound driver (the IOP modules LIBSMF2, LIBSD and SD_CALL on the disc) was read
instruction by instruction in Ghidra and with our own disassembler, alongside the open-source PS2SDK and the public
PSX-SPX documentation of the sound chip. No PS2 hardware was used: to check every rule, we built the open-source
**PCSX2 emulator** with a patch that logs **every write to the emulated sound chip** (pitch, envelopes, volumes,
key-ons, reverb) while the game plays, and compared our renders against those logs and PCSX2's recorded output. The PC game itself (`sh3.exe`) is left
untouched: a small `dsound.dll` plugin adds the reverb, the volume laws, the loop streaming and two in-memory patches.

**And the pictures:** the same plugin hooks the game's 2D sprite routine and its file loader, so 78 full-screen
pictures (examine close-ups, title, save screen, cutscene stills, the warning screen) show at 16:9 with the HD
Collection's real widescreen art, built by our own decoder/encoder for the game's texture format.

## Features (pick any)
| Feature | What you get | Needs |
|---|---|---|
| **PS2 audio** | All sound effects rendered as the PS2 plays them (pitch, volume and pan laws, envelopes, sequenced sounds, radio static, loop intros), the PS2's per-area reverb, PS2 creature pitch range. `sh3.exe` is not modified. | PS2 disc |
| **HD 2D** | Examine pictures, title and save screens at 16:9 from the HD Collection, the violence-warning picture at 16:9, the HD Konami logo, a 16:9 KCET logo. | PS3 disc, Steam006's fix |
| **HD movies** (not recommended) | All 7 movies at 1280x720 from the HD Collection, with the original soundtrack (from the PC files, or uncompressed from the PS2 disc). The opening and the ending credits are real HD re-renders, but several other HD Collection movies are just the 4:3 originals stretched to 16:9, so this is off by default. | PS3 disc, Steam006's fix |

## Install
1. Install Silent Hill 3 PC (1.0.0.1) and, for the HD pictures and movies, Steam006's
   [Silent Hill 3 PC Fix](https://community.pcgamingwiki.com/files/file/1331-silent-hill-3-pc-fix-by-steam006) (extract its zip into the game folder; the download page lists the zip's password).
2. Download the installer for your system from the [latest release](../../releases/latest):
   - **Windows:** `SH3-Restored-Installer.exe`, then double-click it.
   - **Linux / Steam Deck:** `SH3-Restored-Installer-x86_64.AppImage`. Make it executable (right-click ->
     Properties -> Permissions, or `chmod +x`), then double-click it.

   Nothing else is needed: Python, ffmpeg and everything the installer uses are inside it.
   - Windows may show "Windows protected your PC" (SmartScreen) because the installer is not code-signed:
     choose *More info -> Run anyway*. Some antivirus tools also flag self-contained Python programs; the
     source of every file is in this repository.
   - Steam Deck: switch to Desktop Mode to run the installer; play in Gaming Mode as usual.
   - If the AppImage does not start, your system lacks FUSE: install `libfuse2` (or `fuse3`), or run it as
     `./SH3-Restored-Installer-x86_64.AppImage --appimage-extract-and-run`.
3. In the window: choose the game folder, tick the features you want, point it at the discs those features need,
   and press **Install**. **Uninstall** in the same window puts the game back exactly as it was.

**Discs it reads** (your own copies; other regions are untested):
- PS2 audio: an ISO of **Silent Hill 3 NTSC-U (SLUS-20622)** (Redump: CRC-32 4f5f29e7).
- HD 2D and movies: **Silent Hill HD Collection USA (BLUS-30810)**, as a decrypted ISO or an extracted folder
  (containing `PS3_GAME/USRDIR/sh3`).

Building the movies takes a few minutes and about 2.5 GB of free space next to the game folder. The installer
checks space, write access, an existing `dsound.dll` from another mod and the Steam006 settings before it starts.

### Without the window
The installers also take the text installer's arguments, e.g.
`SH3-Restored-Installer.exe install --game "C:\Games\Silent Hill 3" --audio --2d --movies --ps2-iso SH3.iso --ps3 "SH HD Collection"`.
**Python version** (advanced users, other platforms such as macOS or ARM Linux): download
`SH3-Restored-Installer-Python.zip`, unpack it, and run `python3 SH3-Restored-Installer.py` (window) or
`python3 sh3_mod_install.py` (text). Needs Python 3.9+ with `numpy`, `Pillow` and Tk, and ffmpeg on PATH for the movies.
Options: `--movie-audio ps2` takes the movie soundtrack from the PS2 disc instead of the PC files.
`status` shows what is installed; `uninstall` restores the game exactly as it was.

**Backup:** by default the original files are kept in `SH3-Restored-Backup (<game folder name>)` next to the
installer; you can choose another folder, or turn the backup off (then Uninstall cannot restore the game and the
only way back is reinstalling it). Keep the backup folder until you uninstall; moving the game folder is fine.
**Settings:** everything the mod lets you adjust is in one file, `SH3Restored.ini` in the game folder: PS2 audio
on/off (`[Audio]`), reverb on/off and level (`[Reverb]`), the PS2 volume laws (`[Volume]`), the creature-pitch and
sound-buffer patches (`[Patches]`), and the list of pictures shown at 16:9 (`[WidePictures]`). Logs are off; to
report a problem, set `Enable=1` under `[Log]`, play until it happens, quit, and attach `SH3PS2Reverb.log` and
`SH3WidePics.log`.

**Linux/Steam Deck (Proton):** the plugin is a `dsound.dll`; set the launch option
`WINEDLLOVERRIDES="dsound=n,b" %command%` if your Proton version still prefers its own.

## Controller preset (optional)
**We supply a preset only, not the controller fix itself.** For modern controllers (Xbox, PlayStation, Switch and
others) Silent Hill 3 PC needs ProjectXsent's [SH2: DC Gamepad Fix](https://github.com/ProjectXsent/sh2dc-gamepad-fix)
(BSD-3-Clause), which has its own Silent Hill 3 download. Our preset is two settings files for it,
`SH3-Restored-Controller-Preset.zip`, a separate file in the [latest release](../../releases/latest); the installer
does not touch it.

1. Download `sh3_gamepad_fix_v1.0.0.zip` from the
   [gamepad fix releases](https://github.com/ProjectXsent/sh2dc-gamepad-fix/releases) and copy its files
   (`dinput8.dll`, `SDL3.dll`, `gamecontrollerdb.txt`) into your Silent Hill 3 folder, next to `sh3.exe`.
2. Copy `sh3input.ini` from our preset zip into the same folder (replace the gamepad fix's own copy if asked).
3. Back up your own `savedata\key.ini`, then copy `key.ini` from our preset zip into the game's `savedata` folder.
4. Start the game. Changes to `sh3input.ini` are picked up while the game runs.

To remove it, delete the gamepad fix files and `sh3input.ini` from the game folder and put your own `key.ini` back.
Changing buttons in the game's options rewrites `key.ini`; copy ours again to get the preset back.

## Building from source
- `widescreen-pics/plugin/build.sh` builds `dsound.dll` with clang + lld (no C runtime, no Windows SDK needed).
- `packaging/build_windows.sh` (Wine) and `packaging/build_linux.sh` (Docker) build the two release installers;
  `python3 make_release.py dist/` builds `SH3-Restored-Installer-Python.zip`, and
  `python3 make_release.py --controller dist/` builds `SH3-Restored-Controller-Preset.zip`.
- Tests: `python3 -m unittest` (root) and `cd ps2-audio && SH3_PS2_ISO=<iso> python3 -m unittest`.

## How it works / research
See [docs/REVERSE_ENGINEERING.md](docs/REVERSE_ENGINEERING.md) for what we found in the PS2 and PC programs, the
file formats, and how the rules were verified (code reading in Ghidra, SPU2 register logs from the game running in PCSX2,
offline renders compared with them, in-game checks). The sound driver specification is
[ps2-audio/PLAYBACK_SPEC.md](ps2-audio/PLAYBACK_SPEC.md).

## Contributors
- **akm7d**: project lead, direction, in-game testing with their own discs.
- **Claude (Anthropic, via Claude Code)**: code, reverse engineering, documentation.

## Credits
- PS2 SPU reverb algorithm: documented by Neill Corlett and in Martin Korth's (nocash) PSX-SPX; register values
  measured from the game.
- PS2 pitch table: PS2SDK (open source).
- The installers bundle Python, Tk, numpy, Pillow and FFmpeg (static build from
  [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg); FFmpeg source: https://ffmpeg.org).
- [PCSX2](https://pcsx2.net) for measurement (used as a tool, no code included), [Ghidra](https://ghidra-sre.org),
  [FFmpeg](https://ffmpeg.org).
- [sh3r-tools](https://github.com/i4pptem/sh3r-tools) was used early on to explore the formats; this project
  contains its own implementations.
- Steam006 for the [Silent Hill 3 PC Fix](https://community.pcgamingwiki.com/files/file/1331-silent-hill-3-pc-fix-by-steam006) this builds on.
- Silent Hill 3 © Konami. This is an unofficial fan project, not affiliated with Konami.

## Disclaimer
This project was written by [Claude Code](https://claude.com/claude-code) (Anthropic's AI coding agent, Claude Opus
5.5), directed and tested by akm7d. That covers the code, the reverse engineering and the documentation. Every result
was checked with automated tests, PS2 emulator logs and full playthroughs of the PC game, but it is AI-written
software: back up your game, use it at your own risk, and please report problems in the issues.

## Licence
GNU General Public License v3.0 (GPL-3.0); see [LICENSE](LICENSE). Covers this project's code and documents only; Silent Hill 3 and
all game data belong to Konami and are never distributed here.
