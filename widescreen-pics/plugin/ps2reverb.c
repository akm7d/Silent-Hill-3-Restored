/*
 * PS2 reverb for Silent Hill 3 PC (1.0.0.1), part of the dsound.dll proxy.
 *
 * The PS2 sends every sound-effect voice to the SPU2 reverb (core 0) and plays it back at a per-stage return level;
 * music is dry. The PC kept the PS2's per-stage table (sh3.exe 0x6CAD08: type, depth) and its sdSetReverb(type,
 * depth) backend (0x4EE130) still runs on every stage change, but only stores two floats for DirectSound FX:
 *   0xBBAF88  type  -> -25.0 (1 = Room), -15.0 (2 = Studio A), -30.0 (other)
 *   0xBBB514  depth -> 600 / 720 / 1800 / 3000 for depth 10 / 12 / 30 / 50   (PS2 EVOL = depth << 8)
 * This module polls those two floats, and:
 *   - tracks the secondary buffers the game's sound code creates (IDirectSound8::CreateSoundBuffer /
 *     DuplicateSoundBuffer called from sh3.exe 0x4ED000-0x4EF200; CRI's music buffers are not tracked),
 *   - every 5 ms mixes what those buffers are about to play (their own position, frequency, volume, pan) into a
 *     reverb send, runs the SPU2 reverb on it (documented PS1/PS2 algorithm, Dr. Hell / nocash PSX-SPX; register
 *     values of the two presets as the PS2 game programs them, measured in PCSX2), and streams the wet output through
 *     one extra DirectSound buffer at the stage's return level.
 * Verified offline: the same algorithm reproduces the PS2 reverb output from its input at r 0.99994 / 0.99997
 * (a PS2 capture). Settings: SH3Restored.ini [Audio] Enable=1, [Reverb] Enable=1, Gain=100 (percent).
 */
#include <stdint.h>

typedef void *HANDLE, *HMODULE;
typedef unsigned long DWORD;
typedef int BOOL;
typedef long HRESULT;
#define WINAPI __stdcall
__declspec(dllimport) HANDLE WINAPI CreateFileA(const char *, DWORD, DWORD, void *, DWORD, DWORD, HANDLE);
__declspec(dllimport) BOOL WINAPI WriteFile(HANDLE, const void *, DWORD, DWORD *, void *);
__declspec(dllimport) BOOL WINAPI VirtualProtect(void *, uintptr_t, DWORD, DWORD *);
__declspec(dllimport) void *WINAPI VirtualAlloc(void *, uintptr_t, DWORD, DWORD);
__declspec(dllimport) DWORD WINAPI GetPrivateProfileIntA(const char *, const char *, int, const char *);
__declspec(dllimport) HANDLE WINAPI CreateThread(void *, uintptr_t, DWORD(WINAPI *)(void *), void *, DWORD, DWORD *);
__declspec(dllimport) void WINAPI Sleep(DWORD);
__declspec(dllimport) void WINAPI InitializeCriticalSection(void *);
__declspec(dllimport) void WINAPI EnterCriticalSection(void *);
__declspec(dllimport) void WINAPI LeaveCriticalSection(void *);
__declspec(dllimport) BOOL WINAPI FlushInstructionCache(HANDLE, const void *, uintptr_t);
__declspec(dllimport) HANDLE WINAPI GetCurrentProcess(void);
__declspec(dllimport) BOOL WINAPI ReadFile(HANDLE, void *, DWORD, DWORD *, void *);
__declspec(dllimport) BOOL WINAPI CloseHandle(HANDLE);
#define INVALID_HANDLE ((HANDLE)(intptr_t)-1)
int _fltused = 1;                          /* no C runtime: the linker expects this marker when floats are used */

extern void *real[13];                     /* system dsound exports, filled by sh3widepics.c */
void path_in_dir(char *out, const char *file);
int log_enabled(void);

/* ---------- log ---------- */
static HANDLE rlog = INVALID_HANDLE;
static void rsay(const char *s)
{
    DWORD w, n = 0;
    while (s[n]) n++;
    if (rlog != INVALID_HANDLE) WriteFile(rlog, s, n, &w, 0);
}
static void rsayd(const char *label, long v)
{
    char b[16]; int n = 0, neg = v < 0; unsigned long u = neg ? -v : v;
    do { b[n++] = '0' + u % 10; u /= 10; } while (u);
    rsay(label);
    char o[18]; int k = 0;
    if (neg) o[k++] = '-';
    while (n) o[k++] = b[--n];
    o[k++] = '\r'; o[k++] = '\n'; o[k] = 0;
    rsay(o);
}

/* ---------- small math (no C runtime) ---------- */
static float exp2f_(float x)
{
    if (x < -30) return 0;
    int i = (int)x; if ((float)i > x) i--;
    float f = x - i;
    float p = 1 + f * (0.6931472f + f * (0.2402265f + f * (0.0555041f + f * (0.0096181f + f * 0.0013334f))));
    union { float f; uint32_t u; } r = {p};
    r.u += (uint32_t)i << 23;
    return r.f;
}
static float log2f_(float x)                 /* x > 0; |error| < 1e-5 */
{
    union { float f; uint32_t u; } v = {x};
    int e = (int)((v.u >> 23) & 255) - 127;
    v.u = (v.u & 0x7FFFFFu) | 0x3F800000u;      /* mantissa m in [1, 2) */
    float t = (v.f - 1) / (v.f + 1), t2 = t * t; /* ln m = 2(t + t^3/3 + t^5/5 + ...), t <= 1/3 */
    float ln = 2 * t * (1 + t2 * (1.0f / 3 + t2 * (1.0f / 5 + t2 * (1.0f / 7 + t2 * (1.0f / 9)))));
    return e + ln * 1.4426950f;
}
static float db100_to_gain(long v) { return v <= -10000 ? 0 : exp2f_((float)v * (3.3219281f / 2000.0f)); }

