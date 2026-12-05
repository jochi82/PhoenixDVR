/* player-status.so: preload for the vendor play app, loaded after player-controls.so.
 *
 * 1. Status for the HTML overlay. Twice a second (and straight after a scrub or volume
 *    key) it reads NEXUS_Playback_GetStatus and writes one line to /tmp/player-status
 *    (inside the chroot):
 *      POS=<ms> STATE=<n> RATE=<n> BYTES=<n> TICK=<n> SCRUB=<ms|-1> VOL=<0..20|-1> MUTE=<0|1> VTICK=<n>
 *    Status words, verified with player-status-probe.c on the DVR (12 Nov 2026):
 *      word 0 position (ms; reliable with a NAV index), word 1 state (1 playing, 2 paused),
 *      word 2 rate (1000 normal, 0 paused, negative rewind), word 12 bytes fed.
 * 2. FF/RW speed steps. The play app asks for one more 1x per press (2x, 3x, 4x...).
 *    Each FF press now moves along x2 x5 x10 x20 x50 x80 and each RW press along the
 *    same steps backwards; changing direction starts again at x2. Play, Pause or a skip
 *    resets the steps. If the player rejects a speed, the previous step is kept.
 * 3. player_status_skip(ms): seek relative to the current position, returning to normal
 *    speed from FF/RW. Called by player-controls.so for Left/Right while playing.
 * 4. Paused scrubber: player_status_scrub(dir) moves a target position without seeking
 *    (30 s steps, growing while the arrow is pressed quickly), clamped to 0 and to
 *    PLAYER_DURATION_MS when given. player_status_commit() seeks to the target (the
 *    caller then sends Play); player_status_cancel() drops it.
 * 5. Resume: PLAYER_START_MS seeks once, straight after NEXUS_Playback_Start.
 * 6. Volume: player_status_volume(+1 up, -1 down, 0 mute toggle) scales the player's
 *    audio decoder volume matrices, 21 levels 2 dB apart (level 20 = 0 dB); see below.
 * Calls are forwarded unchanged in r0-r3 (ARM EABI). No integer division (no libgcc).
 */
typedef unsigned int u32;
typedef u32 (*fn4)(u32, u32, u32, u32);
extern void *dlsym(void *, const char *);
extern int fprintf(void *, const char *, ...);
extern void *fopen(const char *, const char *);
extern int fclose(void *);
extern int rename(const char *, const char *);
extern char *getenv(const char *);
extern int gettimeofday(void *, void *);
extern void *stderr;
#define NEXT ((void *)-1) /* RTLD_NEXT */

static const int ladder[] = { 2, 5, 10, 20, 50, 80 };
#define STEPS ((int)(sizeof ladder / sizeof ladder[0]))

/* Linear volume (0x800000 = unity) for levels 0..20, 2 dB per level. */
static const int volumes[21] = { 0, 0x19c86, 0x20756, 0x28dcf, 0x33718, 0x40c37, 0x51884,
    0x66a4a, 0x81385, 0xa2adb, 0xccccd, 0x101d3f, 0x144961, 0x198a13, 0x2026f3, 0x287a27,
    0x32f52d, 0x4026e7, 0x50c336, 0x65ac8c, 0x800000 };

static u32 playback, started, tick, words[1024], skip_words[1024], key_words[1024];
static int level;   /* 0 normal; +n = FF step n; -n = RW step n */
static int scrub_active, scrub_target, scrub_dir, scrub_run;
static u32 scrub_last_ms;
static int vol_level = -1, vol_muted, vol_tick;

static fn4 next(const char *name) { return (fn4)dlsym(NEXT, name); }

static int env_ms(const char *name)
{
    const char *s = getenv(name);
    int v = 0;
    if (!s) return 0;
    while (*s >= '0' && *s <= '9' && v < 100000000) v = v * 10 + (*s++ - '0');
    return v;
}

