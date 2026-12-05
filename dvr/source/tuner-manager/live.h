/* Dedicated live tuner (tuner 4), included by manager.c. Added 14 Nov 2026.
 *
 * GET /live/<frequency>/<sid> uses the last tuner only. Like /stream it returns the
 * service as MPEG-TS (the HTML menu records it as the live pause buffer), and while the
 * connection is open it also decodes the service straight to the screen: tuner -> parser
 * band -> PID channels -> NEXUS simple video/audio decoders with a PCR STC, as the stock
 * UI's Ag_dvb_play did. GET /decode/off releases the decoders (so the vendor play app can
 * use them for the paused buffer) and /decode/on takes them back; both wait up to 3 s and
 * answer {"decoding":0|1}. /stream requests use tuners 1-3 only.
 *
 * Structure layouts are from the DWARF of the preserved play binary (7252 SDK 17.1):
 *   NxClient_AllocSettings 40 B: simpleVideoDecoder 0x0, simpleAudioDecoder 0x4, surfaceClient 0xc
 *   NxClient_AllocResults 332 B: surfaceClient[16].id 0x0, simpleVideoDecoder[16].id 0x40,
 *                                simpleAudioDecoder.id 0x80
 *   NxClient_ConnectSettings 1936 B: simpleVideoDecoder[0] {id 0x0, surfaceClientId 0x4,
 *                                windowId 0x8}, simpleAudioDecoder.id 0x500
 *   NEXUS_SimpleStcChannelSettings 64 B: mode 0x0 (ePcr 0), modeSettings.pcr.pidChannel 0x4
 *   NEXUS_SimpleVideoDecoderStartSettings 80 B: settings.pidChannel 0x0, settings.codec 0x8
 *   NEXUS_SimpleAudioDecoderStartSettings 136 B: primary.pidChannel 0x0, primary.codec 0x4
 *   NEXUS_VideoCodec: Mpeg2 2, H264 5, H265 19.  NEXUS_AudioCodec: Mpeg 1, AacAdts 3,
 *   AacPlusLoas 5, Ac3 7, Ac3Plus 8.
 * MPEG audio is chosen last: it plays silent through this box's HDMI path (ABC, 12 Nov).
 * The decoder functions are looked up at run time; when absent (host tests) the live
 * tuner still streams, it just does not decode.
 */
#define LIVE_SLOT (SLOTS - 1)
static atomic_int live_want = 1;   /* decoders wanted on the live tuner */
static atomic_int live_decoding;   /* decoders currently running */

struct live_av { unsigned vpid, vcodec, apid, acodec, arank, pcr; int found; };

/* Parse a PMT carried in one packet (true for every profile here). */
static void live_parse_pmt(const unsigned char *q, unsigned pmt, struct live_av *av) {
    unsigned pid = ((unsigned)(q[1] & 31) << 8) | q[2];
    if (pid != pmt || !(q[1] & 0x40)) return;
    unsigned afc = (q[3] >> 4) & 3, at = 4;
    if (!(afc & 1)) return;
    if (afc & 2) at += 1u + q[4];
    if (at >= 188) return;
    at += 1u + q[at];
    if (at + 12 > 188 || q[at] != 2) return;
    unsigned len = ((unsigned)(q[at + 1] & 15) << 8) | q[at + 2];
    unsigned end = at + 3 + len - 4;
    if (end > 188) end = 188;
    unsigned pcr = ((unsigned)(q[at + 8] & 31) << 8) | q[at + 9];
    unsigned j = at + 12 + (((unsigned)(q[at + 10] & 15) << 8) | q[at + 11]);
    struct live_av out = {0, 0, 0, 0, 0, pcr, 0};
    while (j + 5 <= end) {
        unsigned type = q[j], es = ((unsigned)(q[j + 1] & 31) << 8) | q[j + 2];
        unsigned info = ((unsigned)(q[j + 3] & 15) << 8) | q[j + 4];
        unsigned vcodec = type == 0x02 ? 2 : type == 0x1b ? 5 : type == 0x24 ? 19 : 0;
        unsigned acodec = 0, rank = 0;   /* higher rank preferred */
        if (type == 0x87) { acodec = 8; rank = 5; }
        else if (type == 0x81) { acodec = 7; rank = 4; }
        else if (type == 0x11) { acodec = 5; rank = 3; }
        else if (type == 0x0f) { acodec = 3; rank = 2; }
        else if (type == 0x03 || type == 0x04) { acodec = 1; rank = 1; }
        else if (type == 0x06) {
            for (unsigned d = j + 5; d + 2 <= j + 5 + info && d + 2 <= end; d += 2u + q[d + 1]) {
                if (q[d] == 0x7a) { acodec = 8; rank = 5; }
                else if (q[d] == 0x6a && rank < 4) { acodec = 7; rank = 4; }
                else if (q[d] == 0x7c && rank < 3) { acodec = 5; rank = 3; }
            }
        }
        /* ISO 639 descriptor audio_type 2/3 = hearing/visually impaired (audio description,
         * ABC HD's AAC and ABC SD's second MPEG track): any main track wins over them. */
        if (acodec) {
            int described = 0;
            for (unsigned d = j + 5; d + 2 <= j + 5 + info && d + 2 <= end; d += 2u + q[d + 1])
                if (q[d] == 0x0a && q[d + 1] >= 4 && d + 6 <= end && (q[d + 5] == 2 || q[d + 5] == 3)) described = 1;
            rank += described ? 0 : 10;
        }
        if (vcodec && !out.vpid) { out.vpid = es; out.vcodec = vcodec; }
        if (acodec && rank > out.arank) { out.apid = es; out.acodec = acodec; out.arank = rank; }
        j += 5 + info;
    }
    if (out.vpid) { out.found = 1; *av = out; }
}

