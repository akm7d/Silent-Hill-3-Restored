Silent Hill 3 Restored - controller preset
==========================================

This is a PRESET ONLY: two settings files for the "SH2: DC Gamepad Fix" by ProjectXsent, which makes Silent
Hill 3 PC work with any modern controller (Xbox, PlayStation, Switch and others, through SDL3). The gamepad fix
itself is not included; get it from its own page:

    https://github.com/ProjectXsent/sh2dc-gamepad-fix/releases

Files in this zip
-----------------
  sh3input.ini   button map for the gamepad fix (which controller button becomes which game button)
  key.ini        Silent Hill 3's own button assignment, matching that map

Installation
------------
1. Download sh3_gamepad_fix_v1.0.0.zip from the page above and copy its files (dinput8.dll, SDL3.dll,
   gamecontrollerdb.txt) into your Silent Hill 3 folder, next to sh3.exe.
2. Copy sh3input.ini from this zip into the same folder (replace the one from the gamepad fix if asked).
3. Back up your own savedata\key.ini, then copy key.ini from this zip into the game's "savedata" folder.
4. Start the game. sh3input.ini changes are picked up while the game runs.

To remove it: delete the gamepad fix files and sh3input.ini from the game folder, and put your own key.ini back.

Changing buttons later in the game's options rewrites key.ini; to get the preset back, copy it again.
