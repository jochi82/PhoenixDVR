/* Host tests for phoenix-player.c: stream probe, number/URL parsing, remote handling and
 * trick-speed ladder, with the vendor API replaced by fakes. No hardware.
 *   gcc -std=c11 -Wall -Wextra -Werror -UNDEBUG -o test-phoenix-player test_phoenix_player.c && ./test-phoenix-player */
#define PHOENIX_PLAYER_HOST_TEST 1
#define main player_main
#include "phoenix-player.c"
#undef main
#ifdef NDEBUG
#error Host tests require assertions
#endif
#include <assert.h>

static U fake_pos, fake_first, fake_last, fake_state = NEXUS_PlaybackState_ePlaying;
static int fake_rate = 1000, seeks, last_seek = -1, tricks, last_trick, plays, pauses, reject_trick;
static U fake_audio[WORDS(NEXUS_SimpleAudioDecoderSettings)];

/* Fakes for every vendor function the player links against. */
void NxClient_GetDefaultJoinSettings(void *p) { memset(p, 0, NxClient_JoinSettings_SIZE); }
int NxClient_Join(const void *p) { (void)p; return 0; }
void NxClient_Uninit(void) {}
void NxClient_GetDefaultAllocSettings(void *p) { memset(p, 0, NxClient_AllocSettings_SIZE); }
int NxClient_Alloc(const void *a, void *r) { (void)a; memset(r, 0, NxClient_AllocResults_SIZE); return 0; }
void NxClient_Free(const void *p) { (void)p; }
void NxClient_GetDefaultConnectSettings(void *p) { memset(p, 0, NxClient_ConnectSettings_SIZE); }
int NxClient_Connect(const void *p, unsigned *id) { (void)p; *id = 1; return 0; }
void NxClient_Disconnect(unsigned id) { (void)id; }
void *NEXUS_SurfaceClient_Acquire(unsigned id) { (void)id; return (void *)1; }
void NEXUS_SurfaceClient_Release(void *p) { (void)p; }
void *NEXUS_SurfaceClient_AcquireVideoWindow(void *p, unsigned i) { (void)p; (void)i; return (void *)1; }
void NEXUS_SurfaceClient_ReleaseVideoWindow(void *p) { (void)p; }
void *NEXUS_SimpleVideoDecoder_Acquire(unsigned id) { (void)id; return (void *)1; }
void NEXUS_SimpleVideoDecoder_Release(void *p) { (void)p; }
void NEXUS_SimpleVideoDecoder_GetDefaultStartSettings(void *p) { memset(p, 0, NEXUS_SimpleVideoDecoderStartSettings_SIZE); }
int NEXUS_SimpleVideoDecoder_Start(void *p, const void *s) { (void)p; (void)s; return 0; }
void NEXUS_SimpleVideoDecoder_Stop(void *p) { (void)p; }
int NEXUS_SimpleVideoDecoder_SetStcChannel(void *p, void *s) { (void)p; (void)s; return 0; }
void *NEXUS_SimpleAudioDecoder_Acquire(unsigned id) { (void)id; return (void *)1; }
void NEXUS_SimpleAudioDecoder_Release(void *p) { (void)p; }
void NEXUS_SimpleAudioDecoder_GetDefaultStartSettings(void *p) { memset(p, 0, NEXUS_SimpleAudioDecoderStartSettings_SIZE); }
int NEXUS_SimpleAudioDecoder_Start(void *p, const void *s) { (void)p; (void)s; return 0; }
void NEXUS_SimpleAudioDecoder_Stop(void *p) { (void)p; }
int NEXUS_SimpleAudioDecoder_SetStcChannel(void *p, void *s) { (void)p; (void)s; return 0; }
void NEXUS_SimpleAudioDecoder_GetSettings(void *p, void *s) { (void)p; memcpy(s, fake_audio, NEXUS_SimpleAudioDecoderSettings_SIZE); }
int NEXUS_SimpleAudioDecoder_SetSettings(void *p, const void *s) { (void)p; memcpy(fake_audio, s, NEXUS_SimpleAudioDecoderSettings_SIZE); return 0; }
void *NEXUS_SimpleStcChannel_Create(const void *p) { (void)p; return (void *)1; }
void NEXUS_SimpleStcChannel_Destroy(void *p) { (void)p; }
void NEXUS_SimpleStcChannel_GetSettings(void *p, void *s) { (void)p; memset(s, 0, NEXUS_SimpleStcChannelSettings_SIZE); }
int NEXUS_SimpleStcChannel_SetSettings(void *p, const void *s) { (void)p; (void)s; return 0; }
int NEXUS_SimpleStcChannel_SetRate(void *p, unsigned a, unsigned b) { (void)p; (void)a; (void)b; return 0; }
void *NEXUS_Playpump_Open(unsigned i, const void *s) { (void)i; (void)s; return (void *)1; }
void NEXUS_Playpump_Close(void *p) { (void)p; }
void NEXUS_Playpump_GetSettings(void *p, void *s) { (void)p; memset(s, 0, NEXUS_PlaypumpSettings_SIZE); }
int NEXUS_Playpump_SetSettings(void *p, const void *s) { (void)p; (void)s; return 0; }
void NEXUS_Playpump_GetDefaultOpenPidChannelSettings(void *s) { memset(s, 0, NEXUS_PlaypumpOpenPidChannelSettings_SIZE); }
void *NEXUS_Playpump_OpenPidChannel(void *p, unsigned pid, const void *s) { (void)p; (void)pid; (void)s; return (void *)1; }
int NEXUS_Playpump_ClosePidChannel(void *p, void *c) { (void)p; (void)c; return 0; }
int NEXUS_Playpump_Start(void *p) { (void)p; return 0; }
void NEXUS_Playpump_Stop(void *p) { (void)p; }
int NEXUS_Playpump_GetBuffer(void *p, void **b, size_t *n) { (void)p; *b = NULL; *n = 0; return 0; }
int NEXUS_Playpump_WriteComplete(void *p, size_t a, size_t b) { (void)p; (void)a; (void)b; return 0; }
void *NEXUS_Playback_Create(void) { return (void *)1; }
void NEXUS_Playback_Destroy(void *p) { (void)p; }
void NEXUS_Playback_GetSettings(void *p, void *s) { (void)p; memset(s, 0, NEXUS_PlaybackSettings_SIZE); }
int NEXUS_Playback_SetSettings(void *p, const void *s) { (void)p; (void)s; return 0; }
void NEXUS_Playback_GetDefaultPidChannelSettings(void *s) { memset(s, 0, NEXUS_PlaybackPidChannelSettings_SIZE); }
void *NEXUS_Playback_OpenPidChannel(void *p, unsigned pid, const void *s) { (void)p; (void)pid; (void)s; return (void *)1; }
void NEXUS_Playback_CloseAllPidChannels(void *p) { (void)p; }
int NEXUS_Playback_Start(void *p, void *f, const void *s) { (void)p; (void)f; (void)s; return 0; }
void NEXUS_Playback_Stop(void *p) { (void)p; }
int NEXUS_Playback_GetStatus(void *p, void *s)
{
    (void)p;
    memset(s, 0, NEXUS_PlaybackStatus_SIZE);
    AT32(s, NEXUS_PlaybackStatus__position) = fake_pos;
    AT32(s, NEXUS_PlaybackStatus__state) = fake_state;
    AT32(s, NEXUS_PlaybackStatus__trickModeSettings__rate) = (U)fake_rate;
    AT32(s, NEXUS_PlaybackStatus__first) = fake_first;
    AT32(s, NEXUS_PlaybackStatus__last) = fake_last;
    return 0;
}
int NEXUS_Playback_Play(void *p) { (void)p; plays++; fake_rate = 1000; fake_state = NEXUS_PlaybackState_ePlaying; return 0; }
int NEXUS_Playback_Pause(void *p) { (void)p; pauses++; fake_rate = 0; fake_state = NEXUS_PlaybackState_ePaused; return 0; }
int NEXUS_Playback_Seek(void *p, U pos) { (void)p; seeks++; last_seek = (int)pos; fake_pos = pos; return 0; }
void NEXUS_Playback_GetDefaultTrickModeSettings(void *s) { memset(s, 0, NEXUS_PlaybackTrickModeSettings_SIZE); }
int NEXUS_Playback_TrickMode(void *p, const void *s)
{
    (void)p;
    int rate = (int)AT32(s, NEXUS_PlaybackTrickModeSettings__rate);
    if (reject_trick && (rate > 20000 || rate < -20000)) return 1;
    tricks++; last_trick = rate; fake_rate = rate; fake_state = NEXUS_PlaybackState_eTrickMode;
    return 0;
}
void *NEXUS_FilePlay_OpenPosix(const char *a, const char *b) { (void)a; (void)b; return (void *)1; }
void NEXUS_FilePlay_Close(void *p) { (void)p; }
void *NEXUS_InputClient_Acquire(unsigned id) { (void)id; return NULL; }
void NEXUS_InputClient_Release(void *p) { (void)p; }
int NEXUS_InputClient_GetCodes(void *p, void *c, unsigned n, unsigned *got) { (void)p; (void)c; (void)n; *got = 0; return 0; }

