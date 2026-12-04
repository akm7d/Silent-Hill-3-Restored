/*
 * SH3 Wide Pictures: shows listed full-screen pictures at 16:9 while the rest of the 2D stays in Steam006's 4:3 box.
 *
 * Loads as a dsound.dll proxy (sh3.exe imports DirectSoundCreate8 from it); every dsound export forwards to the
 * system dsound.dll. On load it hooks the game's 2D sprite routine (sh3.exe 1.0.0.1, VA 0x4DC770). A sprite that
 * uses the texture of a listed picture has its X coordinates scaled by 4/3 around the screen centre, so a picture
 * laid out in the 4:3 box fills a 16:9 screen. The listed pictures must be replaced (Steam006 ReplaceFiles) by
 * textures authored for that widening.
 *
 * Most pictures are loaded into the picture slots below. Some (brf3_omt/brf3_ura, the bathtub in the office-building
 * Otherworld transition; cc00_mtl, tpe1_*) are stage-object resources: the stage loader reads them through the file
 * table at 0x710C90 into its own buffers. So the plugin also hooks the game's file loader (VA 0x5FF280,
 * load(path, 0, buffer)) and remembers which buffers hold a listed picture.
 *
 * Game structures used (sh3.exe 1.0.0.1):
 *   0x6D0A48  char *picturePath[]     picture id -> "data/pic/xx/name.tex"
 *   0xBB30D4  int   slotPicture[5]    picture id loaded in each picture slot
 *   0xBB30E8  char *slotBuffer[5]     loaded picture file; its texture header follows
 *   sprite+0x00 texture pointer, +0x0C..+0x1A corner coordinates (1/16 px, centre 0), +0x42 flags
 */
#include <stdint.h>

typedef void *HANDLE, *HMODULE, *FARPROC;
typedef unsigned long DWORD;
typedef int BOOL;
#define WINAPI __stdcall
__declspec(dllimport) HMODULE WINAPI LoadLibraryA(const char *);
__declspec(dllimport) FARPROC WINAPI GetProcAddress(HMODULE, const char *);
__declspec(dllimport) unsigned WINAPI GetSystemDirectoryA(char *, unsigned);
__declspec(dllimport) DWORD WINAPI GetModuleFileNameA(HMODULE, char *, DWORD);
__declspec(dllimport) BOOL WINAPI VirtualProtect(void *, uintptr_t, DWORD, DWORD *);
__declspec(dllimport) void *WINAPI VirtualAlloc(void *, uintptr_t, DWORD, DWORD);
__declspec(dllimport) HANDLE WINAPI CreateFileA(const char *, DWORD, DWORD, void *, DWORD, DWORD, HANDLE);
__declspec(dllimport) BOOL WINAPI ReadFile(HANDLE, void *, DWORD, DWORD *, void *);
__declspec(dllimport) BOOL WINAPI WriteFile(HANDLE, const void *, DWORD, DWORD *, void *);
__declspec(dllimport) BOOL WINAPI CloseHandle(HANDLE);
__declspec(dllimport) DWORD WINAPI GetPrivateProfileIntA(const char *, const char *, int, const char *);
__declspec(dllimport) BOOL WINAPI FlushInstructionCache(HANDLE, const void *, uintptr_t);
__declspec(dllimport) HANDLE WINAPI GetCurrentProcess(void);
__declspec(dllimport) DWORD WINAPI GetTickCount(void);
#define INVALID_HANDLE ((HANDLE)(intptr_t)-1)

/* ---------- dsound forwarding ---------- */
FARPROC real[13];
static const char *const names[13] = {0, "DirectSoundCreate", "DirectSoundEnumerateA", "DirectSoundEnumerateW",
    "DllCanUnloadNow", "DllGetClassObject", "DirectSoundCaptureCreate", "DirectSoundCaptureEnumerateA",
    "DirectSoundCaptureEnumerateW", "GetDeviceID", "DirectSoundFullDuplexCreate", "DirectSoundCreate8",
    "DirectSoundCaptureCreate8"};

static void load_real(void)
{
    char path[300];
    unsigned n = GetSystemDirectoryA(path, 260);
    const char *tail = "\\dsound.dll";
    for (int i = 0; tail[i]; i++) path[n++] = tail[i];
    path[n] = 0;
    HMODULE m = LoadLibraryA(path);
    for (int i = 1; i < 13; i++) real[i] = m ? GetProcAddress(m, names[i]) : 0;
}

