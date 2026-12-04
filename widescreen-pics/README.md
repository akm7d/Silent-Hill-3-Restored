# HD Collection 2D and movies (part of sh3_mod_install.py)

- `plugin/` — `dsound.dll` proxy (C, clang + lld, no CRT; `build.sh`). Forwards every dsound export to the system
  DLL. Hooks the 2D sprite routine (sh3.exe 1.0.0.1, 0x4DC770): sprites of a picture listed in `SH3Restored.ini` (`[WidePictures]`) get
  their X coordinates scaled by 4/3 around the screen centre. It also hooks the file loader (0x5FF280) to remember
  buffers holding a listed picture, for pictures loaded outside the picture slots (`brf3_omt`/`brf3_ura`: stage-object
  resources from the file table at 0x710C90). `ps2reverb.c` adds the PS2 audio features, active only
  when `SH3Restored.ini` has `[Audio] Enable=1`. Logs: `SH3WidePics.log`, `SH3PS2Reverb.log`. The version resource matters: without
  it Wine/Proton loads its built-in dsound instead.
- `sh3tex.py` — own reader/writer for the PC picture archive (`arc.arc` + `pic.arc`) and textures.
- `widepics.py` — builds the 16:9 pictures (HD region matching the PC picture widened by 4/3; 1024x512 8-bit for
  RGBA32 originals, original size/format otherwise) (including the violence warning), the HD Konami logo and a 16:9 KCET logo.
  `fits.csv`: where each PC picture sits in the HD frame (correlation r; below 0.85 the standard box is used).
- `movies/build_movies.py` — HD Collection Bink picture re-encoded to MPEG-1 1280x720, matched frame by frame to the
  PC movie so the soundtrack stays in sync; audio from the PC file or the PS2 disc (`ps2movie.py`); wrapped in the
  PC `.000` format (`sh3movie.py`).

Requirements: Steam006 fix with `Fix2DElements=1` and `ReplaceFiles=1` (the installer sets them); a 16:9 screen.
Checked in game: `br21` (elevator ride), `br32` (desk drawers), `muf1` (vise), `tr1f` (chained gate) and
the bathtub pair `brf3_omt`/`brf3_ura` (office-building Otherworld transition, via the loader hook) all widen correctly.
