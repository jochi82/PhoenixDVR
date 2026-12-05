#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdatomic.h>
#include <string.h>
#include <errno.h>
#include <unistd.h>
#include <signal.h>
#include <time.h>
#include <pthread.h>
#include <dlfcn.h>
#include <poll.h>
#include <sys/socket.h>
#include <netinet/in.h>

#if defined(__arm__) && !defined(PHOENIX_MOCK_TEST)
_Static_assert(sizeof(time_t)==4 && sizeof(struct timespec)==8,
               "Build for the preserved glibc 2.18 32-bit time ABI");
#endif

/* New Debian headers may redirect scanf to C23 symbols absent in glibc 2.18. */
extern int legacy_sscanf(const char *,const char *,...) __asm__("__isoc99_sscanf");

/* Match the stock 32-bit ABI. */
typedef uint32_t U;
/* What one session streams. Filled at tune time from the multiplex's own PAT/PMTs
 * (psi.h), so no region-specific channel list is compiled in. sid 0 = whole multiplex. */
#define MAX_PIDS 96   /* Explicit bounded capacity; excess discovery fails. */
struct profile { U frequency; unsigned sid,pmt,count; unsigned short pids[MAX_PIDS]; };
#define SLOTS 4
#define PORT 9990
#define RECV_LIMIT 2048
/* Multiplex list found by the first-boot sweep, inside the chroot. One line per mux:
 * "<frequency_hz> <bandwidth_mhz> <name...>". /muxes.m3u is built from it. */
#ifndef MUXES_FILE
#define MUXES_FILE "/opt/tuner-manager/muxes.txt"
#endif
enum mode { MODE_SERVICE=0, MODE_MUX=1, MODE_LOCK=2 };
/* ARMv7 lock-free int accesses also make the signal/worker handoff atomic. */
_Static_assert(ATOMIC_INT_LOCK_FREE==2,"Requires lock-free atomic int");
static atomic_int stopping;
static pthread_mutex_t mu=PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed=PTHREAD_COND_INITIALIZER;
static const char *states[]={"idle","starting","streaming","closing","quarantined"};
struct slot {
    int id,fd,state,created;
    unsigned generation;
    const struct profile *profile;
    void *module;
    pthread_t thread;
    long beat;
    unsigned long long bytes;
    int last_error;
    int live;   /* dedicated live tuner session (live.h) */
    int mode;   /* enum mode */
    unsigned bandwidth;   /* MHz: 7 in Australia, 8 in most of Europe */
    unsigned pid_limit;   /* PID channels opened before NEXUS refused one (0 = none refused) */
    struct profile prof;  /* owned copy; profile points here while active */
};
static struct slot slots[SLOTS];
static int (*frontend_tune)(void *),(*frontend_lock)(void *);
static int (*parser_connect)(void *,void *);
static void (*open_defaults)(void *),(*pid_defaults)(void *),(*add_defaults)(void *);
static void (*get_settings)(void *,void *);
static int (*set_settings)(void *,const void *);
static void *(*pump_open)(U,const void *),*(*pid_open)(void *,unsigned short,const void *);
static int (*add_pid)(void *,void *,const void *),(*pump_start)(void *);
static void (*pump_stop)(void *),(*remove_all)(void *),(*pid_close)(void *),(*pump_close)(void *);
static int (*get_data)(void *,const void **,U *),(*read_complete)(void *,U);

