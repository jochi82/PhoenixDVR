/* phoenix-player: our own NxClient media player, replacing the vendor play app and the
 * three preloads that changed it at run time (player-controls.so, player-status.so,
 * player-livefile.so). Same command line subset and environment as the menu already uses:
 *
 *   phoenix-player [-once] [-gui off] [-timeshift] [-video PID] [-audio PID -audio_type NAME]
 *                  TARGET [INDEX]
 *
 * TARGET is a local MPEG-TS file (with its Broadcom NAV INDEX for trick modes; -timeshift
 * when the file is still growing) or an http://127.0.0.1:<port>/ URL (played through a
 * playpump, no trick modes, as before). Environment: PLAYER_START_MS (resume point),
 * PLAYER_PAUSE_AFTER_START=1 (pause once a picture is up), PLAYER_DURATION_MS (scrub
 * clamp), PLAYER_VOLUME_KEYS="up,down,mute" NEC words in hex, PLAYER_EOS_GAP_MS
 * (timeshift end-of-stream gap), PLAYER_FINISH_AT_END=1 (a recording: exit once playback
 * sits at the end of the index, even when the end-of-stream callback never comes).
 *
 * Writes /tmp/player-status twice a second, in the format the overlay reads:
 *   POS=<ms> STATE=<n> RATE=<n> BYTES=<n> TICK=<n> SCRUB=<ms|-1> VOL=<0..20> MUTE=<0|1> VTICK=<n>
 * Remote: OK/Play toggles pause; Up plays, Down pauses; Left/Right skip 30 s while playing
 * and move a scrub target while paused (OK/Play/Up seeks there, Back drops it); FF/RW step
 * x2 x5 x10 x20 x50 x80; Back/Stop end playback; volume keys change a 21-step (2 dB)
 * decoder volume kept in /tmp/player-volume across launches.
 *
 * Decoder setup follows the tuner manager's live decode (verified on the DVR): HDMI gets
 * decoded PCM with no secondary/encoder path, and the server's audio decoder starts from
 * unity, unmuted matrices. All structure offsets come from nexus-abi.h, which
 * tools/nexus-abi.py generates from the target's own DWARF.
 */
/* Not _GNU_SOURCE: new glibc headers would then redirect scanf/strtol to C23 symbols the
 * vendor glibc 2.18 lacks. Numbers are parsed by hand below for the same reason. */
#define _DEFAULT_SOURCE
#define _LARGEFILE64_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <errno.h>
#include <signal.h>
#include <time.h>
#include <unistd.h>
#include <fcntl.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include "nexus-abi.h"

#if defined(__arm__)
_Static_assert(sizeof(time_t) == 4 && sizeof(void *) == 4, "Build for the vendor glibc 2.18 32-bit ABI");
#endif

typedef uint32_t U;
#define AT32(buf, off) (*(U *)((unsigned char *)(buf) + (off)))
#define AT8(buf, off) (*((unsigned char *)(buf) + (off)))
#define WORDS(name) (name##_SIZE / 4 + 16)
#define NEXUS_ANY_ID 0xfefefefeU   /* as the tuner manager's Recpump_Open */
/* NxClient_ConnectSettings.simpleVideoDecoder[0] {id, surfaceClientId, windowId} and the
 * NxClient_AllocResults array ids (arrays the generator does not flatten; same values as
 * the tuner manager's verified live decode). */
#define CONNECT_VIDEO_ID 0x0
#define CONNECT_VIDEO_SURFACE 0x4
#define CONNECT_VIDEO_WINDOW 0x8
#define RESULT_SURFACE_ID NxClient_AllocResults__surfaceClient
#define RESULT_VIDEO_ID NxClient_AllocResults__simpleVideoDecoder
#define RESULT_AUDIO_ID NxClient_AllocResults__simpleAudioDecoder__id
#define RESULT_INPUT_ID NxClient_AllocResults__inputClient
/* Three NEXUS_AudioDecoderSettings in NEXUS_SimpleAudioDecoderSettings: primary,
 * secondary, description (0x1c8 apart); volumeMatrix at +0xb0, muted at +0x1b0. */
#define ADEC_PART 0x1c8
#define ADEC_MATRIX NEXUS_SimpleAudioDecoderSettings__primary__volumeMatrix
#define ADEC_MUTED NEXUS_SimpleAudioDecoderSettings__primary__muted