static u32 now_ms(void)   /* wraps; only differences are used */
{
    long tv[2] = { 0, 0 };
    gettimeofday(tv, 0);
    return (u32)tv[0] * 1000u + ((u32)tv[1] >> 10);   /* microseconds / 1024 is close enough */
}

static int read_status(u32 *buf)
{
    fn4 get = next("NEXUS_Playback_GetStatus");
    u32 i;
    if (!playback || !get) return -1;
    for (i = 0; i < 1024; i++) buf[i] = 0;
    return (int)get(playback, (u32)buf, 0, 0);
}

static int is_paused(const u32 *buf) { return buf[1] == 2 || buf[2] == 0; }

/* buf: the caller's own status buffer (poller and remote threads must not share one). */
static void publish(u32 *buf, const char *tmp)
{
    void *f;
    if (read_status(buf)) return;
    f = fopen(tmp, "w");
    if (!f) return;
    fprintf(f, "POS=%u STATE=%u RATE=%d BYTES=%u TICK=%u SCRUB=%d VOL=%d MUTE=%d VTICK=%d\n",
            buf[0], buf[1], (int)buf[2], buf[12], ++tick, scrub_active ? scrub_target : -1,
            vol_level, vol_muted, vol_tick);
    fclose(f);
    rename(tmp, "/tmp/player-status");
}

static void publish_now(void) { publish(key_words, "/tmp/player-status.key"); }

/* 8. PLAYER_PAUSE_AFTER_START=1 (live TV switched to its pause buffer): start playing,
 *    then pause once two status reads in a row show normal play, so a picture is on the
 *    screen (play -startPaused stayed black until Play, the DVR 14 Nov 2026). */
static int pause_after = -1, playing_seen;
/* 9. The vendor app resumes playback by itself straight after that pause (the DVR, 14 Nov
 *    2026: PAUSE_AFTER_START RC=0, then playing again). Until the viewer presses a key
 *    (player-controls.so calls player_status_user_key), Play and 1x TrickMode calls from the
 *    app are ignored so the picture stays paused. */
static int hold_pause, held_logs;
void player_status_user_key(void) { hold_pause = 0; }
static int held(const char *what)
{
    if (!hold_pause) return 0;
    if (held_logs < 5) { held_logs++; fprintf(stderr, "PLAYER_STATUS HELD %s\n", what); }
    return 1;
}
static void pause_when_playing(void)
{
    fn4 pause_fn;
    if (pause_after < 0) pause_after = env_ms("PLAYER_PAUSE_AFTER_START") == 1;
    if (pause_after != 1 || !playback) return;
    if (words[1] == 1 && (int)words[2] == 1000) playing_seen++; else playing_seen = 0;
    if (playing_seen < 2) return;
    pause_after = 0;
    hold_pause = 1;
    pause_fn = next("NEXUS_Playback_Pause");
    fprintf(stderr, "PLAYER_STATUS PAUSE_AFTER_START POS=%u RC=%d\n", words[0],
            pause_fn ? (int)pause_fn(playback, 0, 0, 0) : -1);
}

static void *poller(void *unused)
{
    typedef int (*sleep_fn)(u32);
    sleep_fn pause_us = (sleep_fn)dlsym(NEXT, "usleep");
    (void)unused;
    if (!pause_us) pause_us = (sleep_fn)dlsym((void *)0, "usleep");
    if (!pause_us) return 0;
    for (;;) { pause_us(500000); publish(words, "/tmp/player-status.new"); pause_when_playing(); }
}

u32 NEXUS_Playback_Create(u32 a, u32 b, u32 c, u32 d)
{
    typedef int (*create_fn)(u32 *, void *, void *(*)(void *), void *);
    fn4 real = next("NEXUS_Playback_Create");
    u32 rc = real ? real(a, b, c, d) : 0, thread;
    if (rc) playback = rc;
    if (rc && !started) {
        create_fn create = (create_fn)dlsym(NEXT, "pthread_create");
        if (!create) create = (create_fn)dlsym((void *)0, "pthread_create");
        started = 1;
        fprintf(stderr, "PLAYER_STATUS POLLER=%s\n",
                create && !create(&thread, 0, poller, 0) ? "started" : "unavailable");
    }
    return rc;
}