static long tick(void) {
    struct timespec t;
    if(clock_gettime(CLOCK_MONOTONIC,&t)) _exit(71);
    return t.tv_sec;
}
static void pause_ms(long ms) {
    struct timespec t={ms/1000,(ms%1000)*1000000};
    nanosleep(&t,NULL);
}
static void stop_signal(int sig) {(void)sig;stopping=1;}
static void heartbeat(struct slot *s) {
    pthread_mutex_lock(&mu);s->beat=tick();pthread_mutex_unlock(&mu);
}
static void log_slot(const char *event,struct slot *s,int rc) {
    fprintf(stderr,"MANAGER_%s TUNER=%d GENERATION=%u FREQUENCY=%u SID=%u STATUS=%d\n",
            event,s->id+1,s->generation,s->profile?s->profile->frequency:0,
            s->profile?s->profile->sid:0,rc);
}
/* Slow/disconnected readers cannot block the other tuner workers. */
static int send_all(int fd,const void *data,size_t n,int timeout_ms) {
    const unsigned char *p=data;
    long deadline=tick()+2;
    while(n && !stopping) {
        if(tick()>deadline)return -1;
        ssize_t sent=send(fd,p,n,MSG_NOSIGNAL|MSG_DONTWAIT);
        if(sent>0){p+=sent;n-=(size_t)sent;continue;}
        if(sent<0 && errno==EINTR)continue;
        if(sent<0 && (errno==EAGAIN||errno==EWOULDBLOCK)) {
            struct pollfd q={fd,POLLOUT,0};
            if(poll(&q,1,timeout_ms)>0 && !(q.revents&(POLLERR|POLLHUP|POLLNVAL)))continue;
        }
        return -1;
    }
    return n?-1:0;
}
static void reply(int fd,int status,const char *type,const char *body,size_t size) {
    char h[256];
    int n=snprintf(h,sizeof h,"HTTP/1.1 %d %s\r\nContent-Type: %s\r\nContent-Length: %zu\r\nConnection: close\r\nCache-Control: no-store\r\n\r\n",
        status,status==200?"OK":status==503?"Service Unavailable":"Error",type,size);
    if(n>0 && n<(int)sizeof h && !send_all(fd,h,(size_t)n,100))send_all(fd,body,size,100);
}
static void error_reply(int fd,int code,const char *message) {reply(fd,code,"text/plain",message,strlen(message));}
static int gone(int fd) {
    char c;ssize_t n=recv(fd,&c,1,MSG_PEEK|MSG_DONTWAIT);
    return n==0 || (n<0 && errno!=EAGAIN && errno!=EWOULDBLOCK && errno!=EINTR);
}
static void ready_callback(void *ctx,int param){(void)ctx;(void)param;}
static U crc32_mpeg(const unsigned char *p,size_t n) {
    U crc=0xffffffffU;
    while(n--){crc^=(U)*p++<<24;for(int k=0;k<8;k++)crc=(crc<<1)^((crc&0x80000000U)?0x04c11db7U:0);}
    return crc;
}
/* Replace the multiplex PAT with one consistent with this filtered service.
 * Preserve the broadcast TSID and version. Each emitted PAT fits one packet.
 * Ignore continuation packets from the original PAT. SDT/NIT/EIT remain intact. */
static int filter_pat(unsigned char *q,const struct profile *p,unsigned *cc) {
    unsigned pid=((unsigned)(q[1]&31)<<8)|q[2];
    if(pid!=0)return 1;
    if(!(q[1]&0x40) || (q[1]&0x80))return 0;
    unsigned afc=(q[3]>>4)&3,at=4;
    if(!(afc&1))return 0;
    if(afc&2)at+=1+q[4];
    if(at>=188)return 0;
    at+=1+q[at];
    if(at+8>188 || q[at]!=0 || !(q[at+5]&1))return 0;
    unsigned char section[16]={0,0xb0,13,q[at+3],q[at+4],q[at+5],0,0,
        (unsigned char)(p->sid>>8),(unsigned char)p->sid,
        (unsigned char)(0xe0|(p->pmt>>8)),(unsigned char)p->pmt,0,0,0,0};
    U crc=crc32_mpeg(section,12);
    for(int i=0;i<4;i++)section[12+i]=(unsigned char)(crc>>(24-i*8));
    memset(q,0xff,188);q[0]=0x47;q[1]=0x40;q[2]=0;q[3]=(unsigned char)(0x10|((*cc)++&15));q[4]=0;
    memcpy(q+5,section,sizeof section);return 1;
}
#include "live.h"
#include "psi.h"
static struct psi_state psi_states[SLOTS];
/* Open PID channels for p->pids[from..count). A refused channel fails the session; an incomplete multiplex is never streamed. */
static int open_pids(struct slot *s,void *parser,void *pump,void **pid,unsigned from,const void *ps,const void *as) {
    struct profile *p=&s->prof;
    for(unsigned i=from;i<p->count;i++){
        pid[i]=pid_open(parser,p->pids[i],ps);
        if(!pid[i]||add_pid(pump,pid[i],as)){
            if(pid[i]){pid_close(pid[i]);pid[i]=NULL;}
            if(s->mode!=MODE_MUX)return -25;
            fprintf(stderr,"MANAGER_PID_LIMIT TUNER=%d OPENED=%u WANTED=%u\n",s->id+1,i,p->count);
            pthread_mutex_lock(&mu);s->pid_limit=i;pthread_mutex_unlock(&mu);
            return 10;
        }
    }
    return 0;
}
/* Return 0 for a normal unsubscribe; negative outcomes quarantine this slot.
 * Tune/no-lock failures are retryable after cleanup, never reinitialise frontend. */
