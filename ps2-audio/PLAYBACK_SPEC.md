# SH3 PS2 sound-effect playback — specification from the PS2 driver code

Sources: IOP modules on the SLUS-20622 disc, disassembled with `irxdis.py` (addresses are .text offsets of the
module, linked at 0). Sony library behaviour: PS2SDK `iop/sound/libsd` (`freesd.c`). Status tags:
**[code]** read from the driver, **[sdk]** from PS2SDK/Sony docs, **[data]** from disc data, **[todo]** unproven.

## Module chain
- `SD_CALL.IRX` — Konami request server (SIF RPC from the game), calls into LIBSMF2 by export number. **[code]**
- `LIBSMF2.IRX` ("libsmf2_driver") — sound engine; the only module calling `sceSdNote2Pitch`,
  `sceSdSetParam` (voice registers), `sceSdSetSwitch` (key on/off, reverb mix), `sceSdSetEffectAttr`. **[code]**
- `LIBSD.IRX` — Sony sound device library (SPU2 register access). **[sdk]**

## Sound table lookup — LIBSMF2 0x1227C **[code]**
Table must start with `SdDt`; record walk with tags `tvag` (single sample), `tmid` (sequence, KDT1 data) and
`tvst` (not present in SD.BIN; to be found). Records are matched by id (u32 at +8) or by index.
For `tvag` the request gets type 1 and the record bytes +0x10 program, +0x11 note, +0x12 volume, plus the
u32 at +0x0C. `tmid` gives type 2 with the sequence pointer. **[code]**

## Voice setup and pitch — LIBSMF2 ~0x5700–0x5BB0 **[code]**
Per voice, from the program (`s7`), split block (`s1`, Sony layout) and sample record (`s4`):
- centre note = sample +0x0B (base note), centre fine = sample +0x0C.
- key-follow term `kf = (note - split.kfPitchCenter[+0x0B]) * split.kfPitch[+0x0A]` (signed byte).
- `s = note*128 + pitchBend + prog.detune[+9] + split.detune[+0x13] + kf`
- `note_arg = (s >> 7) + prog.transpose[+8] + split.transpose[+0x12]`, `fine_arg = s & 0x7F`
- `p = sceSdNote2Pitch(centreNote, centreFine, note_arg, fine_arg)` (0x5B50) **[code]**; Sony's function adds
  centreFine to fine (fine units 1/128 semitone) and returns 0x1000 at equal notes **[sdk]**.
- then `p` is scaled by the sample's Vagi rate with constant 0x057619F1 (= 2^32·1024/48000/…, i.e. ×rate/48000)
  (0x5B5C–0x5B70). **[code]** — exact rounding still to be transcribed.
Result: playback rate = VagiRate × 2^((note + transposes − baseNote + (detunes + kf + centreFine)/128) / 12).
**Consequence:** a `tvag` whose note differs from its sample's base note plays shifted by that many semitones
(e.g. SE 11004: note 44 on a base-43 sample = +1 semitone). Using only the bank rate is wrong for those. **[code]+[data]**

## Volume / pan — LIBSMF2 voice setup 0x535C (0x57B4–0x5AD8) **[code] + [measured]**
Call chain for a `tvag`: play-SE entry `0x11D1C(set, id, levelL, levelR)` (levels from the game, 0..127) →
`0x3040(bank<<8|prog, note<<8|fine, velL, velR)` → `0x38D0` → `0x33EC` (split/sample walk) → `0x535C` (per voice).
Implemented in `ps2vol.py` (integer path, C truncation `tz`):
1. `velL = tz(tvagVol·levelL, 128)`, `velR = tz(tvagVol·levelR, 128)` (0x11F2C–0x11FA8; tvagVol = record +0x12).
   velL is also the velocity tested against the sample's velocity range (+1/+2) in 0x33EC.