/* ---- Vendor API (handles are opaque pointers; settings are byte buffers) ---- */
extern void NxClient_GetDefaultJoinSettings(void *);
extern int NxClient_Join(const void *);
extern void NxClient_Uninit(void);
extern void NxClient_GetDefaultAllocSettings(void *);
extern int NxClient_Alloc(const void *, void *);
extern void NxClient_Free(const void *);
extern void NxClient_GetDefaultConnectSettings(void *);
extern int NxClient_Connect(const void *, unsigned *);
extern void NxClient_Disconnect(unsigned);
extern void *NEXUS_SurfaceClient_Acquire(unsigned);
extern void NEXUS_SurfaceClient_Release(void *);
extern void *NEXUS_SurfaceClient_AcquireVideoWindow(void *, unsigned);
extern void NEXUS_SurfaceClient_ReleaseVideoWindow(void *);
extern void *NEXUS_SimpleVideoDecoder_Acquire(unsigned);
extern void NEXUS_SimpleVideoDecoder_Release(void *);
extern void NEXUS_SimpleVideoDecoder_GetDefaultStartSettings(void *);
extern int NEXUS_SimpleVideoDecoder_Start(void *, const void *);
extern void NEXUS_SimpleVideoDecoder_Stop(void *);
extern int NEXUS_SimpleVideoDecoder_SetStcChannel(void *, void *);
extern void *NEXUS_SimpleAudioDecoder_Acquire(unsigned);
extern void NEXUS_SimpleAudioDecoder_Release(void *);
extern void NEXUS_SimpleAudioDecoder_GetDefaultStartSettings(void *);
extern int NEXUS_SimpleAudioDecoder_Start(void *, const void *);
extern void NEXUS_SimpleAudioDecoder_Stop(void *);
extern int NEXUS_SimpleAudioDecoder_SetStcChannel(void *, void *);
extern void NEXUS_SimpleAudioDecoder_GetSettings(void *, void *);
extern int NEXUS_SimpleAudioDecoder_SetSettings(void *, const void *);
extern void *NEXUS_SimpleStcChannel_Create(const void *);
extern void NEXUS_SimpleStcChannel_Destroy(void *);
extern void NEXUS_SimpleStcChannel_GetSettings(void *, void *);
extern int NEXUS_SimpleStcChannel_SetSettings(void *, const void *);
extern int NEXUS_SimpleStcChannel_SetRate(void *, unsigned, unsigned);
extern void *NEXUS_Playpump_Open(unsigned, const void *);
extern void NEXUS_Playpump_Close(void *);
extern void NEXUS_Playpump_GetSettings(void *, void *);
extern int NEXUS_Playpump_SetSettings(void *, const void *);
extern void NEXUS_Playpump_GetDefaultOpenPidChannelSettings(void *);
extern void *NEXUS_Playpump_OpenPidChannel(void *, unsigned, const void *);
extern int NEXUS_Playpump_ClosePidChannel(void *, void *);
extern int NEXUS_Playpump_Start(void *);
extern void NEXUS_Playpump_Stop(void *);
extern int NEXUS_Playpump_GetBuffer(void *, void **, size_t *);
extern int NEXUS_Playpump_WriteComplete(void *, size_t, size_t);
extern void *NEXUS_Playback_Create(void);
extern void NEXUS_Playback_Destroy(void *);
extern void NEXUS_Playback_GetSettings(void *, void *);
extern int NEXUS_Playback_SetSettings(void *, const void *);
extern void NEXUS_Playback_GetDefaultPidChannelSettings(void *);
extern void *NEXUS_Playback_OpenPidChannel(void *, unsigned, const void *);
extern void NEXUS_Playback_CloseAllPidChannels(void *);
extern int NEXUS_Playback_Start(void *, void *, const void *);
extern void NEXUS_Playback_Stop(void *);
extern int NEXUS_Playback_GetStatus(void *, void *);
extern int NEXUS_Playback_Play(void *);
extern int NEXUS_Playback_Pause(void *);
extern int NEXUS_Playback_Seek(void *, U);
extern void NEXUS_Playback_GetDefaultTrickModeSettings(void *);
extern int NEXUS_Playback_TrickMode(void *, const void *);
extern void *NEXUS_FilePlay_OpenPosix(const char *, const char *);
extern void NEXUS_FilePlay_Close(void *);
extern void *NEXUS_InputClient_Acquire(unsigned);
extern void NEXUS_InputClient_Release(void *);
extern int NEXUS_InputClient_GetCodes(void *, void *, unsigned, unsigned *);

/* ---- State ---- */
static volatile sig_atomic_t stopping;
static volatile int end_of_stream;
struct media { unsigned vpid, vcodec, apid, acodec, arank, pcr; int found; };
static struct media av;
static void *pump, *playback, *file, *stc, *video, *audio, *input, *surface, *window;
static void *vpid_ch, *apid_ch, *pcr_ch;
static unsigned connect_id;
static int allocated, connected, vstarted, astarted, pump_started, playback_started;
static U alloc_results[WORDS(NxClient_AllocResults)];
static int http_fd = -1, is_http, timeshift;

static void stop_signal(int sig) { (void)sig; stopping = 1; }
static void on_end_of_stream(void *context, int param) { (void)context; (void)param; end_of_stream = 1; }

static long now_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (long)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

static void sleep_ms(long ms)
{
    struct timespec t = { ms / 1000, (ms % 1000) * 1000000 };
    nanosleep(&t, NULL);
}

/* Decimal, or hex after 0x. *end (optional) receives the first unparsed character. */
static long parse_uint(const char *s, const char **end)
{
    long v = 0;
    int hex = s[0] == '0' && (s[1] == 'x' || s[1] == 'X');
    if (hex) s += 2;
    for (; v < 100000000; s++) {
        int d = *s >= '0' && *s <= '9' ? *s - '0' : hex && *s >= 'a' && *s <= 'f' ? *s - 'a' + 10
              : hex && *s >= 'A' && *s <= 'F' ? *s - 'A' + 10 : -1;
        if (d < 0) break;
        v = v * (hex ? 16 : 10) + d;
    }
    if (end) *end = s;
    return v;
}

static int env_int(const char *name, int dflt)
{
    const char *s = getenv(name);
    int v = 0;
    if (!s || *s < '0' || *s > '9') return dflt;
    while (*s >= '0' && *s <= '9' && v < 100000000) v = v * 10 + (*s++ - '0');
    return v;
}

/* ---- Stream probe: PAT -> first programme's PMT -> video/audio PIDs ---- */
/* Same choice as the tuner manager's live decode: AC-3+ > AC-3 > HE-AAC > AAC > MPEG,
 * and any main track over an audio-description track (ISO 639 audio_type 2/3). */
static void parse_pmt(const unsigned char *q, unsigned pmt, struct media *out)
{
    unsigned pid = ((unsigned)(q[1] & 31) << 8) | q[2], afc = (q[3] >> 4) & 3, at = 4;
    if (pid != pmt || !(q[1] & 0x40) || !(afc & 1)) return;
    if (afc & 2) at += 1u + q[4];
    if (at >= 188) return;
    at += 1u + q[at];
    if (at + 12 > 188 || q[at] != 2) return;
    unsigned len = ((unsigned)(q[at + 1] & 15) << 8) | q[at + 2], end = at + 3 + len - 4;
    if (end > 188) end = 188;
    struct media m = { 0, 0, 0, 0, 0, ((unsigned)(q[at + 8] & 31) << 8) | q[at + 9], 0 };
    unsigned j = at + 12 + (((unsigned)(q[at + 10] & 15) << 8) | q[at + 11]);
    while (j + 5 <= end) {
        unsigned type = q[j], es = ((unsigned)(q[j + 1] & 31) << 8) | q[j + 2];
        unsigned info = ((unsigned)(q[j + 3] & 15) << 8) | q[j + 4];
        unsigned vcodec = type == 0x02 ? NEXUS_VideoCodec_eMpeg2 : type == 0x1b ? NEXUS_VideoCodec_eH264
                        : type == 0x24 ? NEXUS_VideoCodec_eH265 : 0;
        unsigned acodec = 0, rank = 0;
        if (type == 0x87) { acodec = NEXUS_AudioCodec_eAc3Plus; rank = 5; }
        else if (type == 0x81) { acodec = NEXUS_AudioCodec_eAc3; rank = 4; }
        else if (type == 0x11) { acodec = NEXUS_AudioCodec_eAacPlusLoas; rank = 3; }
        else if (type == 0x0f) { acodec = NEXUS_AudioCodec_eAacAdts; rank = 2; }
        else if (type == 0x03 || type == 0x04) { acodec = NEXUS_AudioCodec_eMpeg; rank = 1; }
        else if (type == 0x06) {
            for (unsigned d = j + 5; d + 2 <= j + 5 + info && d + 2 <= end; d += 2u + q[d + 1]) {
                if (q[d] == 0x7a) { acodec = NEXUS_AudioCodec_eAc3Plus; rank = 5; }
                else if (q[d] == 0x6a && rank < 4) { acodec = NEXUS_AudioCodec_eAc3; rank = 4; }
                else if (q[d] == 0x7c && rank < 3) { acodec = NEXUS_AudioCodec_eAacPlusLoas; rank = 3; }
            }
        }
        if (acodec) {
            int described = 0;
            for (unsigned d = j + 5; d + 2 <= j + 5 + info && d + 2 <= end; d += 2u + q[d + 1])
                if (q[d] == 0x0a && q[d + 1] >= 4 && d + 6 <= end && (q[d + 5] == 2 || q[d + 5] == 3)) described = 1;
            rank += described ? 0 : 10;
        }
        if (vcodec && !m.vpid) { m.vpid = es; m.vcodec = vcodec; }
        if (acodec && rank > m.arank) { m.apid = es; m.acodec = acodec; m.arank = rank; }
        j += 5 + info;
    }
    if (m.vpid || m.apid) { m.found = 1; *out = m; }
}

