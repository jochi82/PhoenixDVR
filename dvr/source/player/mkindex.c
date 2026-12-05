/* mkindex: build a Broadcom NAV index for a Tvheadend MPEG-TS recording, using the
 * software indexer inside the vendor libnexus.so (tsindex_* feeding BNAV_Indexer_*),
 * so the vendor play app gets real trick modes:  play -gui off rec.ts rec.nav
 *
 *   mkindex input.ts output.nav [video_pid]
 *   mkindex -follow input.ts output.nav [video_pid]
 *
 * -follow (timeshift, 12 Nov 2026): the input is still being written (live TV buffer or a
 * recording in progress). At end of file it waits for more data and keeps indexing, so the
 * NAV file grows with the recording and `play -timeshift` gets trick modes on it. Only whole
 * 188-byte packets are fed. It exits after FOLLOW_IDLE_MS with no growth, or when killed.
 *
 * There are no public headers for this SDK (7252 SDK 17.1). The structures below were
 * recovered from the library's own code (11-12 Nov 2026); see the field comments.
 * Built against the vendor glibc 2.18 with our own _start (no Debian crt files), and run
 * inside /data/nexus-loader-test-v1. It needs no NEXUS server connection.
 */
typedef unsigned int u32;
typedef unsigned short u16;
typedef unsigned char u8;
typedef unsigned long size_t;

extern int open(const char *, int, ...);
extern long read(int, void *, size_t);
extern long write(int, const void *, size_t);
extern int close(int);
extern int fsync(int);
extern void exit(int);
extern int printf(const char *, ...);
extern int fflush(void *);   /* stdout is a file when run by the menu: flush progress lines */
extern int *__errno_location(void);
/* ARM O_LARGEFILE: recordings are often over 2 GB, which plain open() rejects (EOVERFLOW). */
#define O_LARGEFILE_ARM 0400000
extern long strtol(const char *, char **, int);
extern int usleep(u32);
extern char *getenv(const char *);
extern int strcmp(const char *, const char *);
extern int BKNI_Init(void);
extern int BDBG_Init(void);

/* tsindex_settings: 0x20 bytes. tsindex_settings_init sets 0x0c=0x41, 0x10=4,
 * 0x14=0xb0, 0x16=0xb8, 0x1c=188. tsindex_reset_ex copies all 0x20 bytes, requires
 * 0x1c in 188..204 and 0x0c of 0x41 or -1. The flush routine calls
 * cb(entry, 1, entry_bytes, fp) and builds 6-word (0x18 byte) entries when 0x10 == 6. */
struct tsindex_settings {
    long (*cb)(const void *entries, size_t count, size_t entry_bytes, void *fp); /* 0x00 */
    void *fp;            /* 0x04 */
    u16 pid;             /* 0x08 compared with each packet's PID */
    u8 pad0a[2];         /* 0x0a */
    int version;         /* 0x0c default 0x41 */
    int entry_words;     /* 0x10 default 4; 6 = six-word SCT entries */
    u16 start_code_lo;   /* 0x14 default 0xb0 */
    u16 start_code_hi;   /* 0x16 default 0xb8 */
    int is_avc;          /* 0x18 collects NAL bytes after start codes, indexes RAI */
    int packet_size;     /* 0x1c default 188 */
};
/* BNAV_Indexer_Settings: 0x38 bytes. Defaults set 0x08, 0x0c and 0x10 to 2 and
 * 0x1c to 0x500000. BNAV_Indexer_Reset requires 0x00 and 0x04 non-null and 0x08 == 2,
 * and for video type 0x1b requires 0x0c == 3. Entries are written by
 * cb(entry, 1, bytes, fp) and the return value must equal bytes (fwrite style).
 * StampEntry: 0x18 == 1 takes timestamps from PTS (PTS / 45 = ms); 0 with byte 0x14
 * clear uses the wall clock, which would be wrong for offline indexing. */
