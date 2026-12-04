import os
import sys, csv, collections
sys.path.insert(0, '.')
import iso9660, mfa, kdt1
ISO = os.environ['SH3_PS2_ISO']
iso = iso9660.Iso(ISO)
tables = {'SD.BIN': iso.read('SD.BIN')[0x800:0x800 + 0x1460]}
for path, _ in iso.files():
    if not path.upper().endswith('.MFA') or 'GB.' in path.upper(): continue
    buf = iso.read(path) if path == 'XBG0.MFA' else iso.read(path, 0, 1 << 16)
    try: ents = mfa.entries(buf, chain=path == 'XBG0.MFA')
    except Exception: continue
    for n, o, s in ents:
        if n and n.endswith('.td'):
            tables[n[:-3].rsplit('/', 1)[-1]] = buf[o:o + s] if path == 'XBG0.MFA' else iso.read(path, o, s)
seqs = {}
for name, t in tables.items():
    for sid, k in kdt1.tmid_records(t):
        seqs.setdefault(sid, (name, k))
allc = collections.Counter()
for r in csv.DictReader(open('slotlist.csv')):
    if r['type'] != 'tmid': continue
    name, k = seqs[int(r['se_id'])]
    cmds = collections.Counter(); notes = 0; end = 0
    for t in range(len(k.tracks)):
        for tick, kind, a, b in k.events(t):
            end = max(end, tick)
            if kind == 'note': notes += 1
            else: cmds[hex(a)] += 1; allc[hex(a)] += 1
    print(r['slot'], r['se_id'], name, 'tpqn', k.tpqn, 'tracks', len(k.tracks), 'notes', notes, 'ticks', end, dict(cmds))
print('all commands', dict(allc))