/* ---------- SPU2 reverb ---------- */
enum { APF1_SIZE, APF2_SIZE, SAME_L_DST, SAME_R_DST, COMB1_L_SRC, COMB1_R_SRC, COMB2_L_SRC, COMB2_R_SRC, SAME_L_SRC,
       SAME_R_SRC, DIFF_L_DST, DIFF_R_DST, COMB3_L_SRC, COMB3_R_SRC, COMB4_L_SRC, COMB4_R_SRC, DIFF_L_SRC,
       DIFF_R_SRC, APF1_L_DST, APF1_R_DST, APF2_L_DST, APF2_R_DST, IIR_VOL, COMB1_VOL, COMB2_VOL, COMB3_VOL,
       COMB4_VOL, WALL_VOL, APF1_VOL, APF2_VOL, IN_COEF_L, IN_COEF_R, WORK_SIZE, NREG };
/* register values as SH3 programs them (PCSX2 SPU2 log, a PS2 capture); WORK_SIZE = EEA - ESA + 1 (words) */
static const int32_t ROOM[NREG] = {500, 364, 4952, 3276, 4032, 2204, 3536, 1980, 3288, 1756, 3284, 1752, 3280, 1748,
    3280, 1748, 3280, 1748, 1744, 1240, 736, 368, 28032, 21688, -16688, 0, 0, -17792, 22528, 21248, -32768, -32768,
    4960};
static const int32_t STUDIO_A[NREG] = {204, 148, 3984, 3180, 3728, 2748, 3528, 2456, 3184, 2420, 2416, 1592, 2236,
    1236, 1864, 732, 1596, 724, 720, 512, 304, 152, 28912, 20392, -17184, 17424, -16144, -25600, 21120, 20160,
    -32768, -32768, 4000};
static const int16_t FIR[39] = {-1, 0, 2, 0, -10, 0, 35, 0, -103, 0, 266, 0, -616, 0, 1332, 0, -2960, 0, 10246,
    16384, 10246, 0, -2960, 0, 1332, 0, -616, 0, 266, 0, -103, 0, 35, 0, -10, 0, 2, 0, -1};

static const int32_t *preset;
static int16_t work[8192];
static int32_t downBuf[2][128], upBuf[2][128];
static unsigned bufPos, cycles;

static int32_t clamp16(int32_t x) { return x < -32768 ? -32768 : x > 32767 ? 32767 : x; }
static int32_t MUL(int32_t a, int32_t b) { return (int32_t)(((int64_t)a * b) >> 15); }
#define W(off) work[(((cycles >> 1) + (uint32_t)(int32_t)(off)) % (uint32_t)preset[WORK_SIZE])]

/* one 48 kHz stereo sample in, one out (before the return level) */
static void reverb_step(int32_t inL, int32_t inR, int32_t *outL, int32_t *outR)
{
    const int32_t *P = preset;
    int Rs = cycles & 1;
    downBuf[0][bufPos] = downBuf[0][bufPos | 64] = clamp16(inL);
    downBuf[1][bufPos] = downBuf[1][bufPos | 64] = clamp16(inR);
    int32_t ss = P[Rs ? SAME_R_SRC : SAME_L_SRC], sd = P[Rs ? SAME_R_DST : SAME_L_DST];
    int32_t ds = P[Rs ? DIFF_L_SRC : DIFF_R_SRC], dd = P[Rs ? DIFF_R_DST : DIFF_L_DST];
    int64_t acc = 0;
    unsigned i0 = (bufPos - 39) & 63;
    for (int t = 0; t < 39; t++) acc += (int64_t)downBuf[Rs][i0 + t] * FIR[t];
    int32_t in = MUL(P[Rs ? IN_COEF_R : IN_COEF_L], clamp16((int32_t)(acc >> 15)));
    int32_t sp = W(sd - 1), dp = W(dd - 1);
    int32_t same = MUL(P[IIR_VOL], in + MUL(P[WALL_VOL], W(ss)) - sp) + sp;
    int32_t diff = MUL(P[IIR_VOL], in + MUL(P[WALL_VOL], W(ds)) - dp) + dp;
    int32_t out = MUL(P[COMB1_VOL], W(P[Rs ? COMB1_R_SRC : COMB1_L_SRC])) + MUL(P[COMB2_VOL], W(P[Rs ? COMB2_R_SRC : COMB2_L_SRC]))
                + MUL(P[COMB3_VOL], W(P[Rs ? COMB3_R_SRC : COMB3_L_SRC])) + MUL(P[COMB4_VOL], W(P[Rs ? COMB4_R_SRC : COMB4_L_SRC]));
    int32_t a1d = P[Rs ? APF1_R_DST : APF1_L_DST], a2d = P[Rs ? APF2_R_DST : APF2_L_DST];
    int32_t a1s = W(a1d - P[APF1_SIZE]);
    int32_t apf1 = out - MUL(P[APF1_VOL], a1s);
    out = a1s + MUL(P[APF1_VOL], apf1);
    int32_t a2s = W(a2d - P[APF2_SIZE]);
    int32_t apf2 = out - MUL(P[APF2_VOL], a2s);
    out = a2s + MUL(P[APF2_VOL], apf2);
    W(sd) = (int16_t)clamp16(same); W(dd) = (int16_t)clamp16(diff);
    W(a1d) = (int16_t)clamp16(apf1); W(a2d) = (int16_t)clamp16(apf2);
    out = clamp16(out);
    upBuf[Rs][bufPos] = upBuf[Rs][bufPos | 64] = out;
    upBuf[!Rs][bufPos] = upBuf[!Rs][bufPos | 64] = 0;
    bufPos = (bufPos + 1) & 63;
    i0 = (bufPos - 39) & 63;
    int64_t l = 0, r = 0;
    for (int t = 0; t < 39; t++) {
        int32_t c = FIR[t] * 2; if (c > 32767) c = 32767;
        l += (int64_t)upBuf[0][i0 + t] * c; r += (int64_t)upBuf[1][i0 + t] * c;
    }
    *outL = clamp16((int32_t)(l >> 15)); *outR = clamp16((int32_t)(r >> 15));
    cycles++;
}