struct bnav_settings {
    long (*write_cb)(const void *p, size_t one, size_t bytes, void *fp); /* 0x00 */
    void *fp;            /* 0x04 */
    int sct_version;     /* 0x08 must be 2 */
    int nav_version;     /* 0x0c 3 for AVC */
    int video_type;      /* 0x10 2 MPEG-2, 0x1b AVC */
    u8 flag14;           /* 0x14 */
    u8 pad15[3];
    int timestamp_mode;  /* 0x18 1 = PTS based */
    int max_frame;       /* 0x1c default 0x500000 */
    u8 rest[0x18];       /* 0x20..0x37 left at defaults */
};
extern void tsindex_settings_init(struct tsindex_settings *);
extern void *tsindex_allocate_ex(struct tsindex_settings *);
extern long tsindex_feed(void *, const void *, long);
extern void tsindex_free(void *);
extern void BNAV_Indexer_GetDefaultSettings(struct bnav_settings *);
extern int BNAV_Indexer_Open(void **, struct bnav_settings *);
extern long BNAV_Indexer_Feed(void *, const void *, long);
extern void BNAV_Indexer_Close(void *);

static int out_fd;
static unsigned long entries_fed, bytes_written, sct_calls;
static unsigned long pictures[8], seq_headers, gop_headers, extensions, pes_headers, other_codes, other_entries;
static u8 buf[188 * 2048];
#define FOLLOW_POLL_US 200000
#define FOLLOW_IDLE_MS 60000
static int follow;

static long write_nav(const void *p, size_t one, size_t bytes, void *fp)
{
    const u8 *c = p;
    size_t done = 0;
    (void)one; (void)fp;
    while (done < bytes) {
        long n = write(out_fd, c + done, bytes - done);
        if (n <= 0) return (long)done;
        done += (size_t)n;
    }
    bytes_written += bytes;
    return (long)bytes;
}

/* tsindex calls this fwrite-style: (data, 1, bytes, fp). For AVC each call carries one
 * 24-byte entry, but for MPEG-2 a call can carry several, and feeding only one per call gave
 * an empty index (ABC SD, 14 Nov 2026). Feed every whole 6-word entry in the call. */
static long feed_indexer(const void *entries, size_t count, size_t entry_bytes, void *indexer)
{
    size_t total = count * entry_bytes, n = total / 24;
    sct_calls++;
    if (!n) return 0;
    {   /* statistics for diagnosis: start codes and MPEG-2 picture types seen */
        const u32 *w = entries;
        size_t i;
        for (i = 0; i < n; i++, w += 6) {
            u32 sc = w[2] >> 24;
            if (((const u8 *)w)[3] != 0) { other_entries++; continue; }
            if (sc == 0x00) pictures[(w[2] >> 11) & 7]++;
            else if (sc == 0xb3) seq_headers++;
            else if (sc == 0xb8) gop_headers++;
            else if (sc == 0xb5) extensions++;
            else if (sc >= 0xe0 && sc <= 0xef) pes_headers++;
            else other_codes++;
        }
    }
    entries_fed += n;
    return BNAV_Indexer_Feed(indexer, entries, (long)n);
}

/* Find the first video PID from PAT/PMT in the first few MB. Returns 0 if not found. */
static int find_video(int fd, int *type)
{
    int pmt = -1, i;
    long n = read(fd, buf, sizeof buf);
    for (i = 0; i + 188 <= n; i += 188) {
        const u8 *p = buf + i;
        int pid, off, sec;
        if (p[0] != 0x47 || !(p[1] & 0x40)) continue;
        pid = ((p[1] & 0x1f) << 8) | p[2];
        off = 4;
        if (p[3] & 0x20) off += 1 + p[4];
        if (off >= 188) continue;
        off += 1 + p[off];               /* pointer field */
        if (off + 12 > 188) continue;
        sec = ((p[off + 1] & 0x0f) << 8) | p[off + 2];
        if (pid == 0 && p[off] == 0x00 && pmt < 0) {
            int j;
            for (j = off + 8; j + 4 <= off + 3 + sec - 4 && j + 4 <= 188; j += 4) {
                int prog = (p[j] << 8) | p[j + 1];
                if (prog) { pmt = ((p[j + 2] & 0x1f) << 8) | p[j + 3]; break; }
            }
        } else if (pid == pmt && p[off] == 0x02) {
            int j = off + 12 + (((p[off + 10] & 0x0f) << 8) | p[off + 11]);
            int end = off + 3 + sec - 4;
            if (end > 188) end = 188;
            for (; j + 5 <= end; j += 5 + (((p[j + 3] & 0x0f) << 8) | p[j + 4])) {
                if (p[j] == 0x1b || p[j] == 0x02) {
                    *type = p[j];
                    return ((p[j + 1] & 0x1f) << 8) | p[j + 2];
                }
            }
        }
    }
    return 0;
}

