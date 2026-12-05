/* Native Debian tests: no vendor libraries, no hardware, no eMMC access.
 * Build: gcc -DMUXES_FILE='"test-muxes.txt"' ... test-manager.c (see test.sh). */
#define PHOENIX_MOCK_TEST 1
#include "manager.c"
#ifdef NDEBUG
#error Mock tests require assertions; compile with -UNDEBUG
#endif
#include <assert.h>
#include <stdatomic.h>
static atomic_int opened,closed,fail_open,pid_opens,pid_budget,locked_value=1;
static unsigned char fake_data[188*6];
static int fake_tune(void *m){(void)m;return 0;}
static int fake_lock(void *m){(void)m;return atomic_load(&locked_value);}
static int fake_connect(void *m,void *p){(void)m;(void)p;return 0;}
static void fake_defaults(void *m){memset(m,0,64);}
static void fake_settings(void *p,void *m){(void)p;fake_defaults(m);}
static int fake_set(void *p,const void *m){(void)p;(void)m;return 0;}
static void *fake_open(U index,const void *m){
    (void)index;(void)m;
    if(atomic_exchange(&fail_open,0))return NULL;
    atomic_fetch_add(&opened,1);return (void *)1;
}
/* pid_budget > 0 makes NEXUS refuse PID channels after that many opens in a session. */
static void *fake_pid(void *p,unsigned short pid,const void *m){
    (void)p;(void)pid;(void)m;
    int n=atomic_fetch_add(&pid_opens,1)+1,b=atomic_load(&pid_budget);
    return b && n>b ? NULL : (void *)2;
}
static int fake_add(void *p,void *pid,const void *m){(void)p;(void)pid;(void)m;return 0;}
static int fake_start(void *p){(void)p;return 0;}
static void fake_destroy(void *p){(void)p;}
static void fake_close(void *p){(void)p;atomic_fetch_add(&closed,1);}
static int fake_get(void *p,const void **data,U *bytes){(void)p;*data=fake_data;*bytes=sizeof fake_data;return 0;}
static int fake_complete(void *p,U bytes){(void)p;(void)bytes;return 0;}

static void put_section(unsigned char *q,unsigned pid,const unsigned char *sec,size_t n){
    memset(q,0xff,188);q[0]=0x47;q[1]=(unsigned char)(0x40|(pid>>8));q[2]=(unsigned char)pid;q[3]=0x10;q[4]=0;
    memcpy(q+5,sec,n);
    q[6]=(unsigned char)((q[6]&0xf0)|((n-3)>>8));q[7]=(unsigned char)(n-3);
    U crc=crc32_mpeg(q+5,n-4);
    for(int i=0;i<4;i++)q[5+n-4+i]=(unsigned char)(crc>>(24-i*8));
}
/* A multiplex with two programs: 0x1234 (PMT 0x100: video 0x101 = PCR, AC-3 0x102)
 * and 0x1235 (PMT 0x110: video 0x111, MPEG audio 0x112). */
static void build_mux(void){
    static const unsigned char pat[]={0x00,0xb0,17,0x00,0x07,0xc1,0,0, 0,0,0xe0,0x10, 0x12,0x34,0xe1,0x00, 0x12,0x35,0xe1,0x10, 0,0,0,0};
    static const unsigned char pmt1[]={0x02,0xb0,23,0x12,0x34,0xc1,0,0,0xe1,0x01,0xf0,0x00,
        0x1b,0xe1,0x01,0xf0,0x00, 0x06,0xe1,0x02,0xf0,0x03,0x6a,0x01,0x00, 0,0,0,0};
    static const unsigned char pmt2[]={0x02,0xb0,18,0x12,0x35,0xc1,0,0,0xe1,0x11,0xf0,0x00,
        0x02,0xe1,0x11,0xf0,0x00, 0x03,0xe1,0x12,0xf0,0x00, 0,0,0,0};
    put_section(fake_data,0,pat,sizeof pat);
    put_section(fake_data+188,0x100,pmt1,sizeof pmt1);
    put_section(fake_data+376,0x110,pmt2,sizeof pmt2);
    for(unsigned at=564;at<sizeof fake_data;at+=188){
        memset(fake_data+at,0xff,188);fake_data[at]=0x47;fake_data[at+1]=0x01;fake_data[at+2]=0x01;fake_data[at+3]=0x10;
    }
}
static int request_path(const char *path) {
    int pair[2];assert(socketpair(AF_UNIX,SOCK_STREAM,0,pair)==0);
    char r[200];int n=snprintf(r,sizeof r,"GET %s HTTP/1.1\r\nHost: localhost\r\n\r\n",path);
    assert(write(pair[0],r,(size_t)n)==n);handle_request(pair[1]);return pair[0];
}
static void expect_http(int fd,const char *status){
    char b[4096];size_t used=0;long deadline=tick()+10;b[0]=0;
    while(used<sizeof b-1 && tick()<deadline){
        struct pollfd q={fd,POLLIN,0};
        if(poll(&q,1,100)<=0)continue;
        ssize_t n=recv(fd,b+used,sizeof b-1-used,0);if(n<=0)break;
        used+=(size_t)n;b[used]=0;
        if(strstr(b,status))return;
    }
    fprintf(stderr,"expected %s got:\n%s\n",status,b);assert(0);
}
static void wait_idle(void) {
    for(int attempts=0;attempts<1000;attempts++){
        int active=0;pthread_mutex_lock(&mu);
        for(int i=0;i<SLOTS;i++)active+=slots[i].state>=1&&slots[i].state<=3;
        pthread_mutex_unlock(&mu);if(!active)return;pause_ms(10);
    }
    assert(!"slots failed to release");
}
static void wait_streaming(int slot){
    for(int a=0;a<1000;a++){pthread_mutex_lock(&mu);int st=slots[slot].state;pthread_mutex_unlock(&mu);if(st==2)return;pause_ms(10);}
    assert(!"slot never streamed");
}
static unsigned slot_pids(int slot){pthread_mutex_lock(&mu);unsigned n=slots[slot].prof.count;pthread_mutex_unlock(&mu);return n;}