static int session(struct slot *s) {
    struct profile *p=&s->prof;
    void *pump=NULL,*pid[MAX_PIDS]={0};int running=0,rc=0,headers=0;
    U os[1024]={0},ps[1024]={0},as[1024]={0},settings[1024]={0};
    U *m=s->module;
    struct psi_state *st=&psi_states[s->id];memset(st,0,sizeof *st);
    struct live_av av;struct live_dec dec;void *extra_pcr=NULL;int live_failures=0;
    memset(&av,0,sizeof av);memset(&dec,0,sizeof dec);
    if(s->live)atomic_store(&live_want,1);
    log_slot("ALLOCATE",s,0);heartbeat(s);
    m[0x38/4]=p->frequency/1000;m[0x40/4]=s->bandwidth;
    if(frontend_tune(s->module)){rc=8;goto cleanup;}
    int locked=0;
    for(int i=0;i<3 && !stopping;i++){
        heartbeat(s);int v=frontend_lock(s->module);
        if(v==1){locked=1;break;}if(v<0){rc=-10;goto cleanup;}
    }
    if(s->mode==MODE_LOCK){
        char b[96];int n=snprintf(b,sizeof b,"{\"frequency\":%u,\"bandwidth\":%u,\"locked\":%d}\n",p->frequency,s->bandwidth,locked);
        reply(s->fd,200,"application/json",b,(size_t)n);headers=1;goto cleanup;
    }
    if(!locked){rc=9;goto cleanup;}
    if(stopping||gone(s->fd))goto cleanup;
    void *parser=(void *)m[0x2c/4];
    if(!parser||parser_connect(s->module,parser)){rc=-22;goto cleanup;}
    heartbeat(s);open_defaults(os);os[2]=1024*1024;pid_defaults(ps);add_defaults(as);
    pump=pump_open(0xfefefefeU,os);if(!pump){rc=-23;goto cleanup;}
    get_settings(pump,settings);settings[1]=(U)ready_callback;settings[2]=0;settings[3]=0;
    if(set_settings(pump,settings)){rc=-24;goto cleanup;}
    /* Discovery: PAT + SI first, then the PMTs it lists, then their PCR/ES PIDs.
     * The pump is stopped while PID channels are added. Nothing is sent before this ends. */
    p->count=0;
    static const unsigned base[]={0,16,17,18,20}; /* DVB UTC (TDT/TOT). */
    for(unsigned i=0;i<sizeof base/sizeof base[0];i++)psi_add(p,base[i]);
    if((rc=open_pids(s,parser,pump,pid,0,ps,as)))goto cleanup;
    if(pump_start(pump)){rc=-26;goto cleanup;}running=1;
    int phase=0;long deadline=tick()+6,pmt_deadline=0;
    unsigned char packet[188];unsigned pending=0;
    while(phase<2 && !stopping){
        heartbeat(s);
        if(tick()>deadline){rc=10;if(rc)fprintf(stderr,"MANAGER_NO_PAT TUNER=%d\n",s->id+1);break;}
        const void *buffer=NULL;U bytes=0;
        if(get_data(pump,&buffer,&bytes)){rc=-27;goto cleanup;}
        if(bytes){
            if(!buffer||bytes>1024*1024){rc=-28;goto cleanup;}
            const unsigned char *in=buffer;
            for(U j=0;j<bytes;j++){
                if(!pending && in[j]!=0x47)continue;   /* resync during discovery only */
                packet[pending++]=in[j];
                if(pending==188){pending=0;psi_packet(st,packet,p->sid);}
            }
            if(read_complete(pump,bytes)){rc=-29;goto cleanup;}
        }
        unsigned before=p->count;
        if(phase==0 && st->pat_done){
            for(unsigned i=0;i<st->programs;i++)if(psi_add(p,st->prog[i].pmt)<0)st->error=1;
            phase=1;pmt_deadline=tick()+3;
        } else if(phase==1 && (psi_all_pmts(st) || tick()>pmt_deadline)){
            for(unsigned i=0;i<st->programs;i++)if(st->prog[i].seen){
                if(st->prog[i].pcr && psi_add(p,st->prog[i].pcr)<0)st->error=1;
                for(unsigned e=0;e<st->prog[i].count;e++)if(psi_add(p,st->prog[i].es[e])<0)st->error=1;
            }
            phase=2;
        }
        if(st->error){rc=10;goto cleanup;}
        if(p->count>before){
            pump_stop(pump);running=0;
            if((rc=open_pids(s,parser,pump,pid,before,ps,as)))goto cleanup;
            if(pump_start(pump)){rc=-26;goto cleanup;}running=1;pending=0;
        }
        if(phase<2)pause_ms(10);
    }
    if(rc)goto cleanup;
    if(st->error || !psi_all_pmts(st)){rc=10;goto cleanup;}
    if(p->sid){
        if(!st->programs||!st->prog[0].seen){rc=9;fprintf(stderr,"MANAGER_NO_SERVICE TUNER=%d SID=%u\n",s->id+1,p->sid);goto cleanup;}
        p->pmt=st->prog[0].pmt;
    }
    fprintf(stderr,"MANAGER_DISCOVERED TUNER=%d FREQUENCY=%u SID=%u PROGRAMS=%u PIDS=%u\n",s->id+1,p->frequency,p->sid,st->programs,p->count);
    const char *header="HTTP/1.1 200 OK\r\nContent-Type: video/mp2t\r\nConnection: close\r\nCache-Control: no-store\r\n\r\n";
    if(send_all(s->fd,header,strlen(header),100))goto cleanup;
    headers=1;
    pthread_mutex_lock(&mu);s->state=2;pthread_mutex_unlock(&mu);
    log_slot("STREAMING",s,0);
    unsigned char output[1316];unsigned used=0,patcc=0;pending=0;
    long last=tick(),report=last;
    unsigned long long total=0;
    while(!stopping && !gone(s->fd)) {
        heartbeat(s);long now=tick();
        if(now-last>=30){rc=-33;break;}
        const void *buffer=NULL;U bytes=0;
        if(get_data(pump,&buffer,&bytes)){rc=-27;break;}
        if(bytes){
            if(!buffer||bytes>1024*1024){rc=-28;break;}last=now;
            const unsigned char *in=buffer;
            int disconnected=0;
            for(U j=0;j<bytes;j++){
                if(!pending && in[j]!=0x47){rc=-32;break;}
                packet[pending++]=in[j];
                if(pending==188){
                    pending=0;
                    /* A single service gets a one-program PAT; a whole multiplex keeps the original. */
                    if(s->mode==MODE_MUX || filter_pat(packet,p,&patcc)){
                        if(s->live && !av.found)live_parse_pmt(packet,p->pmt,&av);
                        memcpy(output+used,packet,188);used+=188;
                        if(used==sizeof output){
                            if(send_all(s->fd,output,used,100)){disconnected=1;break;}
                            total+=used;used=0;
                        }
                    }
                }
            }
            if(rc||disconnected)break;
            if(read_complete(pump,bytes)){rc=-29;break;}
        }
        if(s->live)live_apply(&dec,&av,p,pid,&extra_pcr,parser,ps,&live_failures);
        pthread_mutex_lock(&mu);s->bytes=total;pthread_mutex_unlock(&mu);
        if(now-report>=60){log_slot("HEARTBEAT",s,0);report=now;}
        pause_ms(10);
    }
cleanup:
    pthread_mutex_lock(&mu);s->state=3;pthread_mutex_unlock(&mu);heartbeat(s);
    if(!headers && rc && !stopping)error_reply(s->fd,503,"Tuner unavailable; inspect manager status\n");
    if(dec.allocated||dec.vstarted)live_stop(&dec);
    if(extra_pcr)pid_close(extra_pcr);
    if(running)pump_stop(pump);
    if(pump)remove_all(pump);
    for(unsigned i=0;i<MAX_PIDS;i++)if(pid[i])pid_close(pid[i]);
    if(pump)pump_close(pump);
    log_slot("RELEASE",s,rc);return rc;
}
static void *worker(void *arg) {
    struct slot *s=arg;
    for(;;){
        pthread_mutex_lock(&mu);
        while(s->fd<0 && !stopping)pthread_cond_wait(&changed,&mu);
        int fd=s->fd;
        pthread_mutex_unlock(&mu);
        if(stopping && fd<0)break;
        int rc=stopping?0:session(s);
        close(fd);
        pthread_mutex_lock(&mu);
        s->fd=-1;s->last_error=rc;s->state=rc<0?4:0;s->profile=NULL;s->beat=tick();
        pthread_mutex_unlock(&mu);
        if(stopping)break;
    }
    return NULL;
}
/* DVB-T VHF/UHF only, whole kHz (the tuner module takes kHz). */
static int valid_tuning(unsigned f,unsigned bw) {
    return f>=45000000U && f<=870000000U && f%1000==0 && bw>=6 && bw<=8;
}
/* /mux/<hz>[/<bw>]   whole multiplex for Tvheadend (region-free playlist)
 * /stream/<hz>/<sid> one service, PAT rewritten (old per-service Tvheadend muxes)
 * /live/<hz>/<sid>   one service on the reserved live tuner, decoded to the screen
 * /lock/<hz>[/<bw>]  tune and report lock only (first-boot frequency sweep) */