/* Returns 1 once the PMT has been parsed. *pmt is 0 until the PAT is seen. */
static int probe_packet(const unsigned char *q, unsigned *pmt, struct media *out)
{
    unsigned pid = ((unsigned)(q[1] & 31) << 8) | q[2];
    if (q[0] != 0x47) return 0;
    if (pid == 0 && !*pmt && (q[1] & 0x40)) {
        unsigned afc = (q[3] >> 4) & 3, at = 4;
        if (!(afc & 1)) return 0;
        if (afc & 2) at += 1u + q[4];
        if (at >= 188) return 0;
        at += 1u + q[at];
        if (at + 8 > 188 || q[at] != 0) return 0;
        unsigned len = ((unsigned)(q[at + 1] & 15) << 8) | q[at + 2], end = at + 3 + len - 4;
        if (end > 188) end = 188;
        for (unsigned j = at + 8; j + 4 <= end; j += 4) {
            unsigned program = ((unsigned)q[j] << 8) | q[j + 1];
            if (program) { *pmt = ((unsigned)(q[j + 2] & 31) << 8) | q[j + 3]; break; }
        }
        return 0;
    }
    if (*pmt && pid == *pmt) parse_pmt(q, *pmt, out);
    return out->found;
}

static int probe_buffer(const unsigned char *b, size_t n, struct media *out)
{
    unsigned pmt = 0;
    size_t at = 0;
    while (at < n && b[at] != 0x47) at++;
    for (; at + 188 <= n; at += 188) {
        if (b[at] != 0x47) { while (at < n && b[at] != 0x47) at++; if (at + 188 > n) break; }
        if (probe_packet(b + at, &pmt, out)) return 1;
    }
    return 0;
}

static int probe_file(const char *path, struct media *out)
{
    static unsigned char b[4 * 1024 * 1024];
    int fd = open(path, O_RDONLY | O_LARGEFILE), waited = 0;
    size_t n = 0;
    if (fd < 0) return -1;
    /* A growing file (live buffer, recording in progress) may not hold a PMT yet. */
    while (!stopping) {
        ssize_t r = read(fd, b + n, sizeof b - n);
        if (r > 0) n += (size_t)r;
        if (probe_buffer(b, n, out) || n == sizeof b) break;
        if (r <= 0) { if (!timeshift || waited >= 10000) break; sleep_ms(100); waited += 100; }
    }
    close(fd);
    return out->found ? 0 : -1;
}

/* ---- HTTP (loopback only): GET the URL, return the socket after the headers ---- */
static int http_open(const char *url, unsigned char *body, size_t cap, size_t *got)
{
    unsigned part[5];
    char path[256];
    const char *s = url + 7;
    for (int i = 0; i < 5; i++) {
        const char *e;
        if (*s < '0' || *s > '9') return -1;
        part[i] = (unsigned)parse_uint(s, &e);
        if (*e != (i < 3 ? '.' : i == 3 ? ':' : *e) || part[i] > (i < 4 ? 255u : 65535u)) return -1;
        s = i < 4 ? e + 1 : e;
    }
    unsigned a = part[0], b = part[1], c = part[2], d = part[3], port = part[4];
    if (a != 127 || !port) return -1;
    snprintf(path, sizeof path, "%s", *s == '/' ? s : "/");
    if (strpbrk(path, "\r\n ")) return -1;
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in to;
    memset(&to, 0, sizeof to);
    to.sin_family = AF_INET;
    to.sin_port = htons((unsigned short)port);
    to.sin_addr.s_addr = htonl((a << 24) | (b << 16) | (c << 8) | d);
    if (fd < 0 || connect(fd, (struct sockaddr *)&to, sizeof to)) { if (fd >= 0) close(fd); return -1; }
    char req[400];
    int n = snprintf(req, sizeof req, "GET %s HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n", path);
    if (send(fd, req, (size_t)n, MSG_NOSIGNAL) != n) { close(fd); return -1; }
    size_t have = 0;
    char *eoh = NULL;
    while (!stopping && have < cap - 1) {
        ssize_t r = recv(fd, body + have, cap - 1 - have, 0);
        if (r <= 0) break;
        have += (size_t)r;
        body[have] = 0;
        if ((eoh = strstr((char *)body, "\r\n\r\n"))) break;
    }
    if (!eoh || (strncmp((char *)body + 9, "200", 3) && strncmp((char *)body + 9, "206", 3))) {
        fprintf(stderr, "PLAYER_HTTP_FAILED\n");
        close(fd);
        return -1;
    }
    size_t header = (size_t)(eoh + 4 - (char *)body);
    memmove(body, body + header, have - header);
    *got = have - header;
    return fd;
}