2. `v = clamp127((progVol[+6]·splitVol[+0x10] >> 7) + tz((note − split.kfAmpCtr[+0x0D])·split.kfAmp[+0x0C], 16))`
3. `pan1 = clamp127(progPan[+7] + splitPan[+0x11] + tz((note − split.kfPanCtr[+0x0F])·split.kfPan[+0x0E], 16) − 64)`
4. `pan = clamp127(bankPan + pan1 + samplePan[+0x0D] − 128)`; bankPan/bankVol = bytes +0x19/+0x16 of the 28-byte
   bank table at LIBSMF2 data 0x17110 + bank·28 (all loaded banks: vol 127, pan 64, read from IOP memory).
5. `a = v · sampleVol[+0x10]`; pan < 64: `L = a, R = pan·2a >> 7`; else `L = (64 − (pan & 63))·2a >> 7, R = a`
   (linear amplitude pan, centre 64 = both full).
6. `L = L·bankVol >> 7`, `R = R·bankVol >> 7`; if the mono flag (data 0x15378) is set, `L = R = (L+R) >> 1` (it is 0).
7. `VOLL = tz(L·velL, 128)`, `VOLR = tz(R·velR, 128)`. Register gain = value / 0x4000 (linear).
**Verified [measured]:** every logged key-on of 10000, 10002, 10004, 11000, 11032 (≈150 events): menu sounds
10000/10002/10004 give exactly the predicted VOLL at levelL 127 (8558, 7317, 10790); every observed VOLL/VOLR pair
of the in-game sounds is reproduced exactly by one integer (levelL, levelR) pair (e.g. 11000 at 74/76 and 33/35,
footsteps 11032 at 75/76, 36/38). So everything except the game's levels is static bank data.
`slotlist.csv` `ps2_voll`/`ps2_volr` = the registers at levels 127/127 (gain 0.015–0.954; 26 of 400 voices have
L ≠ R, mostly stereo pairs of two voices panned hard left/right).
The game's levelL/levelR (3D distance/direction, EE side) **[todo]**.

## Envelope (ADSR) — LIBSMF2 0x569C–0x56E4, voice writer 0x12B94 **[code] + [measured]**
- ADSR1 = sample record +0x12, ADSR2 = sample record +0x14, copied unchanged into the voice block (0x569C/0x56B4).
  The sample's key-follow AR/DR/SR/RR/SL bytes (+0x16..+0x1F) are not used on this path (and are 0/0x3C in all banks).
- Attack mode: 0x56CC tests `ADSR1 & 0x80` (bit 7, part of DR — not the attack-mode bit 15) and stores 5 or 1;
  the writer 0x12F04 takes bit 0 of that value as ADSR1 bit 15. Both values have bit 0 set, so **ADSR1 bit 15
  (exponential attack) is always forced on**: sample 0x00FF → register 0x80FF, 0x14FF → 0x94FF.
  Measured: every logged key-on matches `ADSR1 = sample | 0x8000`, `ADSR2 = sample` (SD.BIN 120/105/84/71/101, c_big 3).
- Meaning (SPU2 ADSR, PCSX2 `SPU2/ADSR.cpp` **[sdk]**): almost all samples (≈398 of 419 records used by tvag slots)
  have AR 0 (full level in ≈3 samples), SL 15 (no decay), SR 0x7F (sustain held), linear release with RR 9–19.
  Release time from full level (linear, −8 per step, step every `2^max(0,RR−11)` samples, `−8<<max(0,11−RR)`):
  RR 10 → 2,048 samples (43 ms), 12 → 8,192 (171 ms, the common value), 15 → 1.37 s, 16 → 2.7 s, 19 → 21.8 s.
  ≈21 sample records have AR > 0 (exponential attack ramp) — bakeable at the sample start.
  So for one-shots the envelope is flat until the sample ends; it matters only when the game keys a sound off
  (release fade) and for the few AR > 0 attacks.