static int parse_target(const char *path,unsigned *f,unsigned *sid,unsigned *bw,int *live,int *mode) {
    char extra;unsigned a=0,b=0;
    if(legacy_sscanf(path,"/mux/%u/%u%c",&a,&b,&extra)==2){*f=a;*bw=b;*mode=MODE_MUX;}
    else if(legacy_sscanf(path,"/mux/%u%c",&a,&extra)==1){*f=a;*mode=MODE_MUX;}
    else if(legacy_sscanf(path,"/lock/%u/%u%c",&a,&b,&extra)==2){*f=a;*bw=b;*mode=MODE_LOCK;}
    else if(legacy_sscanf(path,"/lock/%u%c",&a,&extra)==1){*f=a;*mode=MODE_LOCK;}
    else if(legacy_sscanf(path,"/live/%u/%u/%u%c",&a,&b,bw,&extra)==3){*f=a;*sid=b;*live=1;}
    else if(legacy_sscanf(path,"/live/%u/%u%c",&a,&b,&extra)==2){*f=a;*sid=b;*live=1;}
    else if(legacy_sscanf(path,"/stream/%u/%u%c",&a,&b,&extra)==2){*f=a;*sid=b;}
    else return 0;
    if(*mode==MODE_SERVICE && (*sid<1||*sid>65535))return 0;
    return valid_tuning(*f,*bw);
}
/* Build the playlist from MUXES_FILE on each request, so a new sweep needs no restart.
 * Names are reduced to printable ASCII without quotes or commas. */