/* ---- Volume: 21 levels 2 dB apart, level 20 = unity (0x800000) ---- */
static const int volumes[21] = { 0, 0x19c86, 0x20756, 0x28dcf, 0x33718, 0x40c37, 0x51884,
    0x66a4a, 0x81385, 0xa2adb, 0xccccd, 0x101d3f, 0x144961, 0x198a13, 0x2026f3, 0x287a27,
    0x32f52d, 0x4026e7, 0x50c336, 0x65ac8c, 0x800000 };
static int vol_level = 20, vol_muted, vol_tick;
static U vol_keys[3];

static void volume_load(void)
{
    FILE *f = fopen("/tmp/player-volume", "r");
    char line[32];
    if (f) {
        if (fgets(line, sizeof line, f) && line[0] >= '0' && line[0] <= '9') {
            const char *e;
            long v = parse_uint(line, &e);
            if (v <= 20) { vol_level = (int)v; vol_muted = e[0] == ' ' && e[1] == '1'; }
        }
        fclose(f);
    }
    const char *s = getenv("PLAYER_VOLUME_KEYS");
    for (int i = 0; s && *s && i < 3; s++) {
        char ch = *s;
        if (ch == ',') { i++; continue; }
        if (ch >= '0' && ch <= '9') vol_keys[i] = vol_keys[i] << 4 | (U)(ch - '0');
        else if (ch >= 'a' && ch <= 'f') vol_keys[i] = vol_keys[i] << 4 | (U)(ch - 'a' + 10);
        else if (ch >= 'A' && ch <= 'F') vol_keys[i] = vol_keys[i] << 4 | (U)(ch - 'A' + 10);
    }
}

static int volume_apply(void)
{
    static U st[WORDS(NEXUS_SimpleAudioDecoderSettings)];
    if (!audio) return -1;
    memset(st, 0, sizeof st);
    NEXUS_SimpleAudioDecoder_GetSettings(audio, st);
    for (int part = 0; part < 3; part++) {
        int32_t *matrix = (int32_t *)((unsigned char *)st + part * ADEC_PART + ADEC_MATRIX);
        for (int i = 0; i < 8; i++) for (int j = 0; j < 8; j++) matrix[i * 8 + j] = i == j ? volumes[vol_level] : 0;
        AT8(st, part * ADEC_PART + ADEC_MUTED) = (unsigned char)vol_muted;
    }
    return NEXUS_SimpleAudioDecoder_SetSettings(audio, st);
}

static void volume_change(int dir)
{
    if (dir == 0) vol_muted = !vol_muted;
    else {
        vol_muted = 0;
        vol_level += dir > 0 ? 1 : -1;
        if (vol_level < 0) vol_level = 0;
        if (vol_level > 20) vol_level = 20;
    }
    int rc = volume_apply();
    FILE *f = fopen("/tmp/player-volume", "w");
    if (f) { fprintf(f, "%d %d\n", vol_level, vol_muted); fclose(f); }
    vol_tick++;
    fprintf(stderr, "PLAYER_VOLUME LEVEL=%d MUTE=%d RC=%d\n", vol_level, vol_muted, rc);
}

/* ---- Playback control (local files) ---- */
static const int ladder[] = { 2, 5, 10, 20, 50, 80 };
#define STEPS ((int)(sizeof ladder / sizeof ladder[0]))
static int level;   /* 0 normal; +n FF step n; -n RW step n */
static int scrub_active, scrub_target, scrub_dir, scrub_run;
static long scrub_last;
static unsigned tick;
static int http_paused;

struct status { U pos, state, bytes, first, last; int rate; };
static int read_status(struct status *s)
{
    U st[WORDS(NEXUS_PlaybackStatus)];
    if (!playback_started) return -1;
    memset(st, 0, sizeof st);
    if (NEXUS_Playback_GetStatus(playback, st)) return -1;
    s->pos = AT32(st, NEXUS_PlaybackStatus__position);
    s->state = AT32(st, NEXUS_PlaybackStatus__state);
    s->rate = (int)AT32(st, NEXUS_PlaybackStatus__trickModeSettings__rate);
    s->bytes = AT32(st, NEXUS_PlaybackStatus__bytesPlayed);
    s->first = AT32(st, NEXUS_PlaybackStatus__first);
    s->last = AT32(st, NEXUS_PlaybackStatus__last);
    return 0;
}

/* Keep a seek target inside what the index covers. On the live buffer the end moves and
 * a seek past it is refused (RC=9 on the DVR, 24 Nov 2026), so stay 3 s short of it. */
static int clamp_target(const struct status *s, int target)
{
    if (s->last > s->first) {
        int lo = (int)s->first, hi = (int)s->last - (timeshift ? 3000 : 1000);
        if (hi < lo) hi = lo;
        if (target > hi) target = hi;
        if (target < lo) target = lo;
    }
    return target < 0 ? 0 : target;
}

static int paused_now(const struct status *s) { return s->state == NEXUS_PlaybackState_ePaused || s->rate == 0; }

static void publish(void)
{
    struct status s;
    if (read_status(&s)) return;
    FILE *f = fopen("/tmp/player-status.new", "w");
    if (!f) return;
    fprintf(f, "POS=%u STATE=%u RATE=%d BYTES=%u TICK=%u SCRUB=%d VOL=%d MUTE=%d VTICK=%d\n",
            s.pos, s.state, s.rate, s.bytes, ++tick, scrub_active ? scrub_target : -1, vol_level, vol_muted, vol_tick);
    fclose(f);
    rename("/tmp/player-status.new", "/tmp/player-status");
}

static int trick(int rate)
{
    U t[WORDS(NEXUS_PlaybackTrickModeSettings)];
    memset(t, 0, sizeof t);
    NEXUS_Playback_GetDefaultTrickModeSettings(t);
    AT32(t, NEXUS_PlaybackTrickModeSettings__rate) = (U)rate;
    return NEXUS_Playback_TrickMode(playback, t);
}

static int user_paused;   /* paused by the viewer (not by reaching the end) */
static void play_normal(void) { level = 0; user_paused = 0; NEXUS_Playback_Play(playback); }

static void step_speed(int dir)
{
    int want = dir > 0 ? (level > 0 ? level + 1 : 1) : (level < 0 ? level - 1 : -1);
    if (want > STEPS) want = STEPS;
    if (want < -STEPS) want = -STEPS;
    int rate = (want > 0 ? 1 : -1) * ladder[(want > 0 ? want : -want) - 1] * 1000;
    int rc = trick(rate);
    if (!rc) level = want;   /* rejected: the previous speed stays */
    fprintf(stderr, "PLAYER_TRICK SET=%d RC=%d\n", rate, rc);
}