## Reverb **[code + measured]**
Per-voice effect send is switched with `sceSdSetSwitch(core|0x1900, mask)` (VMIXEL) and `|0x1B00` (VMIXER)
(LIBSMF2 0x14000–0x14024); effect type/depth set by `sceSdSetEffectAttr` (0x141AC).
- **Only core 0 (sound effects) has reverb on** (ATTR bit 7 set: 0xC080/0xC0A0); core 1 (music) ATTR 0xC001, no
  reverb parameters written. VMIXEL/VMIXER = all 24 voices on both cores → every effect voice sends to reverb.
- **Two Sony presets** (identified by the register values, = PlayStation SPU presets): **Studio Small** (APF sizes
  0xCC/0x94, IIR 0x70F0, COMB 0x4FA8/0xBCE0/0x4410/…) at boot/title with EVOL 0x3200; **Room** (APF 0x1F4/0x16C,
  IIR 0x6D80, COMB1 0x54B8, COMB2 0xBED0, WALL 0xBA80) in game, return level EVOL per area: 0x0C00 (−14.7 dB),
  0x0A00 (−16.3 dB), 0x1E00 (−6.7 dB) seen. Reverb work area ESA 0xEFFF8/0xFFFF8 per core.
- The area → EVOL table (game EE code / SD_CALL commands) is not extracted yet.
**PC:** no reverb on ordinary effects; DirectSound FX (`dsFxSet`) only on slots 143, 187 and the radio 355–358.
**Design (not built):** reverb cannot be baked faithfully (per-area level, tails past the sample, loops, the same
slot in many areas). Faithful = runtime: the existing dsound proxy (widescreen-pics/plugin) runs an SPU2 Room reverb
(algorithm per nocash/PSX-SPX; PCSX2 SPU2/Reverb.cpp as reference only) on the sound-effect buffers' mix at the
area's EVOL, with the PC area id mapped to the PS2 area table. Needs: the PS2 area → EVOL table, the PC's current
area variable, and a way to keep music (CRI AIX/ADX path) out of the reverb.

## PC port (sh3.exe 1.0.0.1) — how it plays the same effects **[code]** unless noted
- The PC never parses the PS2 tables or banks: no `tvag`/`tmid`/`SdDt`/`IECS` constants anywhere in sh3.exe,
  although the PC .arc archives ship 31 PS2 area banks byte-identical (+ `town`). They are dead data.
- Game code calls the play function `0x46CD50(slot, volume float, pan float)` with **sd.afs slot numbers as
  compile-time constants** (233 call sites, e.g. slot 42 at 0x49A7A7, 144 at 0x4AB50B). The PS2 sound ids were
  replaced by slot numbers when the game was ported; no id→slot table exists at runtime.
- `0x46CD50` → `0x4A82B0` → `0x4EE620` (DirectSound play). `data/sound/sd.afs` is opened at 0x4EEF07.
- Volume (0x4EDB6F): `SetVolume(table[v] · 10)` (10 = 10000/960 truncated), table at 0x6B79B8, 128 × int32,
  table[0] = −960 → −96 dB, table[127] = 0. In dB: v 64 → −5.8, 32 → −11.7, 16 → −17.5, 8 → −23.0, 1 → −36.1.
  This is close to a linear-amplitude law 20·log10(v/127) (−6.0, −12.0, −18.0, −24.0, −42.1), i.e. the PS2's
  linear register law, within 0.5 dB for v ≥ 16. **[code]**
- Pan (0x4EDBA7): `SetPan((p − 64) · 10000 / 64)` — DirectSound attenuates the far channel by that many 1/100 dB,
  so p = 96 → far side −50 dB, while the PS2's linear pan at 96 gives −6 dB. **The PC pan law is far steeper than
  the PS2's** (PS2 side: game levels L/R, and the static bank pan, both linear). **[code]**
- **Static PS2 gain is missing on the PC:** the PS2 multiplies each sample by bank/program/split/sample volumes and
  the tvag volume (step 2–7 above, `ps2_voll`); the PC plays its WAVs at their file level.