static void send_playlist(int fd) {
    static char body[16384];size_t at=0;
    at+=(size_t)snprintf(body,sizeof body,"#EXTM3U\n");
    FILE *in=fopen(MUXES_FILE,"r");
    /* No sweep yet: fail rather than hand Tvheadend an empty list that would delete muxes. */
    if(!in){error_reply(fd,503,"No multiplex list yet; run the frequency sweep\n");return;}
    char approved[32],snapshot[16384];unsigned wanted=0;
    FILE *gate=fopen(MUXES_FILE ".ready","r");
    int permitted=gate && fgets(approved,sizeof approved,gate) && legacy_sscanf(approved,"%x",&wanted)==1;
    if(gate)fclose(gate);
    size_t bytes=fread(snapshot,1,sizeof snapshot,in);
    if(!permitted || bytes==sizeof snapshot || ferror(in) || crc32_mpeg((unsigned char *)snapshot,bytes)!=wanted){
        fclose(in);error_reply(fd,503,"Multiplex capacity validation pending\n");return;
    }
    rewind(in);
    char line[256];
    while(fgets(line,sizeof line,in) && at<sizeof body-512){
        unsigned f=0,bw=0;int used=0;
        if(line[0]=='#'||legacy_sscanf(line,"%u %u %n",&f,&bw,&used)<2||!valid_tuning(f,bw))continue;
        char name[96];size_t n=0;
        for(const char *c=line+used;*c && *c!='\n' && n<sizeof name-1;c++)
            if(*c>=32 && *c<127 && *c!='"' && *c!=',')name[n++]=*c;
        name[n]=0;
        if(!n)snprintf(name,sizeof name,"%u.%03u MHz",f/1000000,(f/1000)%1000);
        at+=(size_t)snprintf(body+at,sizeof body-at,"#EXTINF:-1 tvg-id=\"mux-%u\",%s\nhttp://127.0.0.1:%d/mux/%u/%u\n",f,name,PORT,f,bw);
    }
    fclose(in);
    reply(fd,200,"audio/x-mpegurl",body,at);
}
/* Front-panel LEDs. On the M616T each LED is driven by Nexus GPIOs through the vendor
 * library's own helper (yhw_gpio_setOutputValue(pin, level)); pins and pairs are from its
 * yhw_M616T_*_LED functions. 4000 and up are always-on (AON) GPIOs in its numbering.
 * Power: AON1 high = on (blue), AON0 high = standby. Internet: 48 high = on, 42 high = the
 * other colour. Recording: GPIO 38 (the vendor library calls it the IR LED; unverified). */