/* ---------- DirectSound plumbing ---------- */
typedef struct { uint16_t tag, ch; uint32_t rate, bps; uint16_t align, bits, cb; } WFX;
typedef struct { DWORD size, flags, bytes, res; WFX *fmt; uint8_t guid[16]; } DSBD;
typedef HRESULT(WINAPI *CreateFn)(void *, const DSBD *, void **, void *);
typedef HRESULT(WINAPI *DupFn)(void *, void *, void **);
typedef unsigned long(WINAPI *RelFn)(void *);
typedef HRESULT(WINAPI *VolFn)(void *, long);  /* SetVolume and SetPan */
#define VT(o) (*(void ***)(o))
#define CALL(o, i, T) ((T)VT(o)[i])

static CreateFn realCreate;
static DupFn realDup;
static RelFn realRelease, realDevRelease;
static VolFn realSetVolume, realSetPan;
typedef HRESULT(WINAPI *PlayFn)(void *, DWORD, DWORD, DWORD);
static PlayFn realPlay;
static void *dsound, *outBuf;
static volatile int shutting;            /* set when the game releases its device: mixer stops for good */
static uint8_t cs[64];                     /* CRITICAL_SECTION storage */
static int enabled = 1, gainPct = 100, seqLaw = 1, panLaw = 1;

#define MAXBUF 128
typedef struct { void *b; const int16_t *data; uint32_t frames, ch; double pos; int seen, slot;
                 /* loop streaming (slots with a PS2 intro) */
                 int16_t *orig; uint32_t loopStart, lastPlay, ch2, played, writ; int active; } Track;
static Track tracks[MAXBUF];
static int ntracks;

static unsigned long WINAPI hook_release(void *b);
static void patch(void **slot, void *fn);
static int from_sound_code(void *ret) { uintptr_t a = (uintptr_t)ret; return a >= 0x4ED000u && a < 0x4EF200u; }

/* PS2 sequences (tmid) square the game level (LIBSMF2 curve 2, x*x >> 7): 40*log10(level/127) instead of the PC's
   ~20*log10 table (0x6B79B8). Doubling the attenuation in dB gives that law (within ~0.3 dB down to level 16).
   Slots: the 18 tmid slots and the radio (11052's channels, 355-358). */
static int sequence_slot(int s)
{
    static const short S[] = {33, 60, 84, 160, 231, 232, 233, 242, 243, 246, 251, 263, 267, 281, 282, 285, 340, 350,
                              355, 356, 357, 358};
    for (unsigned i = 0; i < sizeof S / sizeof S[0]; i++) if (S[i] == s) return 1;
    return 0;
}

/* The slot loader (sh3.exe 0x4EE440) keeps the slot number in ESI around its CreateSoundBuffer call (0x4EE542);
   the stub saves ESI before the C hook runs. */
uint32_t g_esi;
HRESULT WINAPI hook_create(void *ds, const void *d, void **out, void *unk);
#ifndef PS2REVERB_TEST                       /* native unit tests build without the 32-bit stub */
__asm__(".globl _create_stub\n_create_stub:\n movl %esi, _g_esi\n jmp _hook_create@16\n");
extern char create_stub[];
#else
#define create_stub hook_create
#endif

/* ---------- PS2 loop intros ----------
   SH3PS2Loops.txt (written by bake.py --keep-intros): slot, first frame of the loop. Those WAVs hold intro + loop;
   DirectSound would repeat the whole buffer, so once the first pass has played, a 5 ms thread keeps writing the
   loop (from an untouched copy of the data) ahead of the play cursor; Play() restores the intro. */
