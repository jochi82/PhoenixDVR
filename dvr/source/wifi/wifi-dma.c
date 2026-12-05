/* wifi-dma: loads the box's own Broadcom Wi-Fi driver (BCM4360, wl_pcie.ko from the stock
 * firmware) and keeps the DMA memory it needs alive for as long as the driver is loaded.
 *
 *   wifi-dma MODULE.ko          (run inside the vendor chroot, after the display server)
 *
 * The driver is built for the stock kernel (4.1.20-1.9) and expects a secure DMA window that
 * the stock middleware set up first (libzebra yos_net_initWIFIDriver, M616T branch):
 *   1. join the Nexus server, allocate 0x10b0000 bytes, 4096-byte aligned;
 *   2. open that physical range to PCIe with NEXUS_Security_SetPciERestrictedRange;
 *   3. load the module with secdma_addr/secdma_size and intf_name=wlan0 (module name "wl").
 * The stock code also asks for PCIe window size enum 7, which this Nexus rejects before
 * touching hardware, so the window is left as it is (verified on the DVR, 25 Nov 2026).
 *
 * The driver uses the buffer, so this process must outlive it: SIGTERM/SIGINT unloads "wl"
 * first and frees the buffer only after the unload succeeded. Never SIGKILL it while the
 * driver is loaded. Output lines (stdout) are what phoenix-wifi waits for:
 *   JOIN=<rc>, ALLOCATE=<rc>, PCIE_RESTRICTED_RANGE=<rc>, INIT_MODULE=<rc> ERRNO=<n>,
 *   WIFI_DMA_HELD PID=<pid>, MODULE_UNLOADED
 * Based on the helper from the 25 Nov 2026 Wi-Fi investigation. */
#define _DEFAULT_SOURCE
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <signal.h>
#include <errno.h>
#include <fcntl.h>
#include <sys/syscall.h>

#if defined(__arm__)
_Static_assert(sizeof(void *) == 4, "Build for the vendor glibc 2.18 32-bit ABI");
#endif

#define DMA_SIZE 0x10b0000u
#define MODULE_MAX (8u * 1024 * 1024)

extern void NxClient_GetDefaultJoinSettings(void *);
extern int NxClient_Join(const void *);
extern void NxClient_Uninit(void);
extern void NEXUS_Memory_GetDefaultAllocationSettings(void *);
extern int NEXUS_Memory_Allocate_tagged(unsigned, const void *, void **, const char *, int);
extern void NEXUS_Memory_Free(void *);
extern unsigned NEXUS_AddrToOffset(const void *);
extern int NEXUS_Security_SetPciERestrictedRange(unsigned, unsigned, unsigned, unsigned);

static volatile sig_atomic_t stopping;
static void stop(int sig) { (void)sig; stopping = 1; }

static void *read_module(const char *name, size_t *len)
{
    FILE *f = fopen(name, "rb");
    if (!f) return NULL;
    if (fseek(f, 0, SEEK_END)) { fclose(f); return NULL; }
    long n = ftell(f);
    if (n <= 0 || (unsigned long)n > MODULE_MAX) { fclose(f); return NULL; }
    rewind(f);
    void *p = malloc((size_t)n);
    if (!p) { fclose(f); return NULL; }
    if (fread(p, 1, (size_t)n, f) != (size_t)n) { free(p); fclose(f); return NULL; }
    fclose(f);
    *len = (size_t)n;
    return p;
}

static void say(const char *line) { fputs(line, stdout); fflush(stdout); }

int main(int argc, char **argv)
{
    if (argc != 2) { fprintf(stderr, "Usage: wifi-dma MODULE.ko\n"); return 64; }
    uint32_t join[78] = {0}, allocation[2] = {0};   /* NxClient_JoinSettings 312 bytes; allocation {heap, alignment} */
    void *buffer = NULL;
    size_t length = 0;
    void *module = read_module(argv[1], &length);
    if (!module) { say("INPUT_FILES_INVALID\n"); return 2; }
    char line[160];
    NxClient_GetDefaultJoinSettings(join);
    memcpy(join, "phoenix-wifi-dma", 17);
    int rc = NxClient_Join(join);
    snprintf(line, sizeof line, "JOIN=%d\n", rc); say(line);
    if (rc) { free(module); return 3; }
    say("PCIE_WINDOW_UNCHANGED\n");
    NEXUS_Memory_GetDefaultAllocationSettings(allocation);
    allocation[1] = 4096;
    rc = NEXUS_Memory_Allocate_tagged(DMA_SIZE, allocation, &buffer, "phoenix-wifi-dma", __LINE__);
    snprintf(line, sizeof line, "ALLOCATE=%d\n", rc); say(line);
    if (rc || !buffer) { rc = 4; goto done; }
    unsigned physical = NEXUS_AddrToOffset(buffer);
    rc = NEXUS_Security_SetPciERestrictedRange(physical, 0, DMA_SIZE, 0);
    snprintf(line, sizeof line, "PCIE_RESTRICTED_RANGE=%d\n", rc); say(line);
    if (rc) { rc = 5; goto done; }
    char params[128];
    snprintf(params, sizeof params, "secdma_addr=0x%x secdma_size=0x%x intf_name=wlan0", physical, DMA_SIZE);
    signal(SIGTERM, stop); signal(SIGINT, stop); signal(SIGHUP, SIG_IGN);
    rc = (int)syscall(SYS_init_module, module, length, params);
    snprintf(line, sizeof line, "INIT_MODULE=%d ERRNO=%d\n", rc, rc ? errno : 0); say(line);
    free(module); module = NULL;
    if (rc) { rc = 6; goto done; }
    snprintf(line, sizeof line, "WIFI_DMA_HELD PID=%d\n", (int)getpid()); say(line);
    for (;;) {
        sleep(1);
        if (!stopping) continue;
        if (syscall(SYS_delete_module, "wl", O_NONBLOCK) == 0) break;
        snprintf(line, sizeof line, "UNLOAD_REFUSED ERRNO=%d KEEPING_DMA_ALIVE\n", errno); say(line);
        stopping = 0;   /* keep the memory: the driver still owns it */
    }
    say("MODULE_UNLOADED\n");
    rc = 0;
done:
    if (buffer) NEXUS_Memory_Free(buffer);
    NxClient_Uninit();
    free(module);
    return rc;
}

#ifndef PHOENIX_HOST_TEST
/* Entry without Debian crt files: the stock glibc 2.18 start-up path (as the tuner manager). */
__asm__(".text\n.global _start\n.type _start,%function\n_start:\n"
        "  mov fp, #0\n  mov lr, #0\n  pop {r1}\n  mov r2, sp\n"
        "  push {r2}\n  push {r0}\n  mov ip, #0\n  push {ip}\n"
        "  mov r3, #0\n  ldr r0, =main\n  bl __libc_start_main\n  b .\n  .ltorg\n");
#endif