static int (*gpio_set)(int pin,int level);
static const int led_pins[]={38,42,48,4000,4001};
static int led_pin_allowed(int pin){for(unsigned i=0;i<sizeof led_pins/sizeof *led_pins;i++)if(led_pins[i]==pin)return 1;return 0;}
static int pin_level(int pin,int level){return gpio_set?gpio_set(pin,level):-1;}
static int pair(int off,int on,int level){int rc=pin_level(off,0);int rc2=pin_level(on,level);return rc?rc:rc2;}
/* Returns the vendor status (0 ok), -1 without the vendor helper, -2 for an unknown LED/state. */
static int led_set(const char *name,const char *state){
    if(!strcmp(name,"power")){
        if(!strcmp(state,"on"))return pair(4000,4001,1);
        if(!strcmp(state,"standby"))return pair(4001,4000,1);
        if(!strcmp(state,"off"))return pair(4000,4001,0);
    }else if(!strcmp(name,"internet")){
        if(!strcmp(state,"on"))return pair(42,48,1);
        if(!strcmp(state,"alert"))return pair(48,42,1);
        if(!strcmp(state,"off"))return pair(42,48,0);
    }else if(!strcmp(name,"recording")){
        if(!strcmp(state,"on"))return pin_level(38,1);
        if(!strcmp(state,"off"))return pin_level(38,0);
    }
    return -2;
}
static void led_request(int fd,const char *path){
    char name[16],state[16],extra;int pin,level,rc=-2;
    if(legacy_sscanf(path,"/led/%15[a-z]/%15[a-z]%c",name,state,&extra)==2)rc=led_set(name,state);
    else if(legacy_sscanf(path,"/gpio/%d/%d%c",&pin,&level,&extra)==2 && led_pin_allowed(pin) && (level==0||level==1))rc=pin_level(pin,level);
    char b[64];int n=snprintf(b,sizeof b,"LED_RESULT=%d\n",rc);
    fprintf(stderr,"LED %s RESULT=%d\n",path,rc);
    reply(fd,rc==-2?404:rc?503:200,"text/plain",b,(size_t)n);close(fd);
}
static void handle_request(int fd) {
    char request[RECV_LIMIT+1];size_t used=0;
    long deadline=tick()+3;
    while(used<RECV_LIMIT && !stopping){
        if(tick()>=deadline)break;
        struct pollfd q={fd,POLLIN,0};
        if(poll(&q,1,100)<=0){if(tick()>=deadline)break;continue;}
        ssize_t n=recv(fd,request+used,RECV_LIMIT-used,MSG_DONTWAIT);
        if(n<=0)break;
        used+=(size_t)n;request[used]=0;
        if(strstr(request,"\r\n\r\n"))break;
    }
    request[used]=0;
    char method[8],path[160],version[16];
    if(!strstr(request,"\r\n\r\n")||legacy_sscanf(request,"%7s %159s %15s",method,path,version)!=3||strcmp(method,"GET")){
        error_reply(fd,400,"GET required\n");close(fd);return;
    }
    char *query=strchr(path,'?');if(query)*query=0;   /* ?v=... lets Tvheadend force a reload */
    if(!strcmp(path,"/muxes.m3u")) {send_playlist(fd);close(fd);return;}
    if(!strcmp(path,"/status")) {
        char b[2048];size_t at=0;
        at+=(size_t)snprintf(b+at,sizeof b-at,"{\"version\":1,\"slots\":[");
        pthread_mutex_lock(&mu);
        for(int i=0;i<SLOTS;i++){
            struct slot *s=&slots[i];
            at+=(size_t)snprintf(b+at,sizeof b-at,"%s{\"tuner\":%d,\"state\":\"%s\",\"mode\":\"%s\",\"frequency\":%u,\"bandwidth\":%u,\"sid\":%u,\"pids\":%u,\"pid_limit\":%u,\"bytes\":%llu,\"error\":%d,\"generation\":%u}",
                i?",":"",i+1,states[s->state],s->mode==MODE_MUX?"mux":s->mode==MODE_LOCK?"lock":"service",
                s->profile?s->profile->frequency:0,s->bandwidth,s->profile?s->profile->sid:0,s->profile?s->profile->count:0,
                s->pid_limit,s->bytes,s->last_error,s->generation);
        }
        pthread_mutex_unlock(&mu);
        at+=(size_t)snprintf(b+at,sizeof b-at,"]}\n");reply(fd,200,"application/json",b,at);close(fd);return;
    }
    if(!strncmp(path,"/led/",5)||!strncmp(path,"/gpio/",6)){led_request(fd,path);return;}
    if(!strcmp(path,"/decode/off")){live_decode_request(fd,0);return;}
    if(!strcmp(path,"/decode/on")){live_decode_request(fd,1);return;}
    unsigned f=0,sid=0,bw=7;int live=0,mode=MODE_SERVICE;
    if(!parse_target(path,&f,&sid,&bw,&live,&mode)){error_reply(fd,404,"Unknown endpoint or invalid frequency\n");close(fd);return;}
    pthread_mutex_lock(&mu);
    /* Tuners 1-3 serve Tvheadend and the sweep; the last tuner is kept for /live. */
    for(int i=live?LIVE_SLOT:0;i<(live?SLOTS:LIVE_SLOT);i++)if(slots[i].state==0 && slots[i].fd<0){
        struct slot *s=&slots[i];
        memset(&s->prof,0,sizeof s->prof);s->prof.frequency=f;s->prof.sid=sid;s->profile=&s->prof;
        s->mode=mode;s->bandwidth=bw;s->pid_limit=0;s->fd=fd;s->state=1;s->beat=tick();s->bytes=0;s->generation++;s->live=live;
        pthread_cond_broadcast(&changed);pthread_mutex_unlock(&mu);return;
    }
    pthread_mutex_unlock(&mu);error_reply(fd,503,"All tuners busy or quarantined\n");close(fd);
}
#define RESOLVE(target,handle,name) do {*(void **)(&(target))=dlsym(handle,name);if(!(target)){fprintf(stderr,"MISSING %s\n",name);return 20;}} while(0)
__attribute__((unused)) static int manager(void *z) {   /* main() is left out of the mock tests */
    int (*init)(void);void *(*module)(int);void *expected;
    RESOLVE(init,z,"DTV_frontend_init");RESOLVE(module,z,"DTV_frontend_GetTunerModule");
    RESOLVE(frontend_tune,z,"DTV_frontend_Tune");RESOLVE(frontend_lock,z,"DTV_frontend_GetLockStatus");
    *(void **)(&gpio_set)=dlsym(z,"yhw_gpio_setOutputValue");   /* optional: front-panel LEDs */
    RESOLVE(parser_connect,z,"DTV_frontend_ConnectParserBand");expected=dlsym(z,"MXL101SF_HY_Tune");if(!expected)return 20;
    RESOLVE(open_defaults,RTLD_DEFAULT,"NEXUS_Recpump_GetDefaultOpenSettings");
    RESOLVE(pid_defaults,RTLD_DEFAULT,"NEXUS_PidChannel_GetDefaultSettings");
    RESOLVE(add_defaults,RTLD_DEFAULT,"NEXUS_Recpump_GetDefaultAddPidChannelSettings");
    RESOLVE(get_settings,RTLD_DEFAULT,"NEXUS_Recpump_GetSettings");RESOLVE(set_settings,RTLD_DEFAULT,"NEXUS_Recpump_SetSettings");
    RESOLVE(pump_open,RTLD_DEFAULT,"NEXUS_Recpump_Open");RESOLVE(pid_open,RTLD_DEFAULT,"NEXUS_PidChannel_Open");
    RESOLVE(add_pid,RTLD_DEFAULT,"NEXUS_Recpump_AddPidChannel");RESOLVE(pump_start,RTLD_DEFAULT,"NEXUS_Recpump_Start");
    RESOLVE(pump_stop,RTLD_DEFAULT,"NEXUS_Recpump_Stop");RESOLVE(remove_all,RTLD_DEFAULT,"NEXUS_Recpump_RemoveAllPidChannels");
    RESOLVE(pid_close,RTLD_DEFAULT,"NEXUS_PidChannel_Close");RESOLVE(pump_close,RTLD_DEFAULT,"NEXUS_Recpump_Close");
    RESOLVE(get_data,RTLD_DEFAULT,"NEXUS_Recpump_GetDataBuffer");RESOLVE(read_complete,RTLD_DEFAULT,"NEXUS_Recpump_DataReadComplete");
    /* Reserve listening address before hardware initialization. Loopback only. */
    int listener=socket(AF_INET,SOCK_STREAM,0);if(listener<0)return 40;
    int yes=1;setsockopt(listener,SOL_SOCKET,SO_REUSEADDR,&yes,sizeof yes);
    struct sockaddr_in address;memset(&address,0,sizeof address);
    address.sin_family=AF_INET;address.sin_port=htons(PORT);address.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    if(bind(listener,(void *)&address,sizeof address)||listen(listener,16)){close(listener);return 41;}
    alarm(60);int rc=init();fflush(NULL);if(rc){close(listener);return 5;}
    for(int i=0;i<SLOTS;i++){
        slots[i].id=i;slots[i].fd=-1;slots[i].module=module(i+1);
        U *m=slots[i].module;
        if(!m||m[0]!=1||m[0x74/4]!=(U)expected){close(listener);return 7;}
    }
    signal(SIGTERM,stop_signal);signal(SIGINT,stop_signal);signal(SIGPIPE,SIG_IGN);alarm(0);
    for(int i=0;i<SLOTS;i++){
        if(pthread_create(&slots[i].thread,NULL,worker,&slots[i])){rc=42;stopping=1;break;}
        slots[i].created=1;
    }
    if(!stopping)fprintf(stderr,"MANAGER_READY HTTP=127.0.0.1:%d TUNERS=4\n",PORT);
    while(!stopping){
        struct pollfd q={listener,POLLIN,0};int r=poll(&q,1,100);
        if(r>0 && (q.revents&POLLIN)){
            int fd=accept(listener,NULL,NULL);if(fd>=0)handle_request(fd);
        }
        pthread_mutex_lock(&mu);
        for(int i=0;i<SLOTS;i++)if(slots[i].state>=1&&slots[i].state<=3 && tick()-slots[i].beat>45){
            fprintf(stderr,"MANAGER_STALLED TUNER=%d REBOOT_REQUIRED\n",i+1);_exit(70);
        }
        pthread_mutex_unlock(&mu);
    }
    close(listener);pthread_mutex_lock(&mu);pthread_cond_broadcast(&changed);pthread_mutex_unlock(&mu);
    alarm(30);
    for(int i=0;i<SLOTS;i++)if(slots[i].created)pthread_join(slots[i].thread,NULL);
    alarm(0);return rc;
}
#ifndef PHOENIX_MOCK_TEST
/* Standalone NxClient program: it joins the display server itself, so no vendor
 * program is patched or used as a host. Layouts are from the vendor player's DWARF:
 * NxClient_JoinSettings is 312 bytes with name[32] at 0; NEXUS_FrontendAcquireSettings
 * is 16 bytes (mode at 0, 1 = by index; index at 0xc); NEXUS_FrontendCapabilities is
 * 60 bytes (qam at 4, ofdm at 0xa). */
