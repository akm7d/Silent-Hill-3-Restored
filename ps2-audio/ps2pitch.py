"""Exact PS2 pitch-register computation for Silent Hill 3 (integer path of LIBSD + LIBSMF2).

note2pitch: Sony LIBSD sceSdNote2Pitch. The 140-entry table below is read from the disc's LIBSD.IRX (file
offset 0x5200) and is identical to PS2SDK's freesd.c table; the arithmetic follows PS2SDK's
re-implementation of the same function.
voice_pitch: LIBSMF2 0x5B5C-0x5B98: t = high32((rate << 16) * 0x057619F1); reg = (p * (t >> 10)) >> 16.
"""
TABLE = [32768,34716,36780,38967,41285,43740,46340,49096,52015,55108,58385,61857,32768,32782,32797,32812,32827,32842,32856,32871,32886,32901,32916,32931,32945,32960,32975,32990,33005,33020,33035,33050,33065,33080,33094,33109,33124,33139,33154,33169,33184,33199,33214,33229,33244,33259,33274,33289,33304,33319,33334,33349,33364,33379,33394,33410,33425,33440,33455,33470,33485,33500,33515,33530,33546,33561,33576,33591,33606,33621,33636,33652,33667,33682,33697,33712,33728,33743,33758,33773,33789,33804,33819,33834,33850,33865,33880,33896,33911,33926,33941,33957,33972,33987,34003,34018,34033,34049,34064,34080,34095,34110,34126,34141,34157,34172,34187,34203,34218,34234,34249,34265,34280,34296,34311,34327,34342,34358,34373,34389,34404,34420,34435,34451,34466,34482,34497,34513,34528,34544,34560,34575,34591,34606,34622,34638,34653,34669,34685,34700]


def note2pitch(center_note, center_fine, note, fine):
    fine_total = fine + center_fine
    f2 = fine_total + 127 if fine_total < 0 else fine_total
    f2 = int(f2 / 128) if f2 >= 0 else -int(-f2 / 128)
    n = note + f2 - center_note
    v3 = int(n / 6) if n >= 0 else -int(-n / 6)
    if n < 0:
        v3 -= 1
    off2 = fine_total - f2 * 128
    v2 = -1 if n < 0 else 0
    if v3 < 0:
        v3 -= 1
    half = int(v3 / 2) if v3 >= 0 else -int(-v3 / 2)
    v2 = half - v2
    val = v2 - 2
    off1 = n - v2 * 12
    if off1 < 0 or (off1 == 0 and off2 < 0):
        off1 += 12
        val = v2 - 3
    if off2 < 0:
        off1 = (off1 - 1) + f2
        off2 += (f2 + 1) * 128
    ret = (TABLE[off1] * TABLE[off2 + 12]) // 0x10000
    if val < 0:
        ret = (ret + (1 << (-val - 1))) >> -val
    return ret & 0xFFFF


def voice_pitch(rate, p):
    t = (((rate & 0xFFFF) << 16) * 0x057619F1) >> 32
    return ((p & 0xFFFF) * (t >> 10) & 0xFFFFFFFF) >> 16