/* Each export jumps to the system function with the caller's stack untouched. */
#define FORWARD(i) __asm__(".globl _Fwd" #i "\n_Fwd" #i ": jmp *_real+" #i "*4\n");
FORWARD(1) FORWARD(2) FORWARD(3) FORWARD(4) FORWARD(5) FORWARD(6)
FORWARD(7) FORWARD(8) FORWARD(9) FORWARD(10) FORWARD(12)   /* 11 (DirectSoundCreate8): ps2reverb.c */

void reverb_init(void);

/* ---------- log ---------- */
static char dir[300];
static HANDLE logFile = INVALID_HANDLE;

static void say(const char *s)
{
    DWORD w, n = 0;
    while (s[n]) n++;
    if (logFile != INVALID_HANDLE) WriteFile(logFile, s, n, &w, 0);
}

static void sayx(const char *label, uint32_t v)
{
    char b[12];
    say(label);
    for (int i = 0; i < 8; i++) b[i] = "0123456789ABCDEF"[(v >> (28 - 4 * i)) & 15];
    b[8] = '\r'; b[9] = '\n'; b[10] = 0;
    say(b);
}

void path_in_dir(char *out, const char *file)
{
    int n = 0, i = 0;
    while (dir[i]) out[n++] = dir[i++];
    for (i = 0; file[i]; i++) out[n++] = file[i];
    out[n] = 0;
}

/* Logging is off unless SH3Restored.ini (next to sh3.exe) has [Log] Enable=1. */
int log_enabled(void)
{
    char f[320];
    path_in_dir(f, "SH3Restored.ini");
    return GetPrivateProfileIntA("Log", "Enable", 0, f) != 0;
}

/* ---------- game ---------- */
#define SPRITE_FN 0x4DC770u
#define PIC_TABLE ((const char *const *)0x6D0A48u)
#define SLOT_PIC ((volatile int *)0xBB30D4u)
#define SLOT_BUF ((char *volatile *)0xBB30E8u)
#define MAX_PICS 256
static const uint8_t spriteStart[] = {0x83, 0xEC, 0x20, 0x53, 0x55, 0x56, 0x8B, 0x74, 0x24, 0x30, 0x66, 0x8B, 0x4E, 0x42};
static uint8_t widePic[MAX_PICS], picLogged[MAX_PICS];
static int picCount, wideCount;
typedef float *(__cdecl *SpriteFn)(uint8_t *);
static SpriteFn original;

static int same_name(const char *path, const char *name)
{
    const char *base = path;
    for (const char *p = path; *p; p++) if (*p == '/' || *p == '\\') base = p + 1;
    for (; *base && *name; base++, name++) {
        char a = *base, b = *name;
        if (a >= 'A' && a <= 'Z') a += 32;
        if (b >= 'A' && b <= 'Z') b += 32;
        if (a != b) return 0;
    }
    return *base == 0 && *name == 0;
}

/* Buffers the file loader filled with a listed picture (any load path). */
#define LOAD_FN 0x5FF280u
static const uint8_t loadStart[] = {0x8B, 0x44, 0x24, 0x0C, 0x8B, 0x4C, 0x24, 0x08, 0x8B, 0x54, 0x24, 0x04};
#define MAX_LOADED 16
static struct { const uint8_t *buf; int id; } loaded[MAX_LOADED];
typedef int (__cdecl *LoadFn)(const char *, int, void *);
static LoadFn originalLoad;

static const char *base_name(const char *path)
{
    const char *base = path;
    for (const char *p = path; *p; p++) if (*p == '/' || *p == '\\') base = p + 1;
    return base;
}

static void log_widened(int id)
{
    if (picLogged[id]) return;
    picLogged[id] = 1;
    sayx("widen picture id ", id);
}

static int __cdecl load_hook(const char *path, int arg, void *buffer)
{
    const uint8_t *b = buffer;
    int id = 0;
    for (int i = 0; i < MAX_LOADED; i++)              /* this load overwrites whatever that buffer held */
        if (loaded[i].buf && loaded[i].buf + 0x100 > b && b + 0x100 > loaded[i].buf) loaded[i].buf = 0;
    const uint8_t *slots = (const uint8_t *)SLOT_BUF[0];
    if (path && b && !(slots && b >= slots && b < slots + 5 * 0x42800))   /* slot loads: slot check below */
        for (int i = 1; i < picCount && !id; i++)
            if (widePic[i] && same_name(path, base_name(PIC_TABLE[i]))) id = i;
    if (id) {
        int free = -1;
        for (int i = 0; i < MAX_LOADED && free < 0; i++) if (!loaded[i].buf) free = i;
        if (free < 0) free = 0;
        loaded[free].buf = b;
        loaded[free].id = id;
        if (!picLogged[id]) { say("loaded listed picture "); say(base_name(path)); sayx(" into buffer ", (uint32_t)(uintptr_t)b); }
    }
    return originalLoad(path, arg, buffer);
}