- Pitch: `SetFrequency` only when the caller sets flag 0x20: freq = base × (1 + p/1024), clamped 100..200000 Hz,
  where base = the WAV header rate (0x4EE7B3–0x4EE837). Otherwise every effect plays at its WAV header rate.
  **The PS2 per-sound pitch (Note2Pitch × Vagi rate / 48000) is never applied.**
- Slots 225–354 (0xE1–0x162, creature banks) get `rand() & 0x7F` as p → random +0..12.4 % pitch (0x4EE653).
  The PS2 randomises these too, but only by +0..1 semitone (+5.9 %) (see "Verified in the PCSX2 emulator").
- Slot 362 (0x16A) is handled separately (0x4A82BC).
- PC WAV content differs from the PS2 sample, not only its header **[data]**: slot 9 vs PS2 SD.BIN sample 32
  (20000 Hz): PC 1.52 s / PS2 0.94 s, PC ≈ 1/3 amplitude, slower decay; best alignment at a 1.2× time stretch,
  i.e. the PC plays it ≈ 3.2 semitones low. The PC WAVs therefore cannot be "re-tagged"; the PS2 samples must
  be decoded and used directly.

## PC sd.afs slot list — `slotlist.csv` (generated by `sh3_slots.py` from the PS2 ISO)
Rule (fits 212/218 bit-exact anchors and 117/121 high-confidence PC-audio matches):
- slot 0 reserved; slots 1–130: SD.BIN sound ids in ascending order (10000.., 11000.., 19000..), tvag and tmid,
  except 11052 (a tmid sequence; candidate for the special ADX slot 362);
- slots 131–132: `start` bank (10007, 10011);
- slots 133–224: distinct area ids 12000–15999 ascending; slots 225–354: distinct creature ids 17000–17999.
- 355–358: radio static = sequence 11052 channels 0–3 (random-LFO rule); 359: loop body of
  17122 (chained after 328); 360: no PS2 source and no code reference found (kept); 361: 0.3 s silence;
  362–365 ADX; 366–377 AIX (likely pre-rendered PS2 sequenced music).
Evidence per slot is in the CSV: `pc-audio-high/medium` = our spectrogram match of the PC original WAV
(time-stretch tolerant; known pairs ≥0.973, wrong pairs ≤0.956), `ref-pack-bitexact` = the Audio Enhancement
Pack's file contains that PS2 sample bit-exactly (reference only), `rule-only` = position from the rule.
Executable code alignment confirms 21 more slots, resolves all 4 conflicts in favour of the rule
(the PC WAVs there hold wrong recordings) and finds no contradiction.
Originally: 292 slots anchored, 62 rule-only, 4 conflicts: 300 and 330–332 (c_shb: PC files hold 17126, 17127, 17125 —
either the PC orders this bank by table record or put the wrong sounds there; runtime check needed).
`ps2_rate` = PS2 playback rate from the proven LIBSMF2 formula.

## Verified in the PCSX2 emulator (SPU2 register logs) **[measured]**
- SD.BIN sample data sits at sound-RAM 0x5010 + the sample's Vagi offset (key-on address); voices are keyed on at
  the sample address or one 16-byte frame before it.
- Pitch registers are exact: `ps2pitch.py` reproduces the driver's integer path, Sony `sceSdNote2Pitch` (table read
  from the disc's LIBSD.IRX @0x5200, identical to PS2SDK's) then LIBSMF2's scaling `t = hi32((rate<<16)·0x057619F1)`,
  `reg = (p·(t>>10))>>16`; `slotlist.csv` `ps2_rate` = reg·48000/4096. Single sounds (tvag) match exactly; e.g. the
  footstep 11032 plays at 29425.8 Hz on the PS2, while the PC plays it at 22050 Hz (≈5 semitones low).