#define MAXLOOPS 64
static int loopSlot[MAXLOOPS], nloops;
static uint32_t loopFrame[MAXLOOPS];
static uint32_t loop_start_of(int slot) { for (int i = 0; i < nloops; i++) if (loopSlot[i] == slot) return loopFrame[i]; return 0; }
static void read_loops(void)
{
    static char buf[4096];
    char file[320]; DWORD got = 0;
    path_in_dir(file, "SH3PS2Loops.txt");
    HANDLE h = CreateFileA(file, 0x80000000u, 1, 0, 3, 0x80, 0);
    if (h == INVALID_HANDLE) return;
    ReadFile(h, buf, sizeof buf - 1, &got, 0);
    CloseHandle(h);
    buf[got] = 0;
    for (char *p = buf; *p && nloops < MAXLOOPS;) {
        if (*p == '#') { while (*p && *p != '\n') p++; continue; }
        long a = 0, b = 0; int na = 0, nb = 0;
        while (*p == ' ' || *p == '\r' || *p == '\n' || *p == '\t') p++;
        while (*p >= '0' && *p <= '9') { a = a * 10 + (*p++ - '0'); na++; }
        while (*p == ' ' || *p == '\t') p++;
        while (*p >= '0' && *p <= '9') { b = b * 10 + (*p++ - '0'); nb++; }
        while (*p && *p != '\n') p++;
        if (na && nb) { loopSlot[nloops] = (int)a; loopFrame[nloops] = (uint32_t)b; nloops++; }
    }
}

static HRESULT WINAPI hook_setvol(void *b, long vol);
static HRESULT WINAPI hook_setpan(void *b, long pan);
static HRESULT WINAPI hook_play(void *b, DWORD r1, DWORD r2, DWORD flags);
static int sequence_slot(int s);
static void track(void *b, int slot)
{
    EnterCriticalSection(cs);
    if (ntracks < MAXBUF) {
        CALL(b, 1, unsigned long(WINAPI *)(void *))(b);          /* AddRef: our reference */
        Track *t = &tracks[ntracks++];
        t->b = b; t->data = 0; t->frames = 0; t->ch = 0; t->pos = 0; t->seen = 0; t->slot = slot;
        t->orig = 0; t->loopStart = loop_start_of(slot); t->active = 0;
        static int logged;
        if (sequence_slot(slot) && logged < 40) { logged++; rsayd("volume: PS2 sequence law for slot ", slot); }
        if (!realRelease) {                                     /* buffer vtable known now: hook Release, SetVolume */
            void **vt = VT(b);
            realRelease = (RelFn)vt[2];
            patch(&vt[2], (void *)hook_release);
            realSetVolume = (VolFn)vt[15];
            if (seqLaw) patch(&vt[15], (void *)hook_setvol);
            realSetPan = (VolFn)vt[16];
            if (panLaw) patch(&vt[16], (void *)hook_setpan);
            realPlay = (PlayFn)vt[12];
            if (nloops) patch(&vt[12], (void *)hook_play);
        }
    }
    LeaveCriticalSection(cs);
}

HRESULT WINAPI hook_create(void *ds, const void *dv, void **out, void *unk)
{
    const DSBD *d = (const DSBD *)dv;
    void *ret = __builtin_return_address(0);
    int slot = (uintptr_t)ret == 0x4EE545u ? (int)g_esi : -1;
    HRESULT hr = realCreate(ds, d, out, unk);
    if (hr >= 0 && out && *out && from_sound_code(ret) && !(d->flags & 1)) track(*out, slot);
    return hr;
}

/* PS2 pan law (SD_CALL play 0xA58): one side at full level, the other linear: p < 64 -> R = vol*p/64,
   p > 64 -> L = vol*(127-p)/64. The PC passes p (centre 64) through pan = (p-64)*10000/64 (DirectSound 1/100 dB,
   0x4EE620 and the radio code), i.e. p 32 = -50 dB on the far side where the PS2 gives -6 dB. The hook recovers p
   and substitutes the PS2 attenuation (doubled for sequence slots: PS2 squares their levels). */
static HRESULT WINAPI hook_setpan(void *b, long pan)
{
    int seq = 0, tracked = 0;
    EnterCriticalSection(cs);
    for (int i = 0; i < ntracks; i++) if (tracks[i].b == b) { tracked = 1; seq = sequence_slot(tracks[i].slot); break; }
    LeaveCriticalSection(cs);
    if (tracked) {
        long p = 64 + (pan * 64 + (pan >= 0 ? 5000 : -5000)) / 10000;
        if (p < 0) p = 0;
        if (p > 127) p = 127;
        float g = p < 64 ? p / 64.0f : p > 64 ? (127 - p) / 64.0f : 1.0f;
        long db = g <= 0 ? -10000 : (long)(2000.0f * 0.30103f * log2f_(g) * (seq ? 2 : 1));
        if (db < -10000) db = -10000;
        pan = p < 64 ? db : -db;                /* negative attenuates the right side */
    }
    return realSetPan(b, pan);
}

static HRESULT WINAPI hook_setvol(void *b, long vol)
{
    int seq = 0;
    EnterCriticalSection(cs);
    for (int i = 0; i < ntracks; i++) if (tracks[i].b == b) { seq = sequence_slot(tracks[i].slot); break; }
    LeaveCriticalSection(cs);
    if (seq) { vol *= 2; if (vol < -10000) vol = -10000; }
    return realSetVolume(b, vol);
}

static HRESULT WINAPI hook_dup(void *ds, void *src, void **out)
{
    void *ret = __builtin_return_address(0);
    HRESULT hr = realDup(ds, src, out);
    if (hr >= 0 && out && *out && from_sound_code(ret)) track(*out, -1);
    return hr;
}

