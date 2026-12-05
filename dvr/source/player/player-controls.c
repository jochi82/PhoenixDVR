/* Player-only IR translation. The preserved play ELF's g_input_keymap uses
 * these NEC codes; the STB's remote uses a different NEC address/key map.
 * NEXUS record words 1/3/4/5 are type/code/repeat/mode, verified against
 * binput_read and the on-device IR probe. Request one record: no guessed stride.
 */
typedef unsigned int u32;
extern void *dlsym(void *, const char *);
extern int fprintf(void *, const char *, ...);
extern char *getenv(const char *);
extern void *stderr;
static int paused;
static int trick;   /* FF/RW running: Play/OK returns to normal speed */

/* With player-status.so loaded, Left/Right skip 30 s while playing and move a scrub
 * target while paused (OK/Play/Up seeks there and plays, Back drops it); otherwise
 * they fall back to the player's own rewind/fast-forward codes. */
#define SKIP_MS 30000
static int skip(int delta_ms)
{
    typedef int (*skip_fn)(int);
    skip_fn fn = (skip_fn)dlsym((void *)0, "player_status_skip");
    if (!fn) return 0;
    fprintf(stderr, "PLAYER_IR_SKIP MS=%d RC=%d\n", delta_ms, fn(delta_ms));
    return 1;
}

/* Helpers exported by player-status.so; each returns 0 when it is not loaded. */
static int call0(const char *name)
{
    typedef int (*fn0)(void);
    fn0 fn = (fn0)dlsym((void *)0, name);
    return fn ? fn() : 0;
}

/* Paused: Left/Right move the scrub target (1). Not paused or no helper: 0. */
static int scrub(int dir)
{
    typedef int (*scrub_fn)(int);
    scrub_fn fn = (scrub_fn)dlsym((void *)0, "player_status_scrub");
    return fn && fn(dir) == 1;
}

/* Volume keys: their NEC words are not known yet, so they come from
 * PLAYER_VOLUME_KEYS="<up>,<down>,<mute>" (hex, as logged by PLAYER_IR CODE=). */
static u32 vol_keys[3];
static int vol_loaded;
static void load_volume_keys(void)
{
    const char *s = getenv("PLAYER_VOLUME_KEYS");
    int i = 0;
    vol_loaded = 1;
    if (!s) return;
    for (; *s && i < 3; s++) {
        char c = *s;
        if (c == ',') { i++; continue; }
        if (c >= '0' && c <= '9') vol_keys[i] = vol_keys[i] << 4 | (u32)(c - '0');
        else if (c >= 'a' && c <= 'f') vol_keys[i] = vol_keys[i] << 4 | (u32)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') vol_keys[i] = vol_keys[i] << 4 | (u32)(c - 'A' + 10);
    }
}
static int volume(u32 raw)
{
    typedef int (*vol_fn)(int);
    vol_fn fn;
    int dir;
    if (!vol_loaded) load_volume_keys();
    if (!raw) return 0;
    if (raw == vol_keys[0]) dir = 1;
    else if (raw == vol_keys[1]) dir = -1;
    else if (raw == vol_keys[2]) dir = 0;
    else return 0;
    fn = (vol_fn)dlsym((void *)0, "player_status_volume");
    if (fn) fn(dir);
    return 1;
}

int NEXUS_InputClient_GetCodes(void *client, void *buffer, u32 capacity, u32 *count)
{
    typedef int (*GetCodes)(void *, void *, u32, u32 *);
    static GetCodes real;
    u32 *code = buffer, mapped = 0;
    int result;
    if (!real) {
        /* Live TV switched to its pause buffer starts paused (play -startPaused), so the
         * first OK/Play must resume, not pause again. */
        char *start_paused = getenv("PLAYER_START_PAUSED");
        if (start_paused && start_paused[0] == '1') paused = 1;
        real = (GetCodes)dlsym((void *)-1, "NEXUS_InputClient_GetCodes");
    }
    if (!real) { if (count) *count=0; return -1; }
    result = real(client, buffer, capacity ? 1 : 0, count);
    if (result || !count || !*count || !buffer) return result;
    if (code[1] != 0 || code[5] != 16) return result;
    fprintf(stderr,"PLAYER_IR CODE=%08x STATE=%u\n",code[3],code[4]);
    /* Ignore release/repeat events, including duplicate pause toggles. */
    if (code[4] != 0) { code[3]=0; return result; }
    call0("player_status_user_key");   /* a real key press ends the held pause */
    if (volume(code[3])) { code[3]=0; return result; }
    switch (code[3]) {
    case 0x32cd4664: /* Dedicated Stop */
        call0("player_status_cancel"); mapped=0xa35cff00; break;
    case 0x2ad54664: /* Back: drops a scrub target first, else Stop */
        if (call0("player_status_cancel")) break;
        mapped=0xa35cff00; break;
    case 0x25da4664: /* Dedicated Play/Pause */
    case 0xc7384664: /* OK */
        if (call0("player_status_commit") || trick) { paused=0; trick=0; mapped=0xe21dff00; break; }
        paused=!paused; mapped=paused?0xe31cff00:0xe21dff00; break;   /* after FF/RW: play */
    case 0x3dc24664: call0("player_status_commit"); paused=0; trick=0; mapped=0xe21dff00; break; /* Up -> Play */
    case 0x3bc44664: paused=1; trick=0; mapped=0xe31cff00; break; /* Down -> Pause */
    case 0x3cc34664: /* Right: scrub when paused, else skip forward, else FF */
        if (scrub(1) || skip(SKIP_MS)) { trick=0; break; }
        /* fall through */
    case 0x33cc4664: /* Dedicated Fast-forward */
        call0("player_status_cancel"); paused=0; trick=1; mapped=0xa659ff00; break;
    case 0x3ec14664: /* Left: scrub when paused, else skip back, else Rewind */
        if (scrub(-1) || skip(-SKIP_MS)) { trick=0; break; }
        /* fall through */
    case 0x22dd4664: /* Dedicated Rewind */
        call0("player_status_cancel"); paused=0; trick=1; mapped=0xe619ff00; break;
    default: break;
    }
    if (mapped) fprintf(stderr,"PLAYER_IR_TRANSLATED CODE=%08x\n",mapped);
    code[3]=mapped;
    return result;
}