static void skip(int delta)
{
    struct status s;
    if (read_status(&s)) return;
    int target = clamp_target(&s, (int)s.pos + delta);
    int rc = NEXUS_Playback_Seek(playback, (U)target);
    if (!paused_now(&s) && s.rate != 1000) play_normal();   /* from FF/RW back to normal */
    fprintf(stderr, "PLAYER_SKIP FROM=%u TO=%d RC=%d\n", s.pos, target, rc);
}

/* Paused: move the scrub target (quick presses in one direction: 30 s, then 1, 3, 5 min). */
static int scrub(int dir)
{
    struct status s;
    if (read_status(&s)) return 0;
    if (!scrub_active && !paused_now(&s)) return 0;
    long now = now_ms();
    int duration = env_int("PLAYER_DURATION_MS", 0);
    scrub_run = (scrub_active && dir == scrub_dir && now - scrub_last < 1200) ? scrub_run + 1 : 0;
    scrub_dir = dir;
    scrub_last = now;
    int step = scrub_run < 4 ? 30000 : scrub_run < 8 ? 60000 : scrub_run < 14 ? 180000 : 300000;
    if (!scrub_active) scrub_target = (int)s.pos;
    scrub_target += dir > 0 ? step : -step;
    if (scrub_target < 0) scrub_target = 0;
    if (duration > 0 && scrub_target > duration) scrub_target = duration;
    scrub_target = clamp_target(&s, scrub_target);
    scrub_active = 1;
    return 1;
}

static int scrub_commit(void)
{
    struct status s;
    if (!scrub_active) return 0;
    scrub_active = 0;
    if (!read_status(&s)) scrub_target = clamp_target(&s, scrub_target);   /* the live end may have moved */
    int rc = NEXUS_Playback_Seek(playback, (U)scrub_target);
    fprintf(stderr, "PLAYER_SCRUB_COMMIT TO=%d RC=%d\n", scrub_target, rc);
    return 1;
}

static int scrub_cancel(void) { int was = scrub_active; scrub_active = 0; return was; }

/* Fast-forward or rewind is running (any speed other than normal play or paused). */
static int in_trick(void)
{
    struct status s;
    if (level) return 1;
    return !read_status(&s) && !paused_now(&s) && s.rate != 1000;
}

static void toggle_pause(void)
{
    if (is_http) {
        http_paused = !http_paused;
        NEXUS_SimpleStcChannel_SetRate(stc, http_paused ? 0 : 1, 0);
        return;
    }
    struct status s;
    if (read_status(&s)) return;
    if (paused_now(&s)) play_normal();
    else { level = 0; user_paused = 1; NEXUS_Playback_Pause(playback); }
}

/* The STB remote's NEC words (the same map player-controls.so translated from). */
enum { K_STOP = 0x32cd4664, K_BACK = 0x2ad54664, K_PLAY = 0x25da4664, K_OK = 0xc7384664, K_UP = 0x3dc24664,
       K_DOWN = 0x3bc44664, K_RIGHT = 0x3cc34664, K_LEFT = 0x3ec14664, K_FF = 0x33cc4664, K_RW = 0x22dd4664 };
#define SKIP_MS 30000

static void handle_key(U code)
{
    if (code && code == vol_keys[0]) { volume_change(1); return; }
    if (code && code == vol_keys[1]) { volume_change(-1); return; }
    if (code && code == vol_keys[2]) { volume_change(0); return; }
    switch (code) {
    case K_STOP: scrub_cancel(); stopping = 1; break;
    case K_BACK: if (!scrub_cancel()) stopping = 1; break;
    case K_PLAY: case K_OK:
        /* After FF/RW, Play/OK goes back to normal speed instead of pausing. */
        if (!is_http && (scrub_commit() || in_trick())) play_normal(); else toggle_pause();
        break;
    case K_UP:
        if (is_http) { if (http_paused) toggle_pause(); break; }
        scrub_commit(); play_normal(); break;
    case K_DOWN:
        if (is_http) { if (!http_paused) toggle_pause(); break; }
        level = 0; user_paused = 1; NEXUS_Playback_Pause(playback); break;
    case K_RIGHT: case K_LEFT:
        if (is_http) break;
        if (!scrub(code == K_RIGHT ? 1 : -1)) skip(code == K_RIGHT ? SKIP_MS : -SKIP_MS);
        break;
    case K_FF: case K_RW:
        if (is_http) break;
        scrub_cancel(); step_speed(code == K_FF ? 1 : -1); break;
    default: return;
    }
    fprintf(stderr, "PLAYER_KEY CODE=%08x\n", code);
}

static void poll_keys(void)
{
    U codes[WORDS(NEXUS_InputRouterCode)];
    unsigned count = 0;
    if (!input) return;
    for (int guard = 0; guard < 8; guard++) {
        memset(codes, 0, sizeof codes);
        if (NEXUS_InputClient_GetCodes(input, codes, 1, &count) || !count) return;
        if (AT32(codes, NEXUS_InputRouterCode__deviceType) != NEXUS_InputRouterDevice_eIrInput) continue;
        if (AT32(codes, NEXUS_InputRouterCode__data__irInput__mode) != 16) continue;
        if (AT8(codes, NEXUS_InputRouterCode__data__irInput__repeat)) continue;   /* releases and repeats */
        U code = AT32(codes, NEXUS_InputRouterCode__data__irInput__code);
        fprintf(stderr, "PLAYER_IR CODE=%08x\n", code);
        handle_key(code);
        publish();
    }
}