static unsigned long WINAPI hook_release(void *b)
{
    EnterCriticalSection(cs);
    unsigned long r = realRelease(b);
    if (r == 1)
        for (int i = 0; i < ntracks; i++)
            if (tracks[i].b == b) {                               /* the game let go: drop our reference too */
                tracks[i].orig = 0;                               /* (copy leaks a few KB-MB per buffer: rare) */
                tracks[i] = tracks[--ntracks];
                r = realRelease(b);
                break;
            }
    LeaveCriticalSection(cs);
    return r;
}

static void patch(void **slot, void *fn)
{
    DWORD old;
    VirtualProtect(slot, 4, 0x40, &old);
    *slot = fn;
    VirtualProtect(slot, 4, old, &old);
}

typedef HRESULT(WINAPI *LockFn)(void *, DWORD, DWORD, void **, DWORD *, void **, DWORD *, DWORD);
typedef HRESULT(WINAPI *UnlockFn)(void *, void *, DWORD, void *, DWORD);

/* buffer data pointer, format and (for loop slots) an untouched copy; called under the lock */
static int ensure_data(Track *t)
{
    if (t->data) return 1;
    void *b = t->b;
    WFX f; DWORD got = 0;
    CALL(b, 5, HRESULT(WINAPI *)(void *, WFX *, DWORD, DWORD *))(b, &f, sizeof f, &got);
    if (f.bits != 16 || (f.ch != 1 && f.ch != 2)) return 0;
    void *p1, *p2; DWORD n1, n2;
    if (CALL(b, 11, LockFn)(b, 0, 0, &p1, &n1, &p2, &n2, 2) < 0) return 0;
    CALL(b, 19, UnlockFn)(b, p1, n1, p2, n2);
    t->data = (const int16_t *)p1; t->ch = f.ch; t->frames = n1 / (2 * f.ch);
    if (!t->frames) { t->data = 0; return 0; }
    if (t->loopStart && t->loopStart < t->frames && !t->orig) {
        t->orig = VirtualAlloc(0, n1, 0x3000, 0x04);
        if (t->orig) { const uint8_t *s = p1; uint8_t *d = (uint8_t *)t->orig; for (DWORD i = 0; i < n1; i++) d[i] = s[i]; }
    }
    return 1;
}

static void restore_intro(Track *t)
{
    if (!t->orig) return;
    void *p1, *p2; DWORD n1, n2;
    if (CALL(t->b, 11, LockFn)(t->b, 0, 0, &p1, &n1, &p2, &n2, 2) < 0) return;
    const uint8_t *s = (const uint8_t *)t->orig; uint8_t *d = p1;
    for (DWORD i = 0; i < n1; i++) d[i] = s[i];
    CALL(t->b, 19, UnlockFn)(t->b, p1, n1, p2, n2);
}

static HRESULT WINAPI hook_play(void *b, DWORD r1, DWORD r2, DWORD flags)
{
    EnterCriticalSection(cs);
    for (int i = 0; i < ntracks; i++) {
        Track *t = &tracks[i];
        if (t->b != b || !t->loopStart) continue;
        if (ensure_data(t) && t->orig) {
            restore_intro(t);
            DWORD play = 0, wr = 0;
            CALL(b, 4, HRESULT(WINAPI *)(void *, DWORD *, DWORD *))(b, &play, &wr);
            t->lastPlay = play / (2 * t->ch);
            t->played = t->lastPlay; t->writ = t->frames; t->active = (flags & 1) != 0;
        }
        break;
    }
    LeaveCriticalSection(cs);
    return realPlay(b, r1, r2, flags);
}

/* keep the loop going: write stream frames [writ, played + ahead) into the ring (frames >= buffer length only) */
static void stream_loops(void)
{
    for (int i = 0; i < ntracks; i++) {
        Track *t = &tracks[i];
        if (!t->active || !t->orig) continue;
        void *b = t->b;
        DWORD status = 0, play = 0, wr = 0;
        CALL(b, 9, HRESULT(WINAPI *)(void *, DWORD *))(b, &status);
        if (!(status & 1)) { t->active = 0; restore_intro(t); continue; }
        CALL(b, 4, HRESULT(WINAPI *)(void *, DWORD *, DWORD *))(b, &play, &wr);
        uint32_t L = t->frames, pf = play / (2 * t->ch), ls = t->loopStart, body = L - ls;
        t->played += (pf + L - t->lastPlay) % L;
        t->lastPlay = pf;
        /* Write frame k as soon as frame k - L (same ring slot) has played: a lead of almost a whole buffer, far more
           than DirectSound's read-ahead of the play cursor (Wine mixes tens of ms ahead). Guard = L/8. */
        uint32_t target = t->played + L - (L / 8 + 64);
        if (t->writ < t->played) t->writ = t->played;                    /* fell behind: catch up */
        if ((int32_t)(target - t->writ) <= 0 || target < L) continue;
        if (t->writ < L) t->writ = L;
        uint32_t n = (uint32_t)(target - t->writ);
        if (n > L) n = L;
        uint32_t r0 = (uint32_t)(t->writ % L), bpf = 2 * t->ch;
        void *p1, *p2; DWORD n1, n2;
        if (CALL(b, 11, LockFn)(b, r0 * bpf, n * bpf, &p1, &n1, &p2, &n2, 0) < 0) continue;
        uint32_t k = t->writ;
        for (int part = 0; part < 2; part++) {
            int16_t *d = (int16_t *)(part ? p2 : p1);
            DWORD nf = (part ? n2 : n1) / bpf;
            for (DWORD j = 0; j < nf; j++, k++) {
                uint32_t src = ls + (uint32_t)((k - ls) % body);
                for (uint32_t c = 0; c < t->ch; c++) d[j * t->ch + c] = t->orig[src * t->ch + c];
            }
        }
        CALL(b, 19, UnlockFn)(b, p1, n1, p2, n2);
        t->writ = k;
    }
}