static void put_section(unsigned char *q, unsigned pid, const unsigned char *sec, size_t n)
{
    memset(q, 0xff, 188);
    q[0] = 0x47; q[1] = (unsigned char)(0x40 | (pid >> 8)); q[2] = (unsigned char)pid; q[3] = 0x10; q[4] = 0;
    memcpy(q + 5, sec, n);
    q[6] = (unsigned char)((q[6] & 0xf0) | ((n - 3) >> 8)); q[7] = (unsigned char)(n - 3);
}

int main(void)
{
    /* Probe: PAT -> PMT 0x100: H.264 0x101, MPEG 0x102, AC-3 audio description 0x103. */
    static unsigned char ts[188 * 4];
    static const unsigned char pat[] = { 0x00, 0xb0, 13, 0, 1, 0xc1, 0, 0, 0x12, 0x34, 0xe1, 0x00, 0, 0, 0, 0 };
    static const unsigned char pmt[] = { 0x02, 0xb0, 0, 0x12, 0x34, 0xc1, 0, 0, 0xe1, 0x01, 0xf0, 0x00,
        0x1b, 0xe1, 0x01, 0xf0, 0x00,
        0x03, 0xe1, 0x02, 0xf0, 0x00,
        0x06, 0xe1, 0x03, 0xf0, 0x09, 0x6a, 0x01, 0x00, 0x0a, 0x04, 'e', 'n', 'g', 0x03,
        0, 0, 0, 0 };
    memset(ts, 0xff, sizeof ts);
    put_section(ts, 0, pat, sizeof pat);
    put_section(ts + 188, 0x100, pmt, sizeof pmt);
    struct media m;
    memset(&m, 0, sizeof m);
    assert(probe_buffer(ts, sizeof ts, &m) == 1);
    assert(m.vpid == 0x101 && m.vcodec == NEXUS_VideoCodec_eH264 && m.pcr == 0x101);
    assert(m.apid == 0x102 && m.acodec == NEXUS_AudioCodec_eMpeg);   /* main track beats described AC-3 */
    memset(&m, 0, sizeof m);
    assert(probe_buffer(ts + 188, 188, &m) == 0);   /* no PAT: nothing chosen */
    puts("PASS probe: PAT/PMT, main audio over audio description");

    const char *end;
    assert(parse_uint("0x1fF", &end) == 0x1ff && *end == 0);
    assert(parse_uint("1234 1", &end) == 1234 && *end == ' ');
    assert(audio_codec("ac3plus") == NEXUS_AudioCodec_eAc3Plus && audio_codec("aacplus") == NEXUS_AudioCodec_eAacPlusLoas);
    unsigned char body[64];
    size_t got;
    assert(http_open("http://10.0.0.1:9992/x.ts", body, sizeof body, &got) == -1);   /* loopback only */
    assert(http_open("http://127.0.0.1:99999/x.ts", body, sizeof body, &got) == -1);
    assert(http_open("http://127.0.0.1:9992/a b", body, sizeof body, &got) == -1);
    puts("PASS parsing: numbers, audio names, loopback-only URLs");

    playback = (void *)1; playback_started = 1;
    handle_key(K_FF); assert(last_trick == 2000);
    handle_key(K_FF); assert(last_trick == 5000);
    handle_key(K_RW); assert(last_trick == -2000);   /* direction change restarts at x2 */
    for (int i = 0; i < 8; i++) handle_key(K_RW);
    assert(last_trick == -80000 && level == -STEPS);
    handle_key(K_PLAY); assert(fake_rate == 1000 && level == 0);   /* Play after RW plays, not pause */
    handle_key(K_PLAY); assert(fake_state == NEXUS_PlaybackState_ePaused);   /* then toggles */
    handle_key(K_PLAY); assert(fake_rate == 1000 && fake_state == NEXUS_PlaybackState_ePlaying);
    handle_key(K_FF); handle_key(K_OK); assert(fake_rate == 1000 && level == 0);   /* OK after FF too */
    reject_trick = 1;
    for (int i = 0; i < 5; i++) handle_key(K_FF);
    assert(last_trick == 20000 && level == 4);   /* x50 rejected: stays at x20 */
    reject_trick = 0;
    puts("PASS trick ladder x2..x80, direction change, rejected speed kept");

    fake_pos = 100000;
    handle_key(K_RIGHT); assert(last_seek == 130000 && fake_rate == 1000);   /* skip ends FF */
    handle_key(K_LEFT); assert(last_seek == 100000);
    fake_pos = 10000; handle_key(K_LEFT); assert(last_seek == 0);
    puts("PASS Left/Right skip 30 s while playing, clamped at 0, back to normal speed");

    fake_pos = 600000; handle_key(K_DOWN); assert(fake_state == NEXUS_PlaybackState_ePaused);
    int before = seeks;
    handle_key(K_RIGHT); handle_key(K_RIGHT);
    assert(scrub_active && scrub_target == 660000 && seeks == before);   /* paused: target only */
    handle_key(K_BACK); assert(!scrub_active && !stopping);               /* Back drops the target */
    handle_key(K_LEFT); handle_key(K_OK);
    assert(last_seek == 570000 && fake_state == NEXUS_PlaybackState_ePlaying);
    handle_key(K_BACK); assert(stopping);
    puts("PASS paused scrub: move, cancel with Back, commit with OK; Back stops");

    stopping = 0;
    /* Live buffer: targets stay 3 s inside the buffered range, so the seek is not refused. */
    timeshift = 1; fake_first = 20000; fake_last = 100000; fake_pos = 90000;
    handle_key(K_DOWN); handle_key(K_RIGHT); assert(scrub_target == 97000);
    handle_key(K_OK); assert(last_seek == 97000);
    fake_pos = 40000; handle_key(K_LEFT); assert(last_seek == 20000);
    timeshift = 0; fake_first = fake_last = 0;
    puts("PASS live buffer: scrub and skip clamped to the buffered range");

    audio = (void *)1;
    vol_keys[0] = 0x11; vol_keys[1] = 0x12; vol_keys[2] = 0x13;
    vol_level = 20;
    handle_key(0x12); handle_key(0x12);
    int32_t *matrix = (int32_t *)((unsigned char *)fake_audio + ADEC_MATRIX);
    assert(vol_level == 18 && matrix[0] == volumes[18] && matrix[1] == 0 && matrix[9] == volumes[18]);
    handle_key(0x13); assert(vol_muted && AT8(fake_audio, ADEC_MUTED) == 1 && AT8(fake_audio, ADEC_PART + ADEC_MUTED) == 1);
    handle_key(0x11); assert(!vol_muted && vol_level == 19);
    puts("PASS volume keys: 2 dB steps on all decoder outputs, mute toggle");

    /* End of a recording: looping over the last second still finishes after END_HOLD_MS. */
    struct status es = { .pos = 99000, .first = 0, .last = 100000 };
    user_paused = 0; end_since = 0;
    assert(!at_end(&es, 10000));
    es.pos = 99800; assert(!at_end(&es, 11000));
    es.pos = 99100; assert(!at_end(&es, 12500));
    es.pos = 99600; assert(at_end(&es, 13000));
    end_since = 0; es.pos = 50000; assert(!at_end(&es, 20000)); assert(!at_end(&es, 30000));   /* mid-way */
    es.pos = 99000; assert(!at_end(&es, 31000));
    es.last = 101000; assert(!at_end(&es, 33000));   /* still recording: the index end moves */
    es.last = 102000; es.pos = 100500; assert(!at_end(&es, 36500));
    user_paused = 1; end_since = 0; es.pos = 101500;
    assert(!at_end(&es, 40000)); assert(!at_end(&es, 50000));   /* the viewer paused near the end */
    user_paused = 0;
    puts("PASS end of recording: a replayed last second ends playback, growing or paused does not");
    puts("PHOENIX_PLAYER_HOST_TESTS_PASSED");
    return 0;
}