static int led_calls[8][2],led_count;
static int fake_gpio(int pin,int level){if(led_count<8){led_calls[led_count][0]=pin;led_calls[led_count][1]=level;}led_count++;return 0;}
static void test_leds(void){
    gpio_set=NULL;expect_http(request_path("/led/power/on"),"503");
    gpio_set=fake_gpio;led_count=0;
    expect_http(request_path("/led/power/standby"),"200");
    assert(led_count==2 && led_calls[0][0]==4001 && led_calls[0][1]==0 && led_calls[1][0]==4000 && led_calls[1][1]==1);
    led_count=0;expect_http(request_path("/led/power/on"),"200");
    assert(led_calls[0][0]==4000 && led_calls[0][1]==0 && led_calls[1][0]==4001 && led_calls[1][1]==1);
    led_count=0;expect_http(request_path("/led/internet/off"),"200");assert(led_count==2 && led_calls[1][1]==0);
    led_count=0;expect_http(request_path("/gpio/38/1"),"200");assert(led_count==1 && led_calls[0][0]==38);
    led_count=0;expect_http(request_path("/gpio/39/1"),"404");expect_http(request_path("/gpio/38/2"),"404");
    expect_http(request_path("/led/power/blink"),"404");assert(led_count==0);
    gpio_set=NULL;
    puts("PASS front-panel LED and GPIO endpoints");
}
int main(void) {
    /* PAT rewrite for one service keeps TSID and gets a valid CRC. */
    struct profile one={191625000,0x1234,0x100,0,{0}};
    unsigned char q[188];memset(q,0xff,sizeof q);
    q[0]=0x47;q[1]=0x40;q[2]=0;q[3]=0x10;q[4]=0;
    unsigned char original[8]={0,0xb0,13,0x12,0x34,0xc1,0,0};memcpy(q+5,original,8);
    unsigned cc=0;assert(filter_pat(q,&one,&cc)==1);
    assert(crc32_mpeg(q+5,16)==0 && q[8]==0x12 && q[9]==0x34);
    assert((((unsigned)q[13]<<8)|q[14])==one.sid);
    assert((((unsigned)(q[15]&31)<<8)|q[16])==one.pmt);
    q[1]=0;assert(filter_pat(q,&one,&cc)==0);
    puts("PASS PAT CRC, service, PMT, TSID and continuation filtering");
    test_leds();

    /* PSI discovery from packets, including a PMT section split over two packets. */
    build_mux();
    static struct psi_state st;memset(&st,0,sizeof st);
    for(int i=0;i<3;i++)psi_packet(&st,fake_data+188*i,0);
    assert(st.pat_done && st.programs==2 && psi_all_pmts(&st));
    assert(st.prog[0].sid==0x1234 && st.prog[0].pmt==0x100 && st.prog[0].pcr==0x101 && st.prog[0].count==2 && st.prog[0].es[1]==0x102);
    assert(st.prog[1].sid==0x1235 && st.prog[1].es[0]==0x111);
    memset(&st,0,sizeof st);psi_packet(&st,fake_data,0x1235);assert(st.programs==1 && st.prog[0].pmt==0x110);
    {
        unsigned char sec[300];memset(sec,0,sizeof sec);
        unsigned len=12+5*40+4;      /* 40 ES entries: spans two packets */
        sec[0]=2;sec[1]=0xb0|(unsigned char)((len-3)>>8);sec[2]=(unsigned char)(len-3);sec[3]=0x12;sec[4]=0x34;sec[5]=0xc1;
        sec[8]=0xe1;sec[9]=0x01;sec[10]=0xf0;
        for(unsigned e=0;e<40;e++){unsigned char *x=sec+12+5*e;x[0]=0x06;x[1]=0xe2;x[2]=(unsigned char)e;x[3]=0xf0;}
        U crc=crc32_mpeg(sec,len-4);for(int i=0;i<4;i++)sec[len-4+i]=(unsigned char)(crc>>(24-i*8));
        unsigned char a[188],b[188];memset(a,0xff,188);memset(b,0xff,188);
        a[0]=b[0]=0x47;a[1]=0x41;a[2]=b[2]=0x00;b[1]=0x01;a[3]=0x10;b[3]=0x11;a[4]=0;
        memcpy(a+5,sec,183);memcpy(b+4,sec+183,len-183);
        struct psi_section s;memset(&s,0,sizeof s);
        assert(psi_feed(&s,a)==0 && psi_feed(&s,b)==1 && s.want==len);
        struct psi_state oversized;memset(&oversized,0,sizeof oversized);
        psi_packet(&oversized,fake_data,0x1234);psi_packet(&oversized,a,0x1234);psi_packet(&oversized,b,0x1234);
        assert(oversized.error && !psi_all_pmts(&oversized));
        sec[20]^=1;memcpy(a+5,sec,183);memset(&s,0,sizeof s);psi_feed(&s,a);assert(psi_feed(&s,b)==0);
    }
    puts("PASS PAT/PMT discovery, single-service selection, split sections and CRC rejection");

    frontend_tune=fake_tune;frontend_lock=fake_lock;parser_connect=fake_connect;
    open_defaults=pid_defaults=add_defaults=fake_defaults;get_settings=fake_settings;set_settings=fake_set;
    pump_open=fake_open;pid_open=fake_pid;add_pid=fake_add;pump_start=fake_start;
    pump_stop=remove_all=pid_close=fake_destroy;pump_close=fake_close;get_data=fake_get;read_complete=fake_complete;
    U modules[4][64]={{0}};
    for(int i=0;i<4;i++){
        modules[i][0x2c/4]=1;slots[i].module=modules[i];slots[i].id=i;slots[i].fd=-1;
        assert(pthread_create(&slots[i].thread,NULL,worker,&slots[i])==0);
    }
    int clients[4];
    clients[0]=request_path("/stream/191625000/4660");expect_http(clients[0],"200 OK");
    wait_streaming(0);assert(slot_pids(0)==8);           /* 0,16,17,18,20 + PMT + video/PCR + audio */
    clients[1]=request_path("/mux/191625000/7");expect_http(clients[1],"200 OK");
    wait_streaming(1);assert(slot_pids(1)==11);          /* 0,16,17,18,20 + 2 PMTs + 4 ES */
    clients[2]=request_path("/mux/177500000");expect_http(clients[2],"200 OK");
    int busy=request_path("/mux/226500000");expect_http(busy,"503");close(busy);
    clients[3]=request_path("/live/191625000/4661");expect_http(clients[3],"200 OK");
    pthread_mutex_lock(&mu);assert(slots[3].live==1&&slots[3].fd>=0);pthread_mutex_unlock(&mu);
    wait_streaming(3);pthread_mutex_lock(&mu);assert(slots[3].prof.pmt==0x110);pthread_mutex_unlock(&mu);
    busy=request_path("/live/191625000/4661");expect_http(busy,"503");close(busy);
    busy=request_path("/decode/off");expect_http(busy,"decoding");close(busy);
    assert(atomic_load(&live_want)==0);
    busy=request_path("/decode/on");close(busy);
    busy=request_path("/status");expect_http(busy,"\"mode\":\"mux\"");close(busy);
    puts("PASS service and whole-multiplex streams, three Tvheadend tuners, reserved live tuner, status");
    for(int i=0;i<4;i++){close(clients[i]);}
    wait_idle();
    assert(atomic_load(&opened)==4&&atomic_load(&closed)==4);

    int fd=request_path("/lock/191625000/7");expect_http(fd,"\"locked\":1");close(fd);wait_idle();
    atomic_store(&locked_value,0);
    fd=request_path("/lock/205500000");expect_http(fd,"\"locked\":0");close(fd);wait_idle();
    fd=request_path("/mux/205500000");expect_http(fd,"503");close(fd);wait_idle();
    pthread_mutex_lock(&mu);assert(slots[0].state==0);pthread_mutex_unlock(&mu);   /* no lock is not a fault */
    atomic_store(&locked_value,1);
    fd=request_path("/stream/191625000/999");expect_http(fd,"503");close(fd);wait_idle();
    pthread_mutex_lock(&mu);assert(slots[0].state==0);pthread_mutex_unlock(&mu);   /* unknown service: retryable */
    for(const char *bad[]={"/mux/12","/mux/191625500","/mux/191625000/9","/stream/191625000/0","/nope",NULL},**b=bad;*b;b++){
        fd=request_path(*b);expect_http(fd,"404");close(fd);
    }
    puts("PASS lock probe, no-lock and unknown-service without quarantine, input validation");

    atomic_store(&pid_opens,0);atomic_store(&pid_budget,8);
    fd=request_path("/mux/191625000");expect_http(fd,"503");wait_idle();
    pthread_mutex_lock(&mu);assert(slots[0].pid_limit==8 && slots[0].state==0);pthread_mutex_unlock(&mu);
    close(fd);wait_idle();
    atomic_store(&pid_opens,0);
    fd=request_path("/stream/191625000/4661");expect_http(fd,"200 OK");close(fd);wait_idle();   /* 8 PIDs including DVB time fit */
    atomic_store(&pid_opens,0);atomic_store(&pid_budget,5);
    fd=request_path("/stream/191625000/4660");expect_http(fd,"503");close(fd);wait_idle();
    pthread_mutex_lock(&mu);int quarantined=-1;for(int i=0;i<3;i++)if(slots[i].state==4)quarantined=i;pthread_mutex_unlock(&mu);
    assert(quarantined>=0);atomic_store(&pid_budget,0);
    puts("PASS PID-channel limit: incomplete multiplex rejected, a service that cannot fit is quarantined");

    fd=request_path("/live/610166000/4660/8");expect_http(fd,"200 OK");wait_streaming(3);
    assert(modules[3][0x40/4]==8);close(fd);wait_idle();
    FILE *m=fopen("test-muxes.txt","w");assert(m);
    fputs("# sweep 2026-11-15\n191625000 7 VHF 8 Nine\n177500000 7 ABC, \"quoted\"\n12 7 bad\n226500000 9 badbw\n529500000 8\n",m);fclose(m);
    fd=request_path("/muxes.m3u");expect_http(fd,"503");close(fd);
    { char snapshot[512];FILE *in=fopen("test-muxes.txt","r");assert(in);
      size_t bytes=fread(snapshot,1,sizeof snapshot,in);fclose(in);
      FILE *ready=fopen("test-muxes.txt.ready","w");assert(ready);
      fprintf(ready,"%08x\n",crc32_mpeg((unsigned char *)snapshot,bytes));fclose(ready); }
    fd=request_path("/muxes.m3u?v=3");
    char b[4096];struct pollfd pq={fd,POLLIN,0};assert(poll(&pq,1,5000)>0);
    ssize_t n=recv(fd,b,sizeof b-1,0);assert(n>0);b[n]=0;close(fd);
    assert(strstr(b,"#EXTINF:-1 tvg-id=\"mux-191625000\",VHF 8 Nine\nhttp://127.0.0.1:9990/mux/191625000/7\n"));
    assert(strstr(b,",ABC quoted\n") && strstr(b,",529.500 MHz\nhttp://127.0.0.1:9990/mux/529500000/8\n"));
    assert(!strstr(b,"/mux/12/") && !strstr(b,"226500000"));
    remove("test-muxes.txt");remove("test-muxes.txt.ready");
    fd=request_path("/muxes.m3u");expect_http(fd,"503");close(fd);
    fd=request_path("/playlist.m3u");expect_http(fd,"404");close(fd);
    puts("PASS playlist built from the sweep file, bad lines skipped, query ignored; missing list = 503; obsolete URL = 404");

    stopping=1;pthread_mutex_lock(&mu);pthread_cond_broadcast(&changed);pthread_mutex_unlock(&mu);
    for(int i=0;i<4;i++)pthread_join(slots[i].thread,NULL);
    {
        unsigned char k[188];memset(k,0xff,sizeof k);
        static const unsigned char pmt[]={0x47,0x41,0x07,0x10,0x00, 0x02,0xb0,0x24,0x00,0x01,0xc1,0x00,0x00,0xe3,0x41,0xf0,0x00,
            0x1b,0xe3,0x41,0xf0,0x00, 0x03,0xe3,0x42,0xf0,0x00, 0x06,0xe3,0x43,0xf0,0x03,0x6a,0x01,0x00,
            0x11,0xe3,0x44,0xf0,0x00, 0,0,0,0};
        memcpy(k,pmt,sizeof pmt);struct live_av got;memset(&got,0,sizeof got);
        live_parse_pmt(k,0x107,&got);
        assert(got.found&&got.vpid==0x341&&got.vcodec==5&&got.apid==0x343&&got.acodec==7&&got.pcr==0x341);
        puts("PASS live PMT parse prefers AC-3 over HE-AAC and MPEG audio");
    }
    puts("MANAGER_MOCK_TESTS_PASSED");return 0;
}