static DWORD WINAPI loop_thread(void *unused)
{
    (void)unused;
    for (;;) {
        Sleep(5);
        if (shutting) return 0;
        EnterCriticalSection(cs);
        if (!shutting) stream_loops();
        LeaveCriticalSection(cs);
    }
}

/* ---------- mixer ---------- */
#define OUT_FRAMES 12000                    /* 0.25 s ring at 48 kHz */
#define AHEAD 1200                          /* write 25 ms ahead of the play cursor */
static int32_t sendL[4096], sendR[4096];
static int16_t outPcm[4096 * 2];
static uint32_t written;                    /* frames written into the ring (mod OUT_FRAMES) */
static int evol;                            /* PS2 return level 0..0x7FFF */

static void poll_stage(void)
{
    uint32_t type = *(volatile uint32_t *)0xBBAF88u, depth = *(volatile uint32_t *)0xBBB514u;
    const int32_t *p = type == 0xC1C80000u ? ROOM : type == 0xC1700000u ? STUDIO_A : 0;
    int e = depth == 0x44160000u ? 10 : depth == 0x44340000u ? 12 : depth == 0x44E10000u ? 30 : depth == 0x453B8000u ? 50 : 0;
    e = (e << 8) * gainPct / 100;
    if (p != preset || e != evol) {
        if (p != preset) { for (int i = 0; i < 8192; i++) work[i] = 0; }
        preset = p; evol = e;
        rsayd(p == ROOM ? "reverb: Room, EVOL " : p == STUDIO_A ? "reverb: Studio A, EVOL " : "reverb: off, EVOL ", e);
    }
}

static void mix_sources(int n)
{
    for (int k = 0; k < n; k++) sendL[k] = sendR[k] = 0;
    for (int i = 0; i < ntracks; i++) {
        Track *t = &tracks[i];
        void *b = t->b;
        DWORD status = 0;
        CALL(b, 9, HRESULT(WINAPI *)(void *, DWORD *))(b, &status);
        if (!(status & 1)) { t->seen = 0; continue; }
        if (!ensure_data(t)) continue;
        DWORD play = 0, wr = 0, freq = 0; long vol = 0, pan = 0;
        CALL(b, 4, HRESULT(WINAPI *)(void *, DWORD *, DWORD *))(b, &play, &wr);
        CALL(b, 8, HRESULT(WINAPI *)(void *, DWORD *))(b, &freq);
        CALL(b, 6, HRESULT(WINAPI *)(void *, long *))(b, &vol);
        CALL(b, 7, HRESULT(WINAPI *)(void *, long *))(b, &pan);
        if (!freq) continue;
        double step = (double)freq / 48000.0;
        double expect = (double)(play / (2 * t->ch)) + AHEAD * step;
        int loop = (status & 4) != 0;
        if (loop) while (expect >= t->frames) expect -= t->frames;
        double d = t->pos - expect;
        if (!t->seen || d > 0.03 * freq || d < -0.03 * freq) t->pos = expect;   /* (re)sync */
        t->seen = 1;
        float g = db100_to_gain(vol);
        float gl = g * db100_to_gain(pan > 0 ? -pan : 0), gr = g * db100_to_gain(pan < 0 ? pan : 0);
        double p = t->pos;
        for (int k = 0; k < n; k++) {
            if (p >= t->frames) { if (!loop) break; p -= t->frames; }
            uint32_t j = (uint32_t)p; float fr = (float)(p - j);
            uint32_t j2 = j + 1 < t->frames ? j + 1 : (loop ? 0 : j);
            float l, r;
            if (t->ch == 1) { l = r = t->data[j] + (t->data[j2] - t->data[j]) * fr; }
            else { l = t->data[2 * j] + (t->data[2 * j2] - t->data[2 * j]) * fr;
                   r = t->data[2 * j + 1] + (t->data[2 * j2 + 1] - t->data[2 * j + 1]) * fr; }
            sendL[k] += (int32_t)(l * gl); sendR[k] += (int32_t)(r * gr);
            p += step;
        }
        t->pos = p;
    }
}