- Sound-RAM layout: SD.BIN 0x5020, music bank 0x106810, area bank 0x156810, three creature banks 0x17E810 / 0x19C810 /
  0x1BA810. Non-creature sounds always play at one fixed pitch.
- **Creature sounds get a random pitch offset on the PS2: +0 … +127/128 semitone** (never below the base, maximum
  ratio 2^(127/1536) = 1.0590), i.e. a random fine value 0..127 in LIBSMF2's 1/128-semitone units, sent by the game.
  The PC (0x4EE653–0x4EE7F3) uses `p = rand() & 0x7F`, `freq = base·(1 + p/1024)`: +0 … +12.4 %, twice the PS2
  range. Fix: the byte at VA 0x4EE675 `and eax, 0x8000007F` → `0x8000003F` (p = 0..63, +0 … +6.15 %, within ≈4 cents
  of the PS2); it changes only the creature path. The plugin applies it in memory (`SH3Restored.ini` `[Patches]` CreaturePitch).
- Samples keyed at many pitches, including exact octaves, are sequencer (tmid/KDT1) playback: see "Sequences" below.
- End to end, the baked WAVs correlate 0.999–1.000 with the dry voice output recorded in PCSX2, at a level ratio of 0.99.

## Sequence pitch terms (LIBSMF2) **[code]**
Sequence note-on (0xE238–0xE2F8) adds, in 1/128-semitone units, before `sceSdNote2Pitch`:
`note·128 + prog.detune + split.detune + kf + voice.portamento(+0x32) + chan.LFO1(+0x1C) + chan.LFO2(+0x2A)
 + bend(chan.bend +0x60)`, then `note_arg = (s>>7) + prog.transpose + split.transpose`, `fine = s & 0x7F`.
- Pitch bend `0x9074(voice, b)`: 14-bit, centre 0x2000. b > 0x2000: `(rangeUp·(b−0x2000))>>6`;
  b < 0x2000: `−(rangeDown·(0x2000−b))>>6`; range bytes at voice +0x1C (up) / +0x1D (down), in semitones.
  Matches sh3_bgm_102: its one 0x48 bend explains its one 2-step-high note.
- Channel LFOs (0x9310–0x9440): triangle oscillators — LFO1 value +0x1C, step +0x1A, limit +0x1E,
  direction +0x14; LFO2 value +0x2A, step +0x2C, limit +0x2E, direction +0x30, enable +0x28.
- Voice LFO / vibrato set by controllers 0x0D (depth → chan +0x5B), 0x0E, 0x11 (phase mode → chan +0x5E,
  0xE050). Portamento: voice +0x20..+0x32 copied from the previous voice or from chan +0x34..+0x44 (0xDD10).
- Controller dispatch: `0xBE08(channel, controller, value)`, table at 0x14FB0 (127 entries).
- Measured on sequence 11052 (the one with no PC WAV slot): 4 voices modulated continuously (≈2,130 PITCH
  writes each, ranges up to ±25 %) = vibrato; **all** its notes, modulated or not, are centred exactly
  1 semitone below the static prediction. Source of that constant offset: one of its channel controllers
  (0x0D/0x0E/0x11/0x1F/0x16) through the LFO/portamento state — **[todo]**, best settled by reading the
  channel structure from an emulator snapshot while 11052 plays.
- **Resolved (IOP memory while 11052 plays):** LIBSMF2 loaded at IOP 0x8F930 (three code
  fragments agree); channel array at module +0x17360, 0x7C bytes each. 11052's channels are 16–19 (vibrato
  depths 10/23/2/96, mode byte 1). Their **pitch-bend value is 0x0000** (full down) while every other channel
  is 0x2000 (centre); LFO1/LFO2 are idle (all zero). Bend formula: −(rangeDown·0x2000)>>6 = −128·rangeDown,
  i.e. exactly −1 semitone with a 1-semitone range — the offset measured on every 11052 note. 11052's sequence
  has no bend command, so the 0 comes from how the sound is started.
