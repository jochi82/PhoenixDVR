/* player-livefile.so: preload for the vendor play app when it plays the live TV pause
 * buffer (/media/timeshift/live.ts + live.nav, both still growing).
 *
 * Problem (the DVR, 12-13 Nov 2026): near the end of a growing file the player reads to
 * the end, then waits several seconds before reading again, so playback within ~5 s of
 * live stutters every ~4 s. Changing timeshiftingSettings.endOfStreamGap did not help.
 *
 * libnexus reads files through libc (open64, read, readv, lseek64, __fxstat64), so these
 * calls can be wrapped here. With PLAYER_LIVE_BLOCK=1 a short read on a buffer file does
 * not return early: it waits (20 ms steps, up to PLAYER_LIVE_WAIT_MS, default 1500) for the
 * file to grow, so the player keeps streaming instead of reaching end of file.
 * PLAYER_LIVE_NAV_EXTRA=<bytes> makes lseek64(SEEK_END) on live.nav report that much more
 * than is on disk, so index bounds stay ahead of playback (reads there then wait too).
 * Calls on all other files are passed straight through. Logs LIVEFILE_* lines to stderr.
 */
typedef unsigned int u32;
typedef unsigned long size_t;
typedef long ssize_t;
typedef long long off64_t;
struct iovec { void *iov_base; size_t iov_len; };

extern void *dlsym(void *, const char *);
extern int fprintf(void *, const char *, ...);
extern char *getenv(const char *);
extern int usleep(u32);
extern void *stderr;
#define NEXT ((void *)-1) /* RTLD_NEXT */

#define MAX_FD 256
static unsigned char kind[MAX_FD];   /* 0 other, 1 live.ts, 2 live.nav */
static int block = -1, wait_ms = 1500, logs;
static off64_t nav_extra;

static int env_int(const char *name, int dflt)
{
    const char *s = getenv(name);
    int v = 0;
    if (!s || *s < '0' || *s > '9') return dflt;
    while (*s >= '0' && *s <= '9' && v < 100000000) v = v * 10 + (*s++ - '0');
    return v;
}

static void setup(void)
{
    if (block >= 0) return;
    block = env_int("PLAYER_LIVE_BLOCK", 0) == 1;
    wait_ms = env_int("PLAYER_LIVE_WAIT_MS", 1500);
    nav_extra = env_int("PLAYER_LIVE_NAV_EXTRA", 0);
    fprintf(stderr, "LIVEFILE BLOCK=%d WAIT_MS=%d NAV_EXTRA=%d\n", block, wait_ms, (int)nav_extra);
}

static int ends_with(const char *s, const char *tail)
{
    const char *a = s, *b = tail;
    while (*a) a++;
    while (*b) b++;
    while (b > tail) { if (a == s || *--a != *--b) return 0; }
    return 1;
}

static int tracked(int fd) { return fd >= 0 && fd < MAX_FD ? kind[fd] : 0; }

int open64(const char *path, int flags, int mode)
{
    typedef int (*open_fn)(const char *, int, int);
    static open_fn real;
    int fd;
    if (!real) real = (open_fn)dlsym(NEXT, "open64");
    if (!real) return -1;
    setup();
    fd = real(path, flags, mode);
    if (fd >= 0 && fd < MAX_FD) {
        kind[fd] = 0;
        if (path && ends_with(path, "/media/timeshift/live.ts")) kind[fd] = 1;
        else if (path && ends_with(path, "/media/timeshift/live.nav")) kind[fd] = 2;
        if (kind[fd]) fprintf(stderr, "LIVEFILE OPEN FD=%d KIND=%d\n", fd, kind[fd]);
    }
    return fd;
}

int close(int fd)
{
    typedef int (*close_fn)(int);
    static close_fn real;
    if (!real) real = (close_fn)dlsym(NEXT, "close");
    if (fd >= 0 && fd < MAX_FD) kind[fd] = 0;
    return real ? real(fd) : -1;
}

ssize_t read(int fd, void *buf, size_t n)
{
    typedef ssize_t (*read_fn)(int, void *, size_t);
    static read_fn real;
    ssize_t got, r;
    int waited = 0;
    if (!real) real = (read_fn)dlsym(NEXT, "read");
    if (!real) return -1;
    got = real(fd, buf, n);
    if (!tracked(fd) || block != 1 || got < 0 || (size_t)got >= n) return got;
    while ((size_t)got < n && waited < wait_ms) {
        usleep(20000);
        waited += 20;
        r = real(fd, (char *)buf + got, n - (size_t)got);
        if (r < 0) break;
        got += r;
    }
    if (logs < 20 && waited) { logs++; fprintf(stderr, "LIVEFILE WAIT KIND=%d MS=%d GOT=%ld OF=%lu\n", kind[fd], waited, got, n); }
    return got;
}

ssize_t readv(int fd, const struct iovec *iov, int count)
{
    typedef ssize_t (*readv_fn)(int, const struct iovec *, int);
    static readv_fn real;
    ssize_t got, want = 0, r;
    int i, waited = 0;
    if (!real) real = (readv_fn)dlsym(NEXT, "readv");
    if (!real) return -1;
    got = real(fd, iov, count);
    if (!tracked(fd) || block != 1 || got < 0 || count <= 0 || count > 64) return got;
    for (i = 0; i < count; i++) want += (ssize_t)iov[i].iov_len;
    while (got < want && waited < wait_ms) {
        /* Continue into the first buffer that is not yet full. */
        ssize_t skip = got;
        usleep(20000);
        waited += 20;
        for (i = 0; i < count && skip >= (ssize_t)iov[i].iov_len; i++) skip -= (ssize_t)iov[i].iov_len;
        if (i >= count) break;
        r = read(fd, (char *)iov[i].iov_base + skip, iov[i].iov_len - (size_t)skip);  /* waits itself */
        if (r <= 0) break;
        got += r;
    }
    return got;
}

off64_t lseek64(int fd, off64_t offset, int whence)
{
    typedef off64_t (*seek_fn)(int, off64_t, int);
    static seek_fn real;
    off64_t r;
    static int seek_logs;
    if (!real) real = (seek_fn)dlsym(NEXT, "lseek64");
    if (!real) return -1;
    r = real(fd, offset, whence);
    if (whence == 2 && r >= 0 && tracked(fd) == 2 && nav_extra > 0 && offset == 0) {
        if (seek_logs < 5) { seek_logs++; fprintf(stderr, "LIVEFILE NAV_END REAL=%lld EXTRA=%lld\n", r, nav_extra); }
        r += nav_extra;
        real(fd, r, 0);   /* keep the file position consistent with what we report */
    }
    return r;
}

/* Only counted, to learn whether the player sizes the files with fstat. */
int __fxstat64(int ver, int fd, void *st)
{
    typedef int (*stat_fn)(int, int, void *);
    static stat_fn real;
    static int stat_logs;
    if (!real) real = (stat_fn)dlsym(NEXT, "__fxstat64");
    if (!real) return -1;
    if (tracked(fd) && stat_logs < 5) { stat_logs++; fprintf(stderr, "LIVEFILE FSTAT KIND=%d\n", kind[fd]); }
    return real(ver, fd, st);
}