static int run(int argc, char **argv)
{
    struct tsindex_settings ts;
    struct bnav_settings nav;
    void *indexer = 0, *tsi;
    int in, pid, type = 0x1b;
    unsigned long long total = 0;
    long n;
    int waited = 0;
    if (argc > 1 && !strcmp(argv[1], "-follow")) { follow = 1; argc--; argv++; }
    if (argc < 3) { printf("usage: mkindex [-follow] input.ts output.nav [video_pid]\n"); return 2; }
    for (;;) {
        in = open(argv[1], O_LARGEFILE_ARM /* O_RDONLY */);
        if (in < 0 && !follow) { printf("MKINDEX_ERROR open input ERRNO=%d\n", *__errno_location()); return 1; }
        pid = in < 0 ? 0 : argc > 3 ? (int)strtol(argv[3], 0, 0) : find_video(in, &type);
        if (in >= 0) close(in);
        /* A just-started buffer may not hold a PMT yet: keep looking for up to 30 s. */
        if (pid > 0 || !follow || waited >= 30000) break;
        usleep(FOLLOW_POLL_US);
        waited += FOLLOW_POLL_US / 1000;
    }
    if (pid <= 0 || pid >= 0x1fff) { printf("MKINDEX_ERROR no video pid found\n"); return 1; }
    printf("MKINDEX_VIDEO PID=0x%x TYPE=0x%x\n", pid, type);
    fflush(0);

    out_fd = open(argv[2], 01 | 0100 | 01000 | O_LARGEFILE_ARM /* O_WRONLY|O_CREAT|O_TRUNC */, 0644);
    if (out_fd < 0) { printf("MKINDEX_ERROR open output ERRNO=%d\n", *__errno_location()); return 1; }
    BKNI_Init();
    BDBG_Init();

    BNAV_Indexer_GetDefaultSettings(&nav);
    nav.write_cb = write_nav;
    nav.fp = &out_fd;
    nav.video_type = type;
    nav.nav_version = type == 0x1b ? 3 : nav.nav_version;
    nav.timestamp_mode = 1;
    /* MPEG-2: BNAV_Indexer_completeFrameAux drops a frame and resets its "seen an I-frame"
     * state whenever (offset - frame start) exceeds max_frame (0x1c, default 5 MB). ABC SD
     * gave an empty index from 5 MB of live buffer (14 Nov 2026), so allow the full 28-bit
     * size the entry can hold. */
    if (type == 0x02) nav.max_frame = 0x0fffffff;
    /* Test overrides (14 Nov 2026, MPEG-2 investigation). */
    if (getenv("MKINDEX_NAV")) nav.nav_version = (int)strtol(getenv("MKINDEX_NAV"), 0, 0);
    if (getenv("MKINDEX_TSMODE")) nav.timestamp_mode = (int)strtol(getenv("MKINDEX_TSMODE"), 0, 0);
    printf("MKINDEX_NAV_SETTINGS SCT=%d NAV=%d TYPE=0x%x TSMODE=%d MAXFRAME=%d\n", nav.sct_version, nav.nav_version,
           nav.video_type, nav.timestamp_mode, nav.max_frame);
    if (BNAV_Indexer_Open(&indexer, &nav) || !indexer) { printf("MKINDEX_ERROR BNAV_Indexer_Open\n"); return 1; }

    tsindex_settings_init(&ts);
    ts.cb = feed_indexer;
    ts.fp = indexer;
    ts.pid = (u16)pid;
    ts.entry_words = 6;
    /* AVC needs every start code (NAL units). For MPEG-2 the full range crowds out the
     * sequence/GOP headers the NAV indexer needs (ABC SD: SEQ=0 GOP=0, empty index, 14 Nov
     * 2026), so MPEG-2 keeps tsindex's own default range 0xb0-0xb8 (plus pictures). */
    if (type == 0x1b) {
        ts.start_code_lo = 0x00;
        ts.start_code_hi = 0xff;
    }
    if (getenv("MKINDEX_SCLO")) ts.start_code_lo = (u16)strtol(getenv("MKINDEX_SCLO"), 0, 0);
    if (getenv("MKINDEX_SCHI")) ts.start_code_hi = (u16)strtol(getenv("MKINDEX_SCHI"), 0, 0);
    ts.is_avc = type == 0x1b;
    tsi = tsindex_allocate_ex(&ts);
    if (!tsi) { printf("MKINDEX_ERROR tsindex_allocate_ex\n"); return 1; }

    in = open(argv[1], O_LARGEFILE_ARM);
    if (in < 0) { printf("MKINDEX_ERROR reopen input ERRNO=%d\n", *__errno_location()); return 1; }
    if (!follow) {
        while ((n = read(in, buf, sizeof buf)) > 0) {
            tsindex_feed(tsi, buf, n);
            total += (unsigned long long)n;
        }
    } else {
        /* Growing file: feed whole packets, keep any partial packet for the next read. */
        long have = 0, whole, i;
        int idle = 0;
        printf("MKINDEX_FOLLOW\n");
        fflush(0);
        while (idle < FOLLOW_IDLE_MS) {
            n = read(in, buf + have, sizeof buf - (size_t)have);
            if (n < 0) break;
            if (n == 0) { usleep(FOLLOW_POLL_US); idle += FOLLOW_POLL_US / 1000; continue; }
            idle = 0;
            have += n;
            whole = have - have % 188;
            if (whole) {
                tsindex_feed(tsi, buf, whole);
                total += (unsigned long long)whole;
                have -= whole;
                for (i = 0; i < have; i++) buf[i] = buf[whole + i];
            }
        }
        printf("MKINDEX_FOLLOW_IDLE\n");
    }
    close(in);
    tsindex_free(tsi);
    BNAV_Indexer_Close(indexer);
    fsync(out_fd);
    close(out_fd);
    printf("MKINDEX_STATS I=%lu P=%lu B=%lu PIC_OTHER=%lu SEQ=%lu GOP=%lu EXT=%lu PES=%lu OTHER_SC=%lu OTHER_ENTRIES=%lu\n",
           pictures[1], pictures[2], pictures[3], pictures[0] + pictures[4] + pictures[5] + pictures[6] + pictures[7],
           seq_headers, gop_headers, extensions, pes_headers, other_codes, other_entries);
    printf("MKINDEX_DONE TS_BYTES=%llu SCT_CALLS=%lu SCT_ENTRIES=%lu NAV_BYTES=%lu\n", total, sct_calls, entries_fed, bytes_written);
    return bytes_written ? 0 : 1;
}

int mkindex_main(int argc, char **argv) { exit(run(argc, argv)); return 0; }

/* Minimal entry point: argc at [sp], argv at sp+4. libc is already initialised by the
 * dynamic loader before control reaches here. */
__asm__(".text\n.global _start\n.type _start,%function\n_start:\n"
        "  mov fp, #0\n  mov lr, #0\n  ldr r0, [sp]\n  add r1, sp, #4\n"
        "  bl mkindex_main\n  b .\n");