- **Bend source traced end to end [code + memory]:**
  1. EE game loop `0x1E33F4` walks 4 records at EE 0x1D30700 (24 bytes each, one per 11052 channel) and calls
     `0x15E0F0(channel, bend = (s16)rec+0x10, floats rec+8 / rec+0xC)`.
  2. `0x15E0F0` → EE `0x1E5E00(channel, level1, level2, bend)`, which packs SD_CALL command
     `0x45000000 | ch | (level1&0x7F)<<16`, `(level2&0x7F)<<16 | (bend & 0xFFFF)` and sends it (`j 0x1E51B0`).
  3. SD_CALL dispatcher routes command 0x45 to `0x2540`, which starts sound 0x2B2C (11052) in sequence slot 1
     and calls LIBSMF2 export #89 (level1), #94 (level2) and **#96 (bend)** for the channel.
  4. LIBSMF2 export #96 = `0x7740`: `chan[slot·16 + ch].bend = value << 7`.
  The record's +0x10 bend field is written only by two initialisers (EE 0x15E1F0, 0x1E410C), both to 0; the
  update loop writes only rec+8. So the game always sends bend 0 → channel bend 0x0000 → −1 semitone on every
  11052 note. This is the PS2's behaviour (by design or by an unset field), and a faithful render must keep it.
  Save-state check: all 4 records read state 2, +4 = 7, bend 0.
- Program header +0x18..+0x1E = four u16 (12 for SD.BIN program 5, 0 elsewhere): Sony LFO pitch-depth fields.


## Sequences (tmid / KDT1) — renderer rules (`seqrender.py`) **[code] + [measured]**
Verified against logged PS2 playback (7 sequences, 49 voices).
- **Ticks:** thread wake every 71,884 IOP cycles (1950 µs = 71884/768 output samples), 4 sequencer runs per wake;
  per run and track `acc += step`, on `acc >= 0x100`: `acc &= 0xFF`, process one tick. Initial step/acc 0x68.
  0x4C v → step v; 0x4D v → v|0x80; 0x47 v → min(2v+10, 255) (all tracks). Ticks/s = 8.0128·step, used as is:
  Konami's PC recordings of the music sequences run at this nominal rate (+0.17 %); PCSX2 runs 1.6 % slower (runs
  skipped under the driver lock), treated as emulation timing [measured].
- **Events used:** 0x46 channel, 0x49 program, 0x0B expression, 0x07 volume, 0x0A pan, notes (velocity 0 = off),
  0x4A/0x4B = note-off of the track's last note, 0x4C/0x4D tempo, 0x7F end; 0x01 (always 0), 0x63/0x06 (params
  20/30, ignored by the driver) and 0x76 have no audible effect here. Loop period = longest track (creature beds).
- **Voice:** sample and pitch exactly as tvag (split by note; `ps2pitch`), ADSR1|0x8000 / ADSR2 from the sample
  record; key-off → SPU2 release (ADSR2 bits 0–4 rate, bit 5 exponential). SPU2 4-tap Gaussian interpolation.
- **Volume (integer, `voice_gain`):** v, pan1, sample vol/pan as in "Volume / pan" (0x535C); then (0x882C)
  `x = 127·S·expr·chanVol >> 14`, `x = x·v·sampleVol >> 14`, `x = x·C >> 7` with S = C = 127 [measured constants:
  per-sequence word data+0x21B54, channel word +0x62]; pan = pan1 + samplePan + chanPan − 128, same linear pan law;
  `L,R = L·vel>>7, R·vel>>7` (velocity curve linear); then note-on 0xE17C: `VOLL = L·g(levelL) >> 7` with
  `level = tz(tmidVol[+16]·gameLevel, 128)` and `g(x) = x·x >> 7` (curve 2, 0xEA18). Defaults expr = chanVol = 127.
  Reproduces all 49 logged VOLL/VOLR exactly (game levels 125/127 for pan 0).