/* Vendor decoder API, resolved once. */
static void (*nx_alloc_defaults)(void *), (*nx_connect_defaults)(void *), (*nx_free)(const void *);
static int (*nx_alloc)(const void *, void *), (*nx_connect)(const void *, unsigned *);
static void (*nx_disconnect)(unsigned);
static void *(*sc_acquire)(unsigned), *(*sc_window)(void *, unsigned);
static void (*sc_release)(void *), (*sc_release_window)(void *);
static void *(*vdec_acquire)(unsigned), *(*adec_acquire)(unsigned);
static void (*vdec_release)(void *), (*adec_release)(void *);
static void (*vdec_defaults)(void *), (*adec_defaults)(void *);
static int (*vdec_start)(void *, const void *), (*adec_start)(void *, const void *);
static void (*vdec_stop)(void *), (*adec_stop)(void *);
static int (*vdec_stc)(void *, void *), (*adec_stc)(void *, void *);
static void (*adec_get)(void *, void *);
static int (*adec_set)(void *, const void *);
static void *(*stc_create)(const void *);
static void (*stc_destroy)(void *), (*stc_get)(void *, void *);
static int (*stc_set)(void *, const void *);
static int live_resolved;   /* 0 not tried, 1 ok, -1 unavailable */

#define LIVE_SYM(target, name) do { *(void **)(&(target)) = dlsym(RTLD_DEFAULT, name); \
    if (!(target)) { fprintf(stderr, "LIVE_MISSING %s\n", name); live_resolved = -1; return -1; } } while (0)