#ifndef TUNER_LIB_DIR
#define TUNER_LIB_DIR "/opt/tuner-libs"
#endif
/* The vendor tuner library uses these without declaring them (no DT_NEEDED), so they
 * are made global first, in the order the old preload list used. */
static const char *const tuner_deps[]={"libfreetype.so.6","libpng16.so.16","libz.so.1",
    "libadpcm.so","libpolar_scbt.so","libpopt.so.0",NULL};
static void (*nx_uninit)(void);
static int nx_join(void) {
    void (*defaults)(void *);int (*join)(const void *);
    *(void **)(&defaults)=dlsym(RTLD_DEFAULT,"NxClient_GetDefaultJoinSettings");
    *(void **)(&join)=dlsym(RTLD_DEFAULT,"NxClient_Join");
    *(void **)(&nx_uninit)=dlsym(RTLD_DEFAULT,"NxClient_Uninit");
    if(!defaults||!join||!nx_uninit)return 2;
    U settings[512/4];memset(settings,0,sizeof settings);
    defaults(settings);snprintf((char *)settings,32,"tuner-manager");
    alarm(20);int rc=join(settings);alarm(0);
    return rc?3:0;
}
/* Read-only: which tuners the NEXUS server itself exposes. Does not initialise the
 * vendor tuner library, so it is safe with the manager stopped. */