static int listed_texture(const uint8_t *texture)
{
    for (int i = 0; i < MAX_LOADED; i++)
        if (loaded[i].buf && texture >= loaded[i].buf && texture < loaded[i].buf + 0x100) {
            log_widened(loaded[i].id);
            return 1;
        }
    for (int s = 0; s < 5; s++) {
        int id = SLOT_PIC[s];
        const uint8_t *buf = (const uint8_t *)SLOT_BUF[s];
        if (id > 0 && id < picCount && widePic[id] && buf && texture >= buf && texture < buf + 0x100) {
            log_widened(id);
            return 1;
        }
    }
    return 0;
}

static int16_t widen(int16_t v)
{
    int w = (int)v * 4;
    w = w >= 0 ? (w + 1) / 3 : (w - 1) / 3;
    return (int16_t)(w > 32767 ? 32767 : w < -32768 ? -32768 : w);
}

/* Time until which a widened picture counts as on screen; overlays drawn over it are widened too. */
static DWORD wideUntil;
static int overlaysLogged;

/* A sprite spanning the whole width of the 4:3 area: a fade, dimmer or tint laid over the picture. */
static int full_width(const int16_t *c, int corners)
{
    int lo = c[6], hi = c[6];
    for (int i = 1; i < corners; i++) {
        if (c[6 + 2 * i] < lo) lo = c[6 + 2 * i];
        if (c[6 + 2 * i] > hi) hi = c[6 + 2 * i];
    }
    return lo <= -256 * 16 + 64 && hi >= 256 * 16 - 64;
}

static float *__cdecl sprite_hook(uint8_t *sprite)
{
    uint16_t flags = *(uint16_t *)(sprite + 0x42);
    int16_t *c = (int16_t *)sprite;
    int corners = (flags & 0x80) ? 4 : 2;
    int picture = (flags & 1) && !(flags & 0x200) && listed_texture(*(const uint8_t **)sprite);
    DWORD now = GetTickCount();
    if (picture)
        wideUntil = now + 250;
    else if (!((int)(wideUntil - now) > 0 && full_width(c, corners)))
        return original(sprite);
    else if (overlaysLogged < 20) { overlaysLogged++; sayx("widen overlay, flags ", flags); }
    int16_t saved[4] = {c[6], c[8], c[10], c[12]};
    for (int i = 0; i < corners; i++) c[6 + 2 * i] = widen(saved[i]);
    float *r = original(sprite);
    for (int i = 0; i < corners; i++) c[6 + 2 * i] = saved[i];
    return r;
}

/* Names of the pictures to widen, one per line ('#'/';' comments). From SH3Restored.ini's [WidePictures] section;
   installs from 1.0.0 have SH3WidePics.txt instead. */
static void add_names(char *p, int section)
{
    char name[64];
    int in = !section;
    while (*p) {
        while (*p == '\r' || *p == '\n' || *p == ' ' || *p == '\t') p++;
        if (!*p) break;
        if (*p == '[') {                                 /* section header */
            const char *want = "[WidePictures]";
            int k = 0;
            while (want[k] && p[k] == want[k]) k++;
            in = !want[k];
            while (*p && *p != '\n') p++;
            continue;
        }
        if (!in || *p == '#' || *p == ';') { while (*p && *p != '\n') p++; continue; }
        int n = 0;
        while (*p && *p != '\r' && *p != '\n' && n < 63) name[n++] = *p++;
        while (*p && *p != '\n') p++;
        while (n && (name[n - 1] == ' ' || name[n - 1] == '\t')) n--;
        name[n] = 0;
        if (!n) continue;
        int found = 0;
        for (int id = 1; id < picCount; id++)
            if (same_name(PIC_TABLE[id], name)) { widePic[id] = 1; wideCount++; found = 1; }
        if (!found) { say("unknown picture: "); say(name); say("\r\n"); }
    }
}