/* ---- Set-up and tear-down ---- */
static void cleanup(void)
{
    if (playback_started) NEXUS_Playback_Stop(playback);
    if (pump_started) NEXUS_Playpump_Stop(pump);
    if (astarted) NEXUS_SimpleAudioDecoder_Stop(audio);
    if (vstarted) NEXUS_SimpleVideoDecoder_Stop(video);
    if (audio) NEXUS_SimpleAudioDecoder_SetStcChannel(audio, NULL);
    if (video) NEXUS_SimpleVideoDecoder_SetStcChannel(video, NULL);
    if (playback) { NEXUS_Playback_CloseAllPidChannels(playback); NEXUS_Playback_Destroy(playback); }
    else if (pump) {
        if (vpid_ch) NEXUS_Playpump_ClosePidChannel(pump, vpid_ch);
        if (apid_ch) NEXUS_Playpump_ClosePidChannel(pump, apid_ch);
        if (pcr_ch) NEXUS_Playpump_ClosePidChannel(pump, pcr_ch);
    }
    if (file) NEXUS_FilePlay_Close(file);
    if (pump) NEXUS_Playpump_Close(pump);
    if (stc) NEXUS_SimpleStcChannel_Destroy(stc);
    if (audio) NEXUS_SimpleAudioDecoder_Release(audio);
    if (video) NEXUS_SimpleVideoDecoder_Release(video);
    if (input) NEXUS_InputClient_Release(input);
    if (connected) NxClient_Disconnect(connect_id);
    if (window) NEXUS_SurfaceClient_ReleaseVideoWindow(window);
    if (surface) NEXUS_SurfaceClient_Release(surface);
    if (allocated) NxClient_Free(alloc_results);
    if (http_fd >= 0) close(http_fd);
}

static int decoders(void)
{
    U as[WORDS(NxClient_AllocSettings)], cs[WORDS(NxClient_ConnectSettings)], ss[WORDS(NEXUS_SimpleStcChannelSettings)];
    memset(as, 0, sizeof as);
    NxClient_GetDefaultAllocSettings(as);
    AT32(as, NxClient_AllocSettings__simpleVideoDecoder) = av.vpid ? 1 : 0;
    AT32(as, NxClient_AllocSettings__simpleAudioDecoder) = av.apid ? 1 : 0;
    AT32(as, NxClient_AllocSettings__surfaceClient) = 1;
    AT32(as, NxClient_AllocSettings__inputClient) = 1;
    if (NxClient_Alloc(as, alloc_results)) return 1;
    allocated = 1;
    unsigned scid = AT32(alloc_results, RESULT_SURFACE_ID), vid = AT32(alloc_results, RESULT_VIDEO_ID);
    unsigned aid = AT32(alloc_results, RESULT_AUDIO_ID), iid = AT32(alloc_results, RESULT_INPUT_ID);
    surface = NEXUS_SurfaceClient_Acquire(scid);
    if (!surface) return 2;
    window = NEXUS_SurfaceClient_AcquireVideoWindow(surface, 0);
    memset(cs, 0, sizeof cs);
    NxClient_GetDefaultConnectSettings(cs);   /* no audio encoder, no secondary output */
    if (av.vpid) {
        AT32(cs, CONNECT_VIDEO_ID) = vid;
        AT32(cs, CONNECT_VIDEO_SURFACE) = scid;
        AT32(cs, CONNECT_VIDEO_WINDOW) = 0;
    }
    if (av.apid) AT32(cs, NxClient_ConnectSettings__simpleAudioDecoder__id) = aid;
    if (NxClient_Connect(cs, &connect_id)) return 3;
    connected = 1;
    if (av.vpid && !(video = NEXUS_SimpleVideoDecoder_Acquire(vid))) return 4;
    if (av.apid && !(audio = NEXUS_SimpleAudioDecoder_Acquire(aid))) av.apid = 0;
    input = NEXUS_InputClient_Acquire(iid);   /* no remote: playback still works */
    stc = NEXUS_SimpleStcChannel_Create(NULL);
    if (!stc) return 5;
    memset(ss, 0, sizeof ss);
    NEXUS_SimpleStcChannel_GetSettings(stc, ss);
    AT32(ss, NEXUS_SimpleStcChannelSettings__mode) = NEXUS_StcChannelMode_eAuto;
    AT32(ss, NEXUS_SimpleStcChannelSettings__modeSettings__Auto__transportType) = NEXUS_TransportType_eTs;
    if (NEXUS_SimpleStcChannel_SetSettings(stc, ss)) return 6;
    if (video && NEXUS_SimpleVideoDecoder_SetStcChannel(video, stc)) return 7;
    if (audio && NEXUS_SimpleAudioDecoder_SetStcChannel(audio, stc)) { NEXUS_SimpleAudioDecoder_Release(audio); audio = NULL; av.apid = 0; }
    return 0;
}

static int start_decoders(void)
{
    U vs[WORDS(NEXUS_SimpleVideoDecoderStartSettings)], au[WORDS(NEXUS_SimpleAudioDecoderStartSettings)];
    if (video) {
        memset(vs, 0, sizeof vs);
        NEXUS_SimpleVideoDecoder_GetDefaultStartSettings(vs);
        AT32(vs, NEXUS_SimpleVideoDecoderStartSettings__settings__pidChannel) = (U)(uintptr_t)vpid_ch;
        AT32(vs, NEXUS_SimpleVideoDecoderStartSettings__settings__codec) = av.vcodec;
        if (NEXUS_SimpleVideoDecoder_Start(video, vs)) return 10;
        vstarted = 1;
    }
    if (audio && apid_ch) {
        volume_apply();   /* unity/unmuted base, then the saved level */
        memset(au, 0, sizeof au);
        NEXUS_SimpleAudioDecoder_GetDefaultStartSettings(au);
        AT32(au, NEXUS_SimpleAudioDecoderStartSettings__primary__pidChannel) = (U)(uintptr_t)apid_ch;
        AT32(au, NEXUS_SimpleAudioDecoderStartSettings__primary__codec) = av.acodec;
        if (!NEXUS_SimpleAudioDecoder_Start(audio, au)) astarted = 1;
    }
    return 0;
}