static DWORD WINAPI mixer(void *unused)
{
    (void)unused;
    while (!outBuf) Sleep(50);
    for (;;) {
        Sleep(5);
        DWORD play = 0, wr = 0;
        if (shutting) return 0;
        EnterCriticalSection(cs);
        int bad = shutting || CALL(outBuf, 4, HRESULT(WINAPI *)(void *, DWORD *, DWORD *))(outBuf, &play, &wr) < 0;
        LeaveCriticalSection(cs);
        if (bad) continue;
        uint32_t pf = play / 4, target = (pf + AHEAD) % OUT_FRAMES;
        int n = (int)((target + OUT_FRAMES - written) % OUT_FRAMES);
        if (n <= 0) continue;
        if (n > 4096) { written = (target + OUT_FRAMES - 960) % OUT_FRAMES; n = 960; }   /* fell behind: resync */
        poll_stage();
        EnterCriticalSection(cs);
        if (shutting) { LeaveCriticalSection(cs); return 0; }
        mix_sources(n);
        for (int k = 0; k < n; k++) {
            int32_t l = 0, r = 0;
            if (preset) {
                reverb_step(sendL[k], sendR[k], &l, &r);
                l = (int32_t)(((int64_t)l * evol) >> 15); r = (int32_t)(((int64_t)r * evol) >> 15);
            }
            outPcm[2 * k] = (int16_t)clamp16(l); outPcm[2 * k + 1] = (int16_t)clamp16(r);
        }
        void *p1, *p2; DWORD n1, n2;
        if (!shutting && CALL(outBuf, 11, HRESULT(WINAPI *)(void *, DWORD, DWORD, void **, DWORD *, void **, DWORD *, DWORD))
                (outBuf, written * 4, n * 4, &p1, &n1, &p2, &n2, 0) >= 0) {
            const uint8_t *s = (const uint8_t *)outPcm;
            for (DWORD i = 0; i < n1; i++) ((uint8_t *)p1)[i] = s[i];
            for (DWORD i = 0; i < n2; i++) ((uint8_t *)p2)[i] = s[n1 + i];
            CALL(outBuf, 19, HRESULT(WINAPI *)(void *, void *, DWORD, void *, DWORD))(outBuf, p1, n1, p2, n2);
        }
        written = (written + n) % OUT_FRAMES;
        LeaveCriticalSection(cs);
    }
    return 0;
}

static void start_output(void *ds)
{
    WFX f = {1, 2, 48000, 48000 * 4, 4, 16, 0};
    DSBD d = {sizeof(DSBD), 0x10000u | 0x8000u | 0x80u, OUT_FRAMES * 4, 0, &f, {0}};
    void *b = 0;
    if (shutting) return;
    if (realCreate(ds, &d, &b, 0) < 0 || !b) { rsay("reverb: could not create the output buffer\r\n"); return; }
    CALL(b, 12, HRESULT(WINAPI *)(void *, DWORD, DWORD, DWORD))(b, 0, 0, 1);      /* Play, looping */
    outBuf = b;
    rsay("reverb: output buffer playing\r\n");
}

/* The game releasing its device (quitting): stop the mixer and drop our buffers first, under the lock. */
static unsigned long WINAPI hook_dev_release(void *ds)
{
    if (ds == dsound && !shutting) {
        EnterCriticalSection(cs);
        shutting = 1;
        if (outBuf) {
            CALL(outBuf, 18, HRESULT(WINAPI *)(void *))(outBuf);                /* Stop */
            (realRelease ? realRelease : CALL(outBuf, 2, RelFn))(outBuf);
            outBuf = 0;
        }
        for (int i = 0; i < ntracks; i++) (realRelease ? realRelease : CALL(tracks[i].b, 2, RelFn))(tracks[i].b);
        ntracks = 0;
        LeaveCriticalSection(cs);
        rsay("reverb: device released by the game, reverb stopped\r\n");
    }
    return realDevRelease(ds);
}

/* DirectSoundCreate8 export: create the real device, then hook it (first device = the game's sound layer). */
HRESULT WINAPI ds_create8(const void *guid, void **out, void *unk)
{
    HRESULT hr = ((HRESULT(WINAPI *)(const void *, void **, void *))real[11])(guid, out, unk);
    if (hr < 0 || !out || !*out || dsound || (!enabled && !seqLaw && !panLaw && !nloops)) return hr;
    dsound = *out;
    void **vt = VT(dsound);
    realCreate = (CreateFn)vt[3];
    realDup = (DupFn)vt[5];
    patch(&vt[3], (void *)create_stub);
    patch(&vt[5], (void *)hook_dup);
    realDevRelease = (RelFn)vt[2];
    patch(&vt[2], (void *)hook_dev_release);
    rsay("reverb: DirectSound device hooked\r\n");
    return hr;
}

/* Start the output once the game's sound layer has created its first buffer (cooperative level set by then). */
static DWORD WINAPI starter(void *unused)
{
    (void)unused;
    for (;;) {
        Sleep(100);
        EnterCriticalSection(cs);
        void *b = ntracks ? tracks[0].b : 0;
        LeaveCriticalSection(cs);
        if (b && dsound) {
            start_output(dsound);
            return 0;
        }
    }
}

/* ---------- sh3.exe changes, applied in memory (the file on disk stays original) ----------
   Same bytes and checks as sh3_audio_install.py --creature-pitch / --sound-buffer. Runs from DllMain: sh3.exe
   imports dsound.dll statically, so this happens before any game code. A site that does not hold the expected
   original bytes (another mod changed it, or another exe version) is left alone and logged. */