static int read_file(const char *name, char *buf, DWORD size)
{
    char file[320];
    DWORD got = 0;
    path_in_dir(file, name);
    HANDLE h = CreateFileA(file, 0x80000000u, 1, 0, 3, 0x80, 0);
    if (h == INVALID_HANDLE) return 0;
    ReadFile(h, buf, size - 1, &got, 0);
    CloseHandle(h);
    buf[got] = 0;
    return 1;
}

static void read_list(void)
{
    static char buf[16384];
    if (read_file("SH3Restored.ini", buf, sizeof buf)) add_names(buf, 1);
    if (!wideCount && read_file("SH3WidePics.txt", buf, sizeof buf)) add_names(buf, 0);
    if (!wideCount) say("no pictures to widen\r\n");
}

/* Jumps from fn to hook; the first `keep` bytes (whole instructions) move to a trampoline that returns to fn+keep. */
static void *detour(uint8_t *fn, unsigned keep, void *hook)
{
    uint8_t *tramp = VirtualAlloc(0, 32, 0x3000, 0x40);
    if (!tramp) return 0;
    for (unsigned i = 0; i < keep; i++) tramp[i] = fn[i];
    tramp[keep] = 0xE9;
    *(int32_t *)(tramp + keep + 1) = (int32_t)((uintptr_t)fn + keep - ((uintptr_t)tramp + keep + 5));
    DWORD old;
    VirtualProtect(fn, 5, 0x40, &old);
    fn[0] = 0xE9;
    *(int32_t *)(fn + 1) = (int32_t)((uintptr_t)hook - ((uintptr_t)fn + 5));
    VirtualProtect(fn, 5, old, &old);
    FlushInstructionCache(GetCurrentProcess(), fn, 5);
    return tramp;
}

static int install(void)
{
    uint8_t *fn = (uint8_t *)SPRITE_FN;
    for (unsigned i = 0; i < sizeof spriteStart; i++)
        if (fn[i] != spriteStart[i]) { say("sh3.exe sprite routine not recognised; not hooking\r\n"); return 0; }
    for (picCount = 1; picCount < MAX_PICS; picCount++) {
        uintptr_t p = (uintptr_t)PIC_TABLE[picCount];
        if (p < 0x68A000u || p >= 0x6B0000u) break;
    }
    if (!same_name(PIC_TABLE[110], "sys_title.tex")) { say("picture table not recognised; not hooking\r\n"); return 0; }
    read_list();
    sayx("pictures in table ", picCount);
    sayx("pictures widened  ", wideCount);
    if (!wideCount) return 0;

    original = (SpriteFn)detour(fn, 5, (void *)sprite_hook);   /* moves: sub esp,20h; push ebx; push ebp */
    if (!original) return 0;
    say("hooked sprite routine\r\n");

    /* Stage-object pictures: hook the file loader too (moves: mov eax,[esp+0Ch]; mov ecx,[esp+8]). */
    uint8_t *load = (uint8_t *)LOAD_FN;
    for (unsigned i = 0; i < sizeof loadStart; i++)
        if (load[i] != loadStart[i]) { say("sh3.exe file loader not recognised; stage pictures stay 4:3\r\n"); return 1; }
    originalLoad = (LoadFn)detour(load, 8, (void *)load_hook);
    if (originalLoad) say("hooked file loader\r\n");
    return 1;
}

BOOL WINAPI DllMain(HMODULE self, DWORD reason, void *reserved)
{
    if (reason != 1) return 1;
    int n = (int)GetModuleFileNameA(0, dir, 260);
    while (n > 0 && dir[n - 1] != '\\' && dir[n - 1] != '/') n--;
    dir[n] = 0;
    char file[320];
    path_in_dir(file, "SH3WidePics.log");
    if (log_enabled())                                   /* SH3Restored.ini [Log] Enable=1; off by default */
        logFile = CreateFileA(file, 0x40000000u, 1, 0, 2, 0x80, 0);
    load_real();
    say(real[11] ? "system dsound loaded\r\n" : "system dsound missing\r\n");
    reverb_init();
    path_in_dir(file, "Silent_Hill_3_PC_Fix.ini");
    if (GetPrivateProfileIntA("Graphics", "Fix2DElements", 1, file) != 1)
        say("Fix2DElements is off; pictures already fill the screen, not hooking\r\n");
    else
        install();
    return 1;   /* the log stays open for the hook's messages */
}