/* 7. Live TV buffer (timeshift) gaps. NEXUS_PlaybackSettings layout from the play binary's
 *    DWARF (13 Nov 2026): ioTimeout u32 at 0xe4, timeshifting bool at 0xdd,
 *    timeshiftingSettings.endOfStreamGap u32 at 0xe8, beginningOfStreamGap at 0xec.
 *    The settings are logged; PLAYER_EOS_GAP_MS, when set, replaces endOfStreamGap
 *    for timeshifting playback (the caller's copy is left unchanged). */
u32 NEXUS_Playback_SetSettings(u32 a, u32 b, u32 c, u32 d)
{
    fn4 real = next("NEXUS_Playback_SetSettings");
    unsigned char *s = (unsigned char *)b;
    u32 old, rc;
    if (!real) return 8;
    if (!s) return real(a, b, c, d);
    old = *(u32 *)(s + 0xe8);
    if (s[0xdd] && getenv("PLAYER_EOS_GAP_MS")) *(u32 *)(s + 0xe8) = (u32)env_ms("PLAYER_EOS_GAP_MS");
    rc = real(a, b, c, d);
    fprintf(stderr, "PLAYER_STATUS SETTINGS TIMESHIFT=%u EOS_GAP=%u SET_GAP=%u BOS_GAP=%u IO_TIMEOUT=%u RC=%u\n",
            s[0xdd], old, *(u32 *)(s + 0xe8), *(u32 *)(s + 0xec), *(u32 *)(s + 0xe4), rc);
    *(u32 *)(s + 0xe8) = old;
    return rc;
}

/* Resume: seek once to PLAYER_START_MS as soon as playback has started. */
u32 NEXUS_Playback_Start(u32 a, u32 b, u32 c, u32 d)
{
    static int done;
    fn4 real = next("NEXUS_Playback_Start"), seek = next("NEXUS_Playback_Seek");
    u32 rc = real ? real(a, b, c, d) : 8;
    int start = env_ms("PLAYER_START_MS");
    if (!rc && !done && start > 0 && seek) {
        done = 1;
        fprintf(stderr, "PLAYER_STATUS RESUME TO=%d RC=%d\n", start, (int)seek(a, (u32)start, 0, 0));
    }
    return rc;
}

/* NEXUS_PlaybackTrickModeSettings starts with the signed rate (1000 = 1x). */
u32 NEXUS_Playback_TrickMode(u32 a, u32 b, u32 c, u32 d)
{
    fn4 real = next("NEXUS_Playback_TrickMode");
    int *rate = (int *)b, asked, want, rc;
    if (!real) return 8;
    if (rate && *rate > 0 && *rate <= 1000 && held("TRICK")) return 0;
    scrub_active = 0;
    if (!rate || (*rate <= 1000 && *rate >= 0)) {   /* normal speed or slow motion */
        level = 0;
        return real(a, b, c, d);
    }
    asked = *rate;
    want = asked > 0 ? (level > 0 ? level + 1 : 1) : (level < 0 ? level - 1 : -1);
    if (want > STEPS) want = STEPS;
    if (want < -STEPS) want = -STEPS;
    *rate = (want > 0 ? 1 : -1) * ladder[(want > 0 ? want : -want) - 1] * 1000;
    rc = (int)real(a, b, c, d);
    if (rc && level) {   /* rejected: stay on the previous step */
        *rate = (level > 0 ? 1 : -1) * ladder[(level > 0 ? level : -level) - 1] * 1000;
        real(a, b, c, d);
    } else if (!rc) {
        level = want;
    }
    fprintf(stderr, "PLAYER_STATUS TRICK ASKED=%d SET=%d RC=%d\n", asked, *rate, rc);
    *rate = asked;   /* leave the caller's settings as they were */
    return (u32)rc;
}