static int start_file(const char *path, const char *index)
{
    U ps[WORDS(NEXUS_PlaybackSettings)], pc[WORDS(NEXUS_PlaybackPidChannelSettings)];
    if (!(pump = NEXUS_Playpump_Open(NEXUS_ANY_ID, NULL))) return 20;
    if (!(playback = NEXUS_Playback_Create())) return 21;
    if (!(file = NEXUS_FilePlay_OpenPosix(path, index))) return 22;
    memset(ps, 0, sizeof ps);
    NEXUS_Playback_GetSettings(playback, ps);
    AT32(ps, NEXUS_PlaybackSettings__playpump) = (U)(uintptr_t)pump;
    AT32(ps, NEXUS_PlaybackSettings__simpleStcChannel) = (U)(uintptr_t)stc;
    AT32(ps, NEXUS_PlaybackSettings__playpumpSettings__transportType) = NEXUS_TransportType_eTs;
    AT8(ps, NEXUS_PlaybackSettings__stcTrick) = 1;
    AT8(ps, NEXUS_PlaybackSettings__timeshifting) = (unsigned char)timeshift;
    /* A finished file ends playback (play -once); a growing one waits for more data. */
    AT32(ps, NEXUS_PlaybackSettings__endOfStreamAction) = timeshift ? NEXUS_PlaybackLoopMode_ePlay : NEXUS_PlaybackLoopMode_ePause;
    AT32(ps, NEXUS_PlaybackSettings__beginningOfStreamAction) = NEXUS_PlaybackLoopMode_ePlay;
    AT32(ps, NEXUS_PlaybackSettings__endOfStreamCallback__callback) = (U)(uintptr_t)on_end_of_stream;
    if (timeshift && getenv("PLAYER_EOS_GAP_MS"))
        AT32(ps, NEXUS_PlaybackSettings__timeshiftingSettings__endOfStreamGap) = (U)env_int("PLAYER_EOS_GAP_MS", 0);
    if (NEXUS_Playback_SetSettings(playback, ps)) return 23;
    if (video) {
        memset(pc, 0, sizeof pc);
        NEXUS_Playback_GetDefaultPidChannelSettings(pc);
        AT32(pc, NEXUS_PlaybackPidChannelSettings__pidSettings__pidType) = NEXUS_PidType_eVideo;
        AT32(pc, NEXUS_PlaybackPidChannelSettings__pidTypeSettings__video__simpleDecoder) = (U)(uintptr_t)video;
        AT32(pc, NEXUS_PlaybackPidChannelSettings__pidTypeSettings__video__codec) = av.vcodec;
        AT8(pc, NEXUS_PlaybackPidChannelSettings__pidTypeSettings__video__index) = index ? 1 : 0;
        if (!(vpid_ch = NEXUS_Playback_OpenPidChannel(playback, av.vpid, pc))) return 24;
    }
    if (audio) {
        memset(pc, 0, sizeof pc);
        NEXUS_Playback_GetDefaultPidChannelSettings(pc);
        AT32(pc, NEXUS_PlaybackPidChannelSettings__pidSettings__pidType) = NEXUS_PidType_eAudio;
        AT32(pc, NEXUS_PlaybackPidChannelSettings__pidTypeSettings__audio__simpleDecoder) = (U)(uintptr_t)audio;
        apid_ch = NEXUS_Playback_OpenPidChannel(playback, av.apid, pc);
    }
    int rc = start_decoders();
    if (rc) return rc;
    if (NEXUS_Playback_Start(playback, file, NULL)) return 25;
    playback_started = 1;
    int start = env_int("PLAYER_START_MS", 0);
    if (start > 0) fprintf(stderr, "PLAYER_RESUME TO=%d RC=%d\n", start, NEXUS_Playback_Seek(playback, (U)start));
    return 0;
}

static int start_http(const unsigned char *head, size_t n)
{
    U ps[WORDS(NEXUS_PlaypumpSettings)], pc[WORDS(NEXUS_PlaypumpOpenPidChannelSettings)];
    if (!(pump = NEXUS_Playpump_Open(NEXUS_ANY_ID, NULL))) return 30;
    memset(ps, 0, sizeof ps);
    NEXUS_Playpump_GetSettings(pump, ps);
    AT32(ps, NEXUS_PlaypumpSettings__transportType) = NEXUS_TransportType_eTs;
    if (NEXUS_Playpump_SetSettings(pump, ps)) return 31;
    if (video) {
        memset(pc, 0, sizeof pc);
        NEXUS_Playpump_GetDefaultOpenPidChannelSettings(pc);
        AT32(pc, NEXUS_PlaypumpOpenPidChannelSettings__pidType) = NEXUS_PidType_eVideo;
        if (!(vpid_ch = NEXUS_Playpump_OpenPidChannel(pump, av.vpid, pc))) return 32;
    }
    if (audio) {
        memset(pc, 0, sizeof pc);
        NEXUS_Playpump_GetDefaultOpenPidChannelSettings(pc);
        AT32(pc, NEXUS_PlaypumpOpenPidChannelSettings__pidType) = NEXUS_PidType_eAudio;
        AT32(pc, NEXUS_PlaypumpOpenPidChannelSettings__pidTypeSettings__audio__codec) = av.acodec;
        apid_ch = NEXUS_Playpump_OpenPidChannel(pump, av.apid, pc);
    }
    int rc = start_decoders();
    if (rc) return rc;
    if (NEXUS_Playpump_Start(pump)) return 33;
    pump_started = 1;
    /* Feed what the probe already read, then the socket, as space appears in the FIFO. */
    size_t done = 0, empty = 0;
    int eof = 0;
    long drained = 0, keys_at = 0;
    while (!stopping) {
        void *buf = NULL;
        size_t room = 0;
        if (NEXUS_Playpump_GetBuffer(pump, &buf, &room)) return 34;
        if (room > empty) empty = room;
        if (http_paused || !room) { poll_keys(); sleep_ms(20); continue; }
        size_t put = 0;
        if (done < n) {
            put = n - done < room ? n - done : room;
            memcpy(buf, head + done, put);
            done += put;
        } else if (!eof) {
            ssize_t r = recv(http_fd, buf, room, MSG_DONTWAIT);
            if (r > 0) put = (size_t)r;
            else if (r == 0 || (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)) eof = 1;
        }
        if (put) {
            if (NEXUS_Playpump_WriteComplete(pump, 0, put)) return 35;
            if (now_ms() - keys_at >= 20) { keys_at = now_ms(); poll_keys(); }
            continue;
        }
        if (eof) {   /* end of the stream: finish when the FIFO has drained */
            if (room >= empty) { if (!drained) drained = now_ms(); else if (now_ms() - drained > 2000) break; }
            else drained = 0;
        }
        poll_keys();
        sleep_ms(10);
    }
    return 0;
}

/* A recording has finished when playback sits within END_NEAR_MS of the end of its index
 * for END_HOLD_MS while that end stays put and the position makes no real progress. At the
 * end of a recording, playback on the DVR replayed its last second over and over instead of
 * returning to the menu (Nov 2026). A recording still being written moves the index end, so
 * it carries on, and a pause by the viewer is left alone. */
#define END_NEAR_MS 2000
#define END_HOLD_MS 3000
static U end_last, end_pos;
static long end_since;