static int live_resolve(void) {
    if (live_resolved) return live_resolved > 0 ? 0 : -1;
    LIVE_SYM(nx_alloc_defaults, "NxClient_GetDefaultAllocSettings"); LIVE_SYM(nx_alloc, "NxClient_Alloc");
    LIVE_SYM(nx_free, "NxClient_Free"); LIVE_SYM(nx_connect_defaults, "NxClient_GetDefaultConnectSettings");
    LIVE_SYM(nx_connect, "NxClient_Connect"); LIVE_SYM(nx_disconnect, "NxClient_Disconnect");
    LIVE_SYM(sc_acquire, "NEXUS_SurfaceClient_Acquire"); LIVE_SYM(sc_release, "NEXUS_SurfaceClient_Release");
    LIVE_SYM(sc_window, "NEXUS_SurfaceClient_AcquireVideoWindow");
    LIVE_SYM(sc_release_window, "NEXUS_SurfaceClient_ReleaseVideoWindow");
    LIVE_SYM(vdec_acquire, "NEXUS_SimpleVideoDecoder_Acquire"); LIVE_SYM(vdec_release, "NEXUS_SimpleVideoDecoder_Release");
    LIVE_SYM(adec_acquire, "NEXUS_SimpleAudioDecoder_Acquire"); LIVE_SYM(adec_release, "NEXUS_SimpleAudioDecoder_Release");
    LIVE_SYM(vdec_defaults, "NEXUS_SimpleVideoDecoder_GetDefaultStartSettings");
    LIVE_SYM(adec_defaults, "NEXUS_SimpleAudioDecoder_GetDefaultStartSettings");
    LIVE_SYM(vdec_start, "NEXUS_SimpleVideoDecoder_Start"); LIVE_SYM(adec_start, "NEXUS_SimpleAudioDecoder_Start");
    LIVE_SYM(vdec_stop, "NEXUS_SimpleVideoDecoder_Stop"); LIVE_SYM(adec_stop, "NEXUS_SimpleAudioDecoder_Stop");
    LIVE_SYM(vdec_stc, "NEXUS_SimpleVideoDecoder_SetStcChannel"); LIVE_SYM(adec_stc, "NEXUS_SimpleAudioDecoder_SetStcChannel");
    LIVE_SYM(stc_create, "NEXUS_SimpleStcChannel_Create"); LIVE_SYM(stc_destroy, "NEXUS_SimpleStcChannel_Destroy");
    LIVE_SYM(stc_get, "NEXUS_SimpleStcChannel_GetSettings"); LIVE_SYM(stc_set, "NEXUS_SimpleStcChannel_SetSettings");
    LIVE_SYM(adec_get, "NEXUS_SimpleAudioDecoder_GetSettings"); LIVE_SYM(adec_set, "NEXUS_SimpleAudioDecoder_SetSettings");
    live_resolved = 1;
    return 0;
}

struct live_dec {
    int allocated, connected, vstarted, astarted;
    unsigned connect;
    U alloc[332 / 4];
    void *video, *audio, *stc, *sc, *window;
};

static void live_stop(struct live_dec *d) {
    if (d->astarted) adec_stop(d->audio);
    if (d->vstarted) vdec_stop(d->video);
    if (d->audio) adec_stc(d->audio, NULL);
    if (d->video) vdec_stc(d->video, NULL);
    if (d->stc) stc_destroy(d->stc);
    if (d->audio) adec_release(d->audio);
    if (d->video) vdec_release(d->video);
    if (d->connected) nx_disconnect(d->connect);
    if (d->window) sc_release_window(d->window);
    if (d->sc) sc_release(d->sc);
    if (d->allocated) nx_free(d->alloc);
    memset(d, 0, sizeof *d);
    atomic_store(&live_decoding, 0);
    fprintf(stderr, "LIVE_DECODE_STOPPED\n");
}

/* The simple audio decoder is a server object: settings a previous client left (the
 * vendor play app's volume add-on muted it or scaled its matrices, 14 Nov 2026) stay on it
 * and silenced every decoded (PCM) channel until reboot. Put unity volume and unmute back.
 * NEXUS_SimpleAudioDecoderSettings (1464 B, DWARF): primary/secondary/description
 * NEXUS_AudioDecoderSettings at 0x0/0x1c8/0x390, each volumeMatrix[8][8] int32 at +0xb0
 * (0x800000 = unity) and muted at +0x1b0. */
static void live_audio_defaults(void *audio) {
    static U st[1464 / 4 + 8];
    static const unsigned part[3] = {0, 0x1c8, 0x390};
    memset(st, 0, sizeof st);
    adec_get(audio, st);
    for (int k = 0; k < 3; k++) {
        int32_t *matrix = (int32_t *)((unsigned char *)st + part[k] + 0xb0);
        for (int i = 0; i < 8; i++) for (int j = 0; j < 8; j++) matrix[i * 8 + j] = i == j ? 0x800000 : 0;
        ((unsigned char *)st)[part[k] + 0x1b0] = 0;
    }
    fprintf(stderr, "LIVE_AUDIO_DEFAULTS RC=%d\n", adec_set(audio, st));
}