#define RESETS(name) \
    u32 name(u32 a, u32 b, u32 c, u32 d) { \
        fn4 real = next(#name); level = 0; return real ? real(a, b, c, d) : 8; }
u32 NEXUS_Playback_Play(u32 a, u32 b, u32 c, u32 d)
{
    fn4 real = next("NEXUS_Playback_Play");
    if (held("PLAY")) return 0;
    level = 0;
    return real ? real(a, b, c, d) : 8;
}
RESETS(NEXUS_Playback_Pause)

int player_status_skip(int delta_ms)
{
    fn4 seek = next("NEXUS_Playback_Seek"), play = next("NEXUS_Playback_Play");
    int pos, target, rc;
    u32 state, rate;
    if (read_status(skip_words) || !seek) return -1;
    pos = (int)skip_words[0];
    state = skip_words[1];
    rate = skip_words[2];
    target = pos + delta_ms;
    if (target < 0) target = 0;
    rc = (int)seek(playback, (u32)target, 0, 0);
    if (state != 2 && rate != 1000 && rate != 0 && play) {   /* from FF/RW back to normal */
        play(playback, 0, 0, 0);
        level = 0;
    }
    fprintf(stderr, "PLAYER_STATUS SKIP FROM=%d TO=%d STATE=%u RC=%d\n", pos, target, state, rc);
    return rc;
}

/* Returns 1 when the scrub target moved (player paused), 0 when not paused (the caller
 * then skips instead), -1 without status. dir: +1 forward, -1 back. */
int player_status_scrub(int dir)
{
    int step, duration = env_ms("PLAYER_DURATION_MS");
    u32 now = now_ms();
    if (read_status(skip_words)) return -1;
    if (!scrub_active && !is_paused(skip_words)) return 0;
    /* Quick presses in one direction take bigger steps: 30 s, then 1, 3 and 5 min. */
    scrub_run = (scrub_active && dir == scrub_dir && now - scrub_last_ms < 1200) ? scrub_run + 1 : 0;
    scrub_dir = dir;
    scrub_last_ms = now;
    step = scrub_run < 4 ? 30000 : scrub_run < 8 ? 60000 : scrub_run < 14 ? 180000 : 300000;
    if (!scrub_active) scrub_target = (int)skip_words[0];
    scrub_target += dir > 0 ? step : -step;
    if (scrub_target < 0) scrub_target = 0;
    if (duration > 0 && scrub_target > duration) scrub_target = duration;
    scrub_active = 1;
    fprintf(stderr, "PLAYER_STATUS SCRUB POS=%u TARGET=%d STEP=%d\n", skip_words[0], scrub_target, step);
    publish_now();
    return 1;
}

/* Seek to the scrub target. Returns 1 when there was one (the caller then sends Play). */
int player_status_commit(void)
{
    fn4 seek = next("NEXUS_Playback_Seek");
    int rc;
    if (!scrub_active) return 0;
    scrub_active = 0;
    rc = seek && playback ? (int)seek(playback, (u32)scrub_target, 0, 0) : -1;
    fprintf(stderr, "PLAYER_STATUS SCRUB_COMMIT TO=%d RC=%d\n", scrub_target, rc);
    publish_now();
    return 1;
}

int player_status_cancel(void)
{
    if (!scrub_active) return 0;
    scrub_active = 0;
    fprintf(stderr, "PLAYER_STATUS SCRUB_CANCEL\n");
    publish_now();
    return 1;
}

/* ---- Volume through the player's audio decoder ----
 * NEXUS_SimpleAudioDecoderSettings layout from the play binary's DWARF (12 Nov 2026):
 * size 1464; primary NEXUS_AudioDecoderSettings at 0x0, secondary (passthrough) at 0x1c8;
 * in each, int32 volumeMatrix[8][8] at +0xb0 (0x800000 = unity) and bool muted at +0x1b0.
 * The player's own matrices are kept and scaled; the level survives player restarts in
 * /tmp/player-volume. (NxClient_SetAudioSettings was accepted on the DVR but changed nothing.) */
#define ADEC_WORDS (1464 / 4)
static const unsigned adec_part[2] = { 0, 0x1c8 };
static u32 adec, adec_buf[ADEC_WORDS + 8];
static int adec_orig[2][64], adec_have_orig;

/* The first build's NxClient_SetAudioSettings left a lower server volume (inaudible on
 * the DVR, but undo it). Once per player run, linear left/right below unity go back to unity. */
static void nxclient_reset(void)
{
    typedef int (*audio_fn)(u32 *);
    audio_fn get = (audio_fn)dlsym((void *)0, "NxClient_GetAudioSettings");
    audio_fn set = (audio_fn)dlsym((void *)0, "NxClient_SetAudioSettings");
    static u32 audio[256];
    u32 i;
    if (!get || !set) return;
    for (i = 0; i < 256; i++) audio[i] = 0;
    /* the DVR after the first build read back W=00000002 00000000 002026f3 002026f3 00000000
     * 00800000: words 2/3 held our level-14 volume (word 0 is not a 0/1 bool). Only undo
     * that volume; leave the other words as the server reports them. */
    /* Word 1 is volumeType: 0 = decibel, where unity is 0 (1/100 dB), not 0x800000.
     * Writing 0x800000 there (the earlier reset) left the server's decoded/PCM output
     * silent until reboot for MPEG and AAC (the DVR, 14 Nov 2026). In decibel mode only put
     * a non-zero level back to 0 dB; never write linear values. */
    if (get(audio) || audio[1] != 0 || (audio[2] == 0 && audio[3] == 0))
        return;
    audio[2] = audio[3] = 0;
    fprintf(stderr, "PLAYER_VOLUME NXCLIENT_RESET RC=%d\n", set(audio));
}

static void volume_load(void)
{
    extern char *fgets(char *, int, void *);
    char line[32], *p = line;
    void *f;
    int v = 0, m = 0;
    if (vol_level >= 0) return;
    vol_level = 20;
    nxclient_reset();
    f = fopen("/tmp/player-volume", "r");
    if (!f) return;
    if (fgets(line, sizeof line, f)) {
        while (*p >= '0' && *p <= '9') v = v * 10 + (*p++ - '0');
        if (*p == ' ') { p++; m = *p == '1'; }
        if (v <= 20) { vol_level = v; vol_muted = m; }
    }
    fclose(f);
}

static void volume_save(void)
{
    void *f = fopen("/tmp/player-volume", "w");
    if (!f) return;
    fprintf(f, "%d %d\n", vol_level, vol_muted);
    fclose(f);
}

/* Scale the saved matrices into settings and set mute. buf: whole settings struct. */
static void volume_apply_to(u32 *buf)
{
    int part, i;
    for (part = 0; part < 2; part++) {
        int *matrix = (int *)((char *)buf + adec_part[part] + 0xb0);
        unsigned char *muted = (unsigned char *)buf + adec_part[part] + 0x1b0;
        for (i = 0; i < 64; i++)
            matrix[i] = (int)(((long long)adec_orig[part][i] * volumes[vol_level]) >> 23);
        *muted = (unsigned char)vol_muted;
    }
}

static void volume_keep_orig(const u32 *buf)
{
    int part, i;
    for (part = 0; part < 2; part++) {
        const int *matrix = (const int *)((const char *)buf + adec_part[part] + 0xb0);
        for (i = 0; i < 64; i++) adec_orig[part][i] = matrix[i];
    }
    adec_have_orig = 1;
}

static int volume_apply(void)
{
    typedef void (*get_fn)(u32, u32 *);
    typedef int (*set_fn)(u32, const u32 *);
    get_fn get = (get_fn)dlsym(NEXT, "NEXUS_SimpleAudioDecoder_GetSettings");
    set_fn set = (set_fn)dlsym(NEXT, "NEXUS_SimpleAudioDecoder_SetSettings");
    u32 i;
    if (!adec || !get || !set) return -1;
    for (i = 0; i < ADEC_WORDS + 8; i++) adec_buf[i] = 0;
    get(adec, adec_buf);
    if (!adec_have_orig) volume_keep_orig(adec_buf);   /* not scaled by us yet */
    volume_apply_to(adec_buf);
    return set(adec, adec_buf);
}

/* The player's decoder: remember it, and keep its own settings as the unscaled base. */
u32 NEXUS_SimpleAudioDecoder_Acquire(u32 a, u32 b, u32 c, u32 d)
{
    fn4 real = next("NEXUS_SimpleAudioDecoder_Acquire");
    u32 rc = real ? real(a, b, c, d) : 0;
    if (rc) { adec = rc; adec_have_orig = 0; }
    fprintf(stderr, "PLAYER_VOLUME DECODER=%s\n", rc ? "acquired" : "none");
    return rc;
}

u32 NEXUS_SimpleAudioDecoder_SetSettings(u32 a, u32 b, u32 c, u32 d)
{
    static u32 copy[ADEC_WORDS + 8];
    fn4 real = next("NEXUS_SimpleAudioDecoder_SetSettings");
    u32 i;
    if (!real) return 8;
    if (!b || a != adec) return real(a, b, c, d);
    volume_load();
    volume_keep_orig((const u32 *)b);   /* the player's own values */
    for (i = 0; i < ADEC_WORDS; i++) copy[i] = ((const u32 *)b)[i];
    volume_apply_to(copy);
    return real(a, (u32)copy, c, d);
}

/* 10. MPEG audio is silent through the vendor play app but plays when our tuner manager
 *     decodes it with default start settings (ABC, 14 Nov 2026). The app asks for MPEG
 *     with a secondary AC-3 output (SECONDARY_CODEC=7, no PID: an AC-3 encode for HDMI),
 *     which works for AAC but leaves MPEG silent. It also leaves the box's HDMI audio in
 *     that mode after the app exits, so MPEG decoded later by the tuner manager is silent
 *     until a reboot (the DVR, 14 Nov 2026). So the secondary is cleared for every codec
 *     and HDMI always gets decoded PCM, as with the tuner manager's own decoding.
 *     PLAYER_KEEP_SECONDARY=1 keeps it.
 *     NEXUS_SimpleAudioDecoderStartSettings (136 B, DWARF): primary pid 0x0 codec 0x4,
 *     secondary pid 0x24 codec 0x28, description pid 0x48, passthroughBuffer.enabled 0x70. */
static u32 start_copy[136 / 4];
u32 NEXUS_SimpleAudioDecoder_Start(u32 a, u32 b, u32 c, u32 d)
{
    fn4 real = next("NEXUS_SimpleAudioDecoder_Start");
    const u32 *in = (const u32 *)b;
    u32 rc, i;
    if (in) {
        fprintf(stderr, "PLAYER_AUDIO_START CODEC=%u PID=%x SECONDARY_CODEC=%u SECONDARY_PID=%x DESC_PID=%x PASSTHRU=%u\n",
                in[1], in[0], in[0x28 / 4], in[0x24 / 4], in[0x48 / 4], ((const unsigned char *)in)[0x70]);
        if ((in[0x24 / 4] || in[0x28 / 4]) && env_ms("PLAYER_KEEP_SECONDARY") != 1) {
            for (i = 0; i < 136 / 4; i++) start_copy[i] = in[i];
            start_copy[0x24 / 4] = 0;
            start_copy[0x28 / 4] = 0;
            fprintf(stderr, "PLAYER_AUDIO_START SECONDARY_DROPPED\n");
            b = (u32)start_copy;
        }
    }
    rc = real ? real(a, b, c, d) : 8;
    if (a && !adec) adec = a;
    volume_load();
    if (vol_level != 20 || vol_muted)
        fprintf(stderr, "PLAYER_VOLUME RESTORE LEVEL=%d MUTE=%d RC=%d\n", vol_level, vol_muted, volume_apply());
    return rc;
}

/* 11. The app's NxClient_Connect for audio. NxClient_ConnectSettings (1936 B, DWARF):
 *     simpleAudioDecoder.id 0x500, .primer 0x504, .decoderCapabilities.encoder 0x508,
 *     .type 0x50c. MPEG stays silent from the buffer even without the secondary AC-3
 *     decoder, and leaves later PCM silent until reboot (14 Nov 2026), so log what the app
 *     asks for and, unless PLAYER_KEEP_ENCODER=1, connect without the audio encoder. */
static u32 connect_copy[1936 / 4];
u32 NxClient_Connect(u32 a, u32 b, u32 c, u32 d)
{
    fn4 real = next("NxClient_Connect");
    const u32 *in = (const u32 *)a;
    u32 i;
    if (!real) return 8;
    if (in) {
        const unsigned char *bytes = (const unsigned char *)in;
        fprintf(stderr, "PLAYER_CONNECT AUDIO_ID=%u PRIMER=%u ENCODER=%u TYPE=%u VIDEO_ID=%u\n",
                in[0x500 / 4], bytes[0x504], bytes[0x508], in[0x50c / 4], in[0]);
        if (in[0x500 / 4] && bytes[0x508] && env_ms("PLAYER_KEEP_ENCODER") != 1) {
            for (i = 0; i < 1936 / 4; i++) connect_copy[i] = in[i];
            ((unsigned char *)connect_copy)[0x508] = 0;
            fprintf(stderr, "PLAYER_CONNECT ENCODER_DROPPED\n");
            a = (u32)connect_copy;
        }
    }
    return real(a, b, c, d);
}

/* 12. Codec settings. AC-3 decodes with sound from the buffer, but MPEG and AAC are silent,
 *     and stay silent afterwards for the tuner manager too, even after it resets volume and
 *     mute (14 Nov 2026). Codec settings are kept per codec on the server's decoder, so the
 *     app's NEXUS_SimpleAudioDecoder_SetCodecSettings(decoder, selector, settings) calls are
 *     logged and, unless PLAYER_KEEP_CODEC_SETTINGS=1, not passed on. */
u32 NEXUS_SimpleAudioDecoder_SetCodecSettings(u32 a, u32 b, u32 c, u32 d)
{
    fn4 real = next("NEXUS_SimpleAudioDecoder_SetCodecSettings");
    const u32 *in = (const u32 *)c;
    if (in) fprintf(stderr, "PLAYER_CODEC_SETTINGS SELECTOR=%u CODEC=%u W=%x,%x,%x,%x,%x,%x\n",
                    b, in[0], in[1], in[2], in[3], in[4], in[5], in[6]);
    if (env_ms("PLAYER_KEEP_CODEC_SETTINGS") != 1) return 0;
    return real ? real(a, b, c, d) : 8;
}

/* dir: +1 up, -1 down, 0 mute toggle. */
int player_status_volume(int dir)
{
    int rc;
    volume_load();
    if (dir == 0) vol_muted = !vol_muted;
    else {
        vol_muted = 0;
        vol_level += dir > 0 ? 1 : -1;
        if (vol_level < 0) vol_level = 0;
        if (vol_level > 20) vol_level = 20;
    }
    rc = volume_apply();
    volume_save();
    vol_tick++;
    fprintf(stderr, "PLAYER_VOLUME LEVEL=%d MUTE=%d RC=%d\n", vol_level, vol_muted, rc);
    publish_now();
    return rc;
}