static int bytes_equal(const uint8_t *a, const uint8_t *b, int n) { for (int i = 0; i < n; i++) if (a[i] != b[i]) return 0; return 1; }
static void write_code(uint8_t *at, const uint8_t *v, int n)
{
    DWORD old;
    VirtualProtect(at, n, 0x40, &old);
    for (int i = 0; i < n; i++) at[i] = v[i];
    VirtualProtect(at, n, old, &old);
    FlushInstructionCache(GetCurrentProcess(), at, n);
}
static void exe_patches(const char *ini)
{
    /* creature pitch: rand() & 0x7F -> & 0x3F (PS2 range +0..127/128 semitone), sh3.exe 0x4EE675 */
    static const uint8_t pitchCheck[] = {0x81,0xfd,0xe1,0,0,0,0xc7,0x44,0x24,0x10,0,0,0,0,0x89,0x7c,0x24,0x18,0x7c,0x25,
                                         0x81,0xfd,0x62,0x01,0,0,0x7f,0x1d};
    static const uint8_t pitchSite[] = {0x25,0x7f,0,0,0x80,0x79,0x05,0x48,0x83,0xc8,0x80,0x40};
    if (GetPrivateProfileIntA("Patches", "CreaturePitch", 1, ini)) {
        uint8_t *c = (uint8_t *)0x4EE653u, *p = (uint8_t *)0x4EE674u;
        if (bytes_equal(c, pitchCheck, sizeof pitchCheck) && bytes_equal(p, pitchSite, sizeof pitchSite)) {
            static const uint8_t v = 0x3F;
            write_code(p + 1, &v, 1);
            rsay("patch: creature pitch range +0..6.2 % (PS2)\r\n");
        } else if (bytes_equal(c, pitchCheck, sizeof pitchCheck) && p[1] == 0x3F)
            rsay("patch: creature pitch already applied in sh3.exe\r\n");
        else
            rsay("patch: creature pitch site not as expected; skipped\r\n");
    }
    /* sound buffer: push 0xEE83F; ...; mov ecx,0x3BA00 -> 8 MB (sh3.exe 0x4EEF2F, allocation at start-up) */
    static const uint8_t bufSite[] = {0x68,0x3f,0xe8,0x0e,0x00,0xe8,0x62,0x40,0x17,0x00,0x8d,0x78,0x3f,0x83,0xe7,0xc0,
                                      0xa3,0x10,0xb5,0xbb,0x00,0x89,0x3d,0xc8,0xaf,0xbb,0x00,0xb9,0x00,0xba,0x03,0x00};
    if (GetPrivateProfileIntA("Patches", "SoundBuffer", 1, ini)) {
        uint8_t *b = (uint8_t *)0x4EEF2Fu;
        if (bytes_equal(b, bufSite, sizeof bufSite)) {
            uint32_t size = 0x800000u + 0x3F, fill = 0x800000u / 4;
            write_code(b + 1, (const uint8_t *)&size, 4);
            write_code(b + 28, (const uint8_t *)&fill, 4);
            rsay("patch: sd.afs sound buffer 8 MB\r\n");
        } else if (*(uint32_t *)(b + 1) == 0x800000u + 0x3F)
            rsay("patch: sound buffer already applied in sh3.exe\r\n");
        else
            rsay("patch: sound buffer site not as expected; skipped (long WAVs over 0xEE800 bytes will crash)\r\n");
    }
}

void reverb_init(void)
{
    char file[320];
    /* Settings: SH3Restored.ini [Audio] Enable=1 turns PS2 audio on. Installs from 1.0.0 have no [Audio] key and keep
       their settings in SH3PS2Audio.ini, whose presence meant "on". Without either, the sound is left alone. */
    path_in_dir(file, "SH3Restored.ini");
    int on = (int)GetPrivateProfileIntA("Audio", "Enable", -1, file);
    if (on < 0) {
        path_in_dir(file, "SH3PS2Audio.ini");
        HANDLE probe = CreateFileA(file, 0x80000000u, 1, 0, 3, 0x80, 0);
        on = probe != INVALID_HANDLE;
        if (on) CloseHandle(probe);
    }
    if (!on) {
        enabled = seqLaw = panLaw = 0;
        return;
    }
    enabled = GetPrivateProfileIntA("Reverb", "Enable", 1, file) != 0;
    gainPct = (int)GetPrivateProfileIntA("Reverb", "Gain", 100, file);
    seqLaw = GetPrivateProfileIntA("Volume", "SequenceLaw", 1, file) != 0;
    panLaw = GetPrivateProfileIntA("Volume", "PanLaw", 1, file) != 0;
    char logname[320];
    path_in_dir(logname, "SH3PS2Reverb.log");
    if (log_enabled())
        rlog = CreateFileA(logname, 0x40000000u, 1, 0, 2, 0x80, 0);
    exe_patches(file);
    InitializeCriticalSection(cs);
    read_loops();
    rsayd("loops: PS2 intro slots ", nloops);
    if (nloops) CreateThread(0, 0, loop_thread, 0, 0, 0);
    rsay(seqLaw ? "volume: PS2 sequence law on\r\n" : "volume: PS2 sequence law off\r\n");
    rsay(panLaw ? "volume: PS2 pan law on\r\n" : "volume: PS2 pan law off\r\n");
    if (!enabled) { rsay("reverb: disabled in the settings\r\n"); return; }
    CreateThread(0, 0, starter, 0, 0, 0);
    CreateThread(0, 0, mixer, 0, 0, 0);
    rsayd("reverb: enabled, gain % ", gainPct);
}
