"""Compare PCSX2-measured key-ons with the slot list's predicted PS2 rates.

1. Every key-on gives (start address, pitch register). 2. Each bank's load address in sound RAM is found
by voting: base = SSA - VagiOffset over all key-ons and all samples of the bank; a base is accepted when
>= 2 distinct SSAs agree. 3. For each identified sample, the measured rate is compared with every PS2 rate
the slot list predicts for sounds using that sample (pitch register quantisation = 48000/4096 = 11.7 Hz).
usage: measure.py <SPU2Log.txt> <ps2 iso> <slotlist.csv> [SPU2mem.dat]
With a sound-RAM dump, each bank's load address is found by content (its sample data located byte-for-byte
in RAM) instead of by voting.
"""
import collections, csv, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import spu2log, sh3_slots

STEP = 48000 / 4096


def bases_from_ram(ram, banks):
    """{bank: base} where >= half of the bank's samples (first 32 bytes after any leading zero frame) are found
    at base + VagiOffset in the RAM dump."""
    out = {}
    for name, bk in banks.items():
        votes = collections.Counter()
        for off, rate, _ in bk.vagi:
            s = bk.bd_base + off
            chunk = bk.bd[s + 16:s + 48]
            if len(chunk) < 32 or chunk.count(0) > 24:
                continue
            p = ram.find(chunk)
            while p >= 0:
                votes[p - 16 - off] += 1
                p = ram.find(chunk, p + 1)
        if votes:
            base, n = votes.most_common(1)[0]
            if n >= max(2, len(bk.vagi) // 2):
                out[name] = base
    return out


def main(log, iso, slots_csv, ramdump=None):
    ev = [e for e in spu2log.events(log) if 0 < e['pitch'] < 0x3FFF and e['ssa'] > 0x5000]
    banks, tables = sh3_slots.load(iso)
    ssas = collections.Counter(e['ssa'] for e in ev)
    found = {}                                   # ssa -> (bank, vag)
    if ramdump:
        bases = bases_from_ram(open(ramdump, 'rb').read(), {k: v for k, v in banks.items() if k != 'common'})  # common = copy of SD.BIN
        print('banks in sound RAM:', {k: hex(v) for k, v in sorted(bases.items(), key=lambda x: x[1])})
        for name, base in sorted(bases.items(), key=lambda kv: kv[0] == 'common'):
            for k, (o, r, _) in enumerate(banks[name].vagi):
                # voices are keyed on at the sample's address or one 16-byte ADPCM frame before it
                found.setdefault(base + o, (name, k))
                found.setdefault(base + o - 16, (name, k))
    for name, bk in ([] if ramdump else banks.items()):
        offs = [v[0] for v in bk.vagi]
        votes = collections.Counter(s - o for s in ssas for o in offs if s - o >= 0)
        for base, n in votes.most_common(3):
            if n < 2:
                break
            for k, o in enumerate(offs):
                if base + o in ssas and base + o not in found:
                    found[base + o] = (name, k)
    pred = collections.defaultdict(list)
    for r in csv.DictReader(open(slots_csv)):
        if r.get('bank') and r.get('vag'):
            for v, pr in zip(r['vag'].split(';'), r['ps2_rate'].split(';')):
                if v:
                    pred[(r['bank'], int(v))].append((float(pr), r['slot'], r['se_id']))
    seen = {}
    for e in ev:
        key = found.get(e['ssa'])
        k2 = (key, e['pitch'])
        if k2 in seen:
            seen[k2]['count'] += 1
            continue
        seen[k2] = dict(e, sample=key, count=1)
    ok = bad = unknown = 0
    rows = []
    for (key, pitch), e in sorted(seen.items(), key=lambda x: (str(x[0][0]), x[0][1])):
        cands = pred.get(key, []) if key else []
        bank_rate = None
        if key:
            bank_rate = banks[key[0]].vagi[key[1]][1]
        match = [c for c in cands if abs(c[0] - e['rate']) <= STEP]
        verdict = 'MATCH' if match else ('no-prediction' if not cands else 'DIFF')
        ok += verdict == 'MATCH'; bad += verdict == 'DIFF'; unknown += verdict == 'no-prediction'
        rows.append((key, e['rate'], bank_rate, [c for c in cands][:4], verdict, e['count'], e['rev_l'],
                     hex(e['adsr1'] or 0), hex(e['adsr2'] or 0)))
    for r in rows:
        print(r)
    print('distinct (sample, pitch):', len(rows), 'MATCH', ok, 'DIFF', bad, 'no prediction', unknown,
          'unidentified SSAs', sum(1 for s in ssas if s not in found))


if __name__ == '__main__':
    main(*sys.argv[1:5])