static int probe_frontends(void) {
    void (*acq_defaults)(void *);void *(*acquire)(const void *);
    void (*caps)(void *,void *);void (*release)(void *);
    *(void **)(&acq_defaults)=dlsym(RTLD_DEFAULT,"NEXUS_Frontend_GetDefaultAcquireSettings");
    *(void **)(&acquire)=dlsym(RTLD_DEFAULT,"NEXUS_Frontend_Acquire");
    *(void **)(&caps)=dlsym(RTLD_DEFAULT,"NEXUS_Frontend_GetCapabilities");
    *(void **)(&release)=dlsym(RTLD_DEFAULT,"NEXUS_Frontend_Release");
    if(!acq_defaults||!acquire||!caps||!release){fprintf(stderr,"FRONTEND_API_MISSING\n");return 20;}
    int found=0;
    for(unsigned i=0;i<8;i++){
        U s[64/4];memset(s,0,sizeof s);acq_defaults(s);s[0]=1;s[0xc/4]=i;
        void *h=acquire(s);
        if(!h){printf("FRONTEND INDEX=%u ACQUIRED=0\n",i);continue;}
        unsigned char c[128];memset(c,0,sizeof c);caps(h,c);
        printf("FRONTEND INDEX=%u ACQUIRED=1 OFDM=%d QAM=%d SATELLITE=%d\n",i,c[0xa],c[4],c[7]);
        release(h);found++;
    }
    printf("FRONTEND_PROBE_DONE FOUND=%d\n",found);fflush(NULL);
    return 0;
}
int main(int argc,char **argv) {
    int probe=argc==2 && !strcmp(argv[1],"--probe-frontends");
    if(argc>1 && !probe){fprintf(stderr,"Usage: tuner-manager [--probe-frontends]\n");return 64;}
    int rc=nx_join();
    if(rc){fprintf(stderr,"NXCLIENT_JOIN_FAILED STATUS=%d\n",rc);fflush(NULL);_exit(rc);}
    if(probe){rc=probe_frontends();nx_uninit();return rc;}
    for(const char *const *d=tuner_deps;*d;d++){
        char path[96];snprintf(path,sizeof path,"%s/%s",TUNER_LIB_DIR,*d);
        if(!dlopen(path,RTLD_NOW|RTLD_GLOBAL)){fprintf(stderr,"DLOPEN_FAILED %s\n",dlerror());_exit(4);}
    }
    void *z=dlopen(TUNER_LIB_DIR "/libzebra.so",RTLD_NOW);
    if(!z){fprintf(stderr,"DLOPEN_FAILED %s\n",dlerror());_exit(4);}
    rc=manager(z);fprintf(stderr,"MANAGER_EXIT_STATUS=%d REBOOT_REQUIRED\n",rc);fflush(NULL);
    alarm(20);nx_uninit();alarm(0);_exit(rc);
}
/* Entry without Debian crt files: the stock glibc 2.18 start-up path, with no
 * init/fini (this program has no constructors). r0 holds rtld_fini from the loader. */
__asm__(".text\n.global _start\n.type _start,%function\n_start:\n"
        "  mov fp, #0\n  mov lr, #0\n  pop {r1}\n  mov r2, sp\n"
        "  push {r2}\n  push {r0}\n  mov ip, #0\n  push {ip}\n"
        "  mov r3, #0\n  ldr r0, =main\n  bl __libc_start_main\n  b .\n  .ltorg\n");
#endif
