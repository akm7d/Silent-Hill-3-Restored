"""Build the PC sd.afs slot list from a Silent Hill 3 PS2 ISO (SLUS-20622).

Rule (see PLAYBACK_SPEC.md): PC sd.afs WAV slots are the PS2 sound ids in ascending order, block by block:
  slot 0        reserved (no PS2 id)
  slots 1-130   SD.BIN ids (10000.., 11000.., 19000..; tvag and tmid, except 11052)
  slots 131-132 the `start` bank ids
  slots 133-224 area ids 12000-15999 (distinct ids over all area .td tables)
  slots 225-354 creature ids 17000-17999 (distinct ids over the c_* .td tables)
Slots 355-361 are not covered by the rule yet.
ps2_voll/ps2_volr = VOLL/VOLR registers at game level 127/127 (ps2vol.py); gain = value / 0x4000.

For each tvag id the PS2 playback rate is computed as LIBSMF2 does it:
  rate = VagiRate * 2^((note + progTranspose + splitTranspose - baseNote
                        + (progDetune + splitDetune + kf + baseFine) / 128) / 12)
  kf = (note - split.kfCenter) * split.kfPitch
usage: sh3_slots.py <ps2 iso> <out.csv>
"""
import csv, re, struct, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import iso9660, mfa, ps2bank, ps2pitch, ps2vol


def table_records(td):
    out = []
    for m in re.finditer(rb'tvag|tmid', td):
        o = m.start()
        sid = struct.unpack_from('<I', td, o + 8)[0]
        out.append((sid, m.group().decode(), td[o + 16], td[o + 17], td[o + 18]))
    return out


def load(iso_path):
    iso = iso9660.Iso(iso_path)
    banks, tables = {}, {}
    sd = iso.read('SD.BIN')
    banks['SD.BIN'] = ps2bank.global_bank(sd)
    tables['SD.BIN'] = table_records(sd[0x800:0x800 + 0x1460])
    for path, _ in iso.files():
        if not path.upper().endswith('.MFA') or 'GB.' in path.upper():
            continue
        buf = iso.read(path) if path == 'XBG0.MFA' else None
        try:
            ents = mfa.entries(buf if buf is not None else iso.read(path, 0, 1 << 16), chain=buf is not None)
        except Exception:
            continue
        e = {n: (o, s) for n, o, s in ents if n}
        get = (lambda o, s: buf[o:o + s]) if buf is not None else (lambda o, s: iso.read(path, o, s))
        for n, (o, s) in e.items():
            if n.endswith('.hd') and n[:-3] + '.bd' in e:
                name = n[:-3].rsplit('/', 1)[-1]
                banks[name] = ps2bank.Bank(name, get(o, s), get(*e[n[:-3] + '.bd']))
                if n[:-3] + '.td' in e:
                    tables[name] = table_records(get(*e[n[:-3] + '.td']))
    return banks, tables


def rate_for(bank, prog, note):
    """[(vag index, vag rate, PS2 playback rate)] for a tvag (prog, note) in `bank`."""
    if prog >= len(bank.prog):
        return []
    p = bank.program(prog)
    out = []
    for s in p['splits']:
        if s['low'] <= note <= s['high']:
            for si in bank.sset_samples(s['sset']):
                info = bank.smpl_info(si)
                vag = info['vag']
                vr = bank.vagi[vag][1]
                # LIBSMF2 0x57B4-0x5B98, integer path (see ps2pitch.py)
                kf = (note - s['kf_center']) * s['kf_pitch']
                sv = note * 128 + p['detune'] + s['detune'] + kf
                note_arg = (sv >> 7) + p['transpose'] + s['transpose']
                pr = ps2pitch.note2pitch(info['base_note'], info['detune'], note_arg & 0xFFFF, sv & 0x7F)
                reg = ps2pitch.voice_pitch(vr, pr)
                out.append((vag, vr, round(reg * 48000 / 4096, 1)))
    return out


EXCLUDED = {11052}   # SD.BIN tmid sequence with no WAV slot (anchors: slot 63 holds 11053, slot 64 holds 11054)


def slot_ids(tables):
    def ids(pred):
        return sorted({r[0] for name, recs in tables.items() if pred(name) for r in recs} - EXCLUDED)
    # slot 0 is reserved (no PS2 id); slots 1.. are the SD.BIN ids
    sd = [None] + ids(lambda n: n == 'SD.BIN')
    start = ids(lambda n: n == 'start')
    area = sorted({r[0] for n, recs in tables.items() for r in recs if 12000 <= r[0] < 17000 and not n.startswith('c_')})
    crea = sorted({r[0] for n, recs in tables.items() for r in recs if 17000 <= r[0] < 19000})
    return sd + start + area + crea


def main(iso_path, out):
    banks, tables = load(iso_path)
    owners = {}
    for name, recs in tables.items():
        for sid, typ, prog, note, vol in recs:
            owners.setdefault(sid, []).append((name, typ, prog, note, vol))
    with open(out, 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['slot', 'se_id', 'type', 'bank', 'program', 'note', 'volume', 'vag', 'vag_rate', 'ps2_rate',
                    'other_banks', 'ps2_voll', 'ps2_volr'])
        for slot, sid in enumerate(slot_ids(tables)):
            if sid is None:
                w.writerow([slot, '', 'reserved', '', '', '', '', '', '', '', '', '', ''])
                continue
            own = owners[sid]
            name, typ, prog, note, vol = own[0]
            if name == 'common':
                name = 'SD.BIN'
            res = rate_for(banks[name], prog, note) if typ == 'tvag' else []
            vag = ';'.join(str(r[0]) for r in res)
            vr = ';'.join(str(r[1]) for r in res)
            pr = ';'.join(str(r[2]) for r in res)
            others = ';'.join(sorted({o[0] for o in own[1:]} - {name, 'common'}))
            vols = ps2vol.voice_volume(banks[name], prog, note, vol) if typ == 'tvag' and prog < len(banks[name].prog) else []
            vl = ';'.join(str(v[1]) for v in vols)
            vrr = ';'.join(str(v[2]) for v in vols)
            w.writerow([slot, sid, typ, name, prog, note, vol, vag, vr, pr, others, vl, vrr])
    print('wrote', out)


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