static int at_end(const struct status *s, long now)
{
    if (user_paused || s->last <= s->first || s->pos + END_NEAR_MS < s->last) { end_since = 0; return 0; }
    if (!end_since || s->last != end_last || s->pos > end_pos + 1000) {
        end_since = now; end_last = s->last; end_pos = s->pos;
        return 0;
    }
    return now - end_since >= END_HOLD_MS;
}

static unsigned audio_codec(const char *name)
{
    static const struct { const char *name; unsigned codec; } map[] = {
        { "mpeg", NEXUS_AudioCodec_eMpeg }, { "mp3", NEXUS_AudioCodec_eMp3 }, { "aac", NEXUS_AudioCodec_eAacAdts },
        { "aacplus", NEXUS_AudioCodec_eAacPlusLoas }, { "ac3", NEXUS_AudioCodec_eAc3 }, { "ac3plus", NEXUS_AudioCodec_eAc3Plus } };
    for (unsigned i = 0; i < sizeof map / sizeof map[0]; i++) if (!strcmp(name, map[i].name)) return map[i].codec;
    return 0;
}

int main(int argc, char **argv)
{
    const char *target = NULL, *index = NULL;
    int force_vpid = -1, force_apid = -1;
    unsigned force_acodec = 0;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "-timeshift")) timeshift = 1;
        else if (!strcmp(argv[i], "-once")) continue;
        else if (!strcmp(argv[i], "-gui") && i + 1 < argc) i++;
        else if (!strcmp(argv[i], "-video") && i + 1 < argc) force_vpid = (int)parse_uint(argv[++i], NULL);
        else if (!strcmp(argv[i], "-audio") && i + 1 < argc) force_apid = (int)parse_uint(argv[++i], NULL);
        else if (!strcmp(argv[i], "-audio_type") && i + 1 < argc) force_acodec = audio_codec(argv[++i]);
        else if (argv[i][0] == '-') { fprintf(stderr, "PLAYER_OPTION_IGNORED %s\n", argv[i]); }
        else if (!target) target = argv[i];
        else if (!index) index = argv[i];
    }
    if (!target) { fprintf(stderr, "Usage: phoenix-player [-timeshift] [-audio PID -audio_type NAME] TARGET [INDEX]\n"); return 64; }
    signal(SIGTERM, stop_signal);
    signal(SIGINT, stop_signal);
    signal(SIGPIPE, SIG_IGN);
    is_http = !strncmp(target, "http://", 7);
    static unsigned char head[2 * 1024 * 1024];
    size_t head_n = 0;
    int rc = 0;
    if (is_http) {
        http_fd = http_open(target, head, sizeof head, &head_n);
        if (http_fd < 0) return 2;
        while (!stopping && !probe_buffer(head, head_n, &av) && head_n < sizeof head) {
            ssize_t r = recv(http_fd, head + head_n, sizeof head - head_n, 0);
            if (r <= 0) break;
            head_n += (size_t)r;
        }
        av.found = av.found || probe_buffer(head, head_n, &av);
    } else {
        probe_file(target, &av);
    }
    if (force_vpid > 0) { av.vpid = (unsigned)force_vpid; if (!av.vcodec) av.vcodec = NEXUS_VideoCodec_eMpeg2; }
    if (force_apid > 0) { av.apid = (unsigned)force_apid; if (force_acodec) av.acodec = force_acodec; }
    if (!av.vpid && !av.apid) { fprintf(stderr, "PLAYER_NO_PROGRAM\n"); if (http_fd >= 0) close(http_fd); return 3; }
    fprintf(stderr, "PLAYER_MEDIA VIDEO=%u/%u AUDIO=%u/%u PCR=%u HTTP=%d TIMESHIFT=%d INDEX=%d\n",
            av.vpid, av.vcodec, av.apid, av.acodec, av.pcr, is_http, timeshift, index != NULL);
    volume_load();
    U js[WORDS(NxClient_JoinSettings)];
    memset(js, 0, sizeof js);
    NxClient_GetDefaultJoinSettings(js);
    snprintf((char *)js + NxClient_JoinSettings__name, 32, "player");
    if (NxClient_Join(js)) { fprintf(stderr, "PLAYER_JOIN_FAILED\n"); if (http_fd >= 0) close(http_fd); return 4; }
    rc = decoders();
    if (!rc) rc = is_http ? start_http(head, head_n) : start_file(target, index);
    if (rc) fprintf(stderr, "PLAYER_START_FAILED STEP=%d\n", rc);
    int pause_after = env_int("PLAYER_PAUSE_AFTER_START", 0) == 1, playing_seen = 0;
    int finish_at_end = env_int("PLAYER_FINISH_AT_END", 0) == 1, ended = 0;
    long last = 0;
    while (!rc && !is_http && !stopping && !ended && !(end_of_stream && !timeshift)) {
        poll_keys();
        long now = now_ms();
        if (now - last >= 500) {
            last = now;
            publish();
            struct status s;
            if (finish_at_end && !scrub_active && !read_status(&s) && at_end(&s, now)) {
                ended = 1;
                fprintf(stderr, "PLAYER_END_REACHED POS=%u LAST=%u\n", s.pos, s.last);
            }
            if (pause_after && !read_status(&s)) {
                playing_seen = s.state == NEXUS_PlaybackState_ePlaying && s.rate == 1000 ? playing_seen + 1 : 0;
                if (playing_seen >= 2) {
                    pause_after = 0;
                    fprintf(stderr, "PLAYER_PAUSE_AFTER_START POS=%u RC=%d\n", s.pos, NEXUS_Playback_Pause(playback));
                }
            }
        }
        sleep_ms(20);
    }
    fprintf(stderr, "PLAYER_EXIT STOP=%d END=%d RC=%d\n", (int)stopping, end_of_stream || ended, rc);
    cleanup();
    NxClient_Uninit();
    return rc ? 1 : 0;
}

#ifndef PHOENIX_PLAYER_HOST_TEST
/* Entry without Debian crt files, as the tuner manager: the stock glibc 2.18 start-up
 * path with no init/fini. r0 holds rtld_fini from the loader. */
__asm__(".text\n.global _start\n.type _start,%function\n_start:\n"
        "  mov fp, #0\n  mov lr, #0\n  pop {r1}\n  mov r2, sp\n"
        "  push {r2}\n  push {r0}\n  mov ip, #0\n  push {ip}\n"
        "  mov r3, #0\n  ldr r0, =main\n  bl __libc_start_main\n  b .\n  .ltorg\n");
#endif