/* vpid/apid/pcr are PID channel handles; apid may be NULL (no usable audio). */
static int live_start(struct live_dec *d, const struct live_av *av, void *vpid, void *apid, void *pcr) {
    U as[40 / 4], cs[1936 / 4], ss[64 / 4], vs[80 / 4], au[136 / 4];
    int step = 0;
    if (live_resolve()) return -1;
    memset(d, 0, sizeof *d);
    nx_alloc_defaults(as); as[0] = 1; as[1] = apid ? 1 : 0; as[3] = 1;
    step = 1; if (nx_alloc(as, d->alloc)) goto fail;
    d->allocated = 1;
    unsigned scid = d->alloc[0], vid = d->alloc[0x40 / 4], aid = d->alloc[0x80 / 4];
    step = 2; d->sc = sc_acquire(scid); if (!d->sc) goto fail;
    d->window = sc_window(d->sc, 0);
    nx_connect_defaults(cs); cs[0] = vid; cs[1] = scid; cs[2] = 0; if (apid) cs[0x500 / 4] = aid;
    step = 3; if (nx_connect(cs, &d->connect)) goto fail;
    d->connected = 1;
    step = 4; d->video = vdec_acquire(vid); if (!d->video) goto fail;
    if (apid) { d->audio = adec_acquire(aid); if (!d->audio) apid = NULL; else live_audio_defaults(d->audio); }
    step = 5; d->stc = stc_create(NULL); if (!d->stc) goto fail;
    stc_get(d->stc, ss); ss[0] = 0; ss[1] = (U)(uintptr_t)pcr;
    step = 6; if (stc_set(d->stc, ss)) goto fail;
    step = 7; if (vdec_stc(d->video, d->stc)) goto fail;
    if (d->audio && adec_stc(d->audio, d->stc)) apid = NULL;
    vdec_defaults(vs); vs[0] = (U)(uintptr_t)vpid; vs[2] = av->vcodec;
    step = 8; if (vdec_start(d->video, vs)) goto fail;
    d->vstarted = 1;
    if (apid && d->audio) {
        adec_defaults(au); au[0] = (U)(uintptr_t)apid; au[1] = av->acodec;
        if (!adec_start(d->audio, au)) d->astarted = 1;
    }
    atomic_store(&live_decoding, 1);
    fprintf(stderr, "LIVE_DECODE_STARTED VIDEO=%u/%u AUDIO=%u/%u STARTED=%d PCR=%u\n",
            av->vpid, av->vcodec, av->apid, av->acodec, d->astarted, av->pcr);
    return 0;
fail:
    fprintf(stderr, "LIVE_DECODE_FAILED STEP=%d\n", step);
    live_stop(d);
    return -1;
}

/* Find the PID channel opened for `pid` among the session's channels. */
static void *live_channel(const struct profile *p, void *const *pid, unsigned want) {
    for (unsigned i = 0; i < p->count; i++) if (p->pids[i] == want) return pid[i];
    return NULL;
}

/* Called from the live session loop after each batch: bring the decoders in line with
 * live_want. Returns 0; decoder trouble never stops the buffer stream. */
static int live_apply(struct live_dec *d, const struct live_av *av, const struct profile *p, void *const *pid,
                      void **extra_pcr, void *parser, const void *pid_settings, int *failures) {
    int want = atomic_load(&live_want);
    int on = d->vstarted;
    if (want && !on && av->found && *failures < 3) {
        void *v = live_channel(p, pid, av->vpid), *a = av->apid ? live_channel(p, pid, av->apid) : NULL;
        void *pcr = live_channel(p, pid, av->pcr);
        if (!pcr && !*extra_pcr && av->pcr && av->pcr < 0x1fff) *extra_pcr = pid_open(parser, (unsigned short)av->pcr, pid_settings);
        if (!pcr) pcr = *extra_pcr;
        if (!v || !pcr) { (*failures)++; fprintf(stderr, "LIVE_NO_PID_CHANNEL VIDEO=%u PCR=%u\n", av->vpid, av->pcr); return 0; }
        if (live_start(d, av, v, a, pcr)) (*failures)++;
    } else if (!want && on) {
        live_stop(d);
    }
    return 0;
}

static void live_decode_request(int fd, int want) {
    atomic_store(&live_want, want);
    for (int i = 0; i < 60 && !stopping && atomic_load(&live_decoding) != want; i++) pause_ms(50);
    char b[64];
    int n = snprintf(b, sizeof b, "{\"decoding\":%d}\n", atomic_load(&live_decoding));
    reply(fd, 200, "application/json", b, (size_t)n);
    close(fd);
}
