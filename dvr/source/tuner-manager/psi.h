/* Runtime PSI discovery (included by manager.c). Replaces compiled regional
 * profiles: after tuning, the session reads the PAT and PMTs from the multiplex itself
 * and opens PID channels for what it finds. Works in any DVB-T region.
 *
 * Sections are reassembled per PID (they may span TS packets). Only the
 * current_next=1 section 0 of PAT/PMT is used. Unsupported multi-section or
 * oversized tables fail discovery explicitly instead of dropping services. */

#define PSI_MAX_PROGRAMS 48
#define PSI_SECTION_MAX 1024

struct psi_section { unsigned pid, have, want, cc, active; unsigned char b[PSI_SECTION_MAX]; };
struct psi_program { unsigned sid, pmt, pcr, seen, count; unsigned short es[16]; };
struct psi_state {
    int pat_done, error; unsigned programs;
    struct psi_program prog[PSI_MAX_PROGRAMS];
    struct psi_section pat, pmt[PSI_MAX_PROGRAMS];
};

/* Feed one TS packet for `pid` into its section buffer. Returns 1 when a complete
 * section with a valid CRC is available in s->b (length s->want). */
static int psi_feed(struct psi_section *s, const unsigned char *q) {
    unsigned afc = (q[3] >> 4) & 3, at = 4;
    if (!(afc & 1)) return 0;
    if (afc & 2) at += 1 + q[4];
    if (at >= 188) return 0;
    if (q[1] & 0x40) {                     /* payload_unit_start: pointer field */
        unsigned ptr = q[at];
        at += 1 + ptr;
        if (at + 3 > 188) { s->active = 0; return 0; }
        s->have = 0; s->active = 1;
        s->want = 3 + ((((unsigned)q[at + 1] & 15) << 8) | q[at + 2]);
        if (s->want > PSI_SECTION_MAX || s->want < 12) { s->active = 0; return 0; }
    } else if (!s->active) return 0;
    unsigned n = 188 - at;
    if (n > s->want - s->have) n = s->want - s->have;
    memcpy(s->b + s->have, q + at, n);
    s->have += n;
    if (s->have < s->want) return 0;
    s->active = 0;
    return crc32_mpeg(s->b, s->want) == 0;
}

static int psi_has(const struct profile *p, unsigned pid) {
    for (unsigned i = 0; i < p->count; i++) if (p->pids[i] == pid) return 1;
    return 0;
}
static int psi_add(struct profile *p, unsigned pid) {
    if (pid >= 0x1fff || psi_has(p, pid)) return 0;
    if (p->count >= sizeof p->pids / sizeof p->pids[0]) return -1;
    p->pids[p->count++] = (unsigned short)pid;
    return 1;
}

/* Parse one packet. `want_sid` 0 = every program (whole multiplex). */
static void psi_packet(struct psi_state *st, const unsigned char *q, unsigned want_sid) {
    unsigned pid = ((unsigned)(q[1] & 31) << 8) | q[2];
    if (pid == 0 && !st->pat_done) {
        st->pat.pid = 0;
        if (!psi_feed(&st->pat, q)) return;
        const unsigned char *b = st->pat.b;
        if (b[0] != 0 || !(b[5] & 1)) return;
        if (b[6] != 0 || b[7] != 0) { st->error=1; return; }
        st->programs = 0;
        for (unsigned at = 8; at + 4 <= st->pat.want - 4 ; at += 4) {
            unsigned sid = ((unsigned)b[at] << 8) | b[at + 1];
            unsigned pmt = (((unsigned)b[at + 2] & 31) << 8) | b[at + 3];
            if (!sid) continue;                          /* NIT pointer */
            if (want_sid && sid != want_sid) continue;
            if (st->programs >= PSI_MAX_PROGRAMS) { st->error=1; return; }
            struct psi_program *g = &st->prog[st->programs];
            memset(g, 0, sizeof *g);
            g->sid = sid; g->pmt = pmt;
            st->pmt[st->programs].pid = pmt; st->pmt[st->programs].active = 0;
            st->programs++;
        }
        st->pat_done = 1;
        return;
    }
    if (!st->pat_done) return;
    for (unsigned i = 0; i < st->programs; i++) {
        struct psi_program *g = &st->prog[i];
        if (g->seen || g->pmt != pid) continue;
        if (!psi_feed(&st->pmt[i], q)) continue;
        const unsigned char *b = st->pmt[i].b;
        unsigned len = st->pmt[i].want;
        if (b[0] != 2 || !(b[5] & 1) || ((((unsigned)b[3]) << 8) | b[4]) != g->sid) continue;
        if (b[6] || b[7]) { st->error=1; return; }
        g->pcr = (((unsigned)b[8] & 31) << 8) | b[9];
        unsigned at = 12 + ((((unsigned)b[10] & 15) << 8) | b[11]);
        while (at + 5 <= len - 4 ) {
            unsigned es = (((unsigned)b[at + 1] & 31) << 8) | b[at + 2];
            unsigned info = (((unsigned)b[at + 3] & 15) << 8) | b[at + 4];
            if (g->count >= 16 || at+5+info > len-4) { st->error=1; return; }
            g->es[g->count++] = (unsigned short)es;
            at += 5 + info;
        }
        g->seen = 1;
    }
}

static int psi_all_pmts(const struct psi_state *st) {
    if (st->error || !st->pat_done || !st->programs) return 0;
    for (unsigned i = 0; i < st->programs; i++) if (!st->prog[i].seen) return 0;
    return 1;
}
