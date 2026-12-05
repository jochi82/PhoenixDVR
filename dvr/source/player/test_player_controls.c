#define _POSIX_C_SOURCE 200112L   /* setenv under -std=c11 */
#include <assert.h>
#include <stdlib.h>
#include <string.h>
typedef unsigned int u32;
int NEXUS_InputClient_GetCodes(void *, void *, u32, u32 *);
static u32 requested;
static int mock(void *client, void *buffer, u32 capacity, u32 *count)
{ (void)client; (void)buffer; requested=capacity; *count=capacity?1:0; return 0; }
static int skips, last_skip, skip_available;
static int mock_skip(int ms) { skips++; last_skip=ms; return 0; }
/* Mock scrubber: active only while the mock player is paused. */
static int player_paused, scrub_on, scrub_sum, commits, cancels, vols, last_vol;
static int mock_scrub(int dir) { if (!player_paused && !scrub_on) return 0; scrub_on=1; scrub_sum+=dir; return 1; }
static int mock_commit(void) { if (!scrub_on) return 0; scrub_on=0; commits++; return 1; }
static int mock_cancel(void) { if (!scrub_on) return 0; scrub_on=0; cancels++; return 1; }
static int mock_volume(int dir) { vols++; last_vol=dir; return 0; }
void *dlsym(void *handle, const char *name)
{
    (void)handle;
    if (!strcmp(name,"player_status_skip")) return skip_available ? (void *)mock_skip : 0;
    if (!strcmp(name,"player_status_scrub")) return skip_available ? (void *)mock_scrub : 0;
    if (!strcmp(name,"player_status_commit")) return skip_available ? (void *)mock_commit : 0;
    if (!strcmp(name,"player_status_cancel")) return skip_available ? (void *)mock_cancel : 0;
    if (!strcmp(name,"player_status_volume")) return skip_available ? (void *)mock_volume : 0;
    if (!strcmp(name,"player_status_user_key")) return 0;
    assert(!strcmp(name,"NEXUS_InputClient_GetCodes")); return (void *)mock;
}
static u32 key(u32 raw,u32 state,u32 type,u32 mode)
{
    u32 record[6]={1,type,0,raw,state,mode}, count=0;
    assert(!NEXUS_InputClient_GetCodes(0,record,8,&count));
    assert(count==1 && requested==1);
    assert(record[0]==1 && record[1]==type && record[4]==state && record[5]==mode);
    return record[3];
}
int main(void)
{
    setenv("PLAYER_VOLUME_KEYS", "11ee4664,12ED4664,13ec4664", 1);
    assert(key(0xc7384664,0,0,16)==0xe31cff00);
    assert(key(0xc7384664,1,0,16)==0);
    assert(key(0xc7384664,0,0,16)==0xe21dff00);
    assert(key(0x2ad54664,0,0,16)==0xa35cff00);
    assert(key(0x3ec14664,0,0,16)==0xe619ff00);
    assert(key(0x3cc34664,0,0,16)==0xa659ff00);
    assert(key(0x3dc24664,0,0,16)==0xe21dff00);
    assert(key(0x3bc44664,0,0,16)==0xe31cff00);
    /* Dedicated and navigation buttons share pause state. */
    assert(key(0x25da4664,0,0,16)==0xe21dff00);
    assert(key(0x25da4664,1,0,16)==0);
    assert(key(0x25da4664,0,0,16)==0xe31cff00);
    assert(key(0xc7384664,0,0,16)==0xe21dff00);
    assert(key(0x33cc4664,0,0,16)==0xa659ff00);
    assert(key(0x33cc4664,1,0,16)==0);
    assert(key(0x22dd4664,0,0,16)==0xe619ff00);
    assert(key(0x22dd4664,1,0,16)==0);
    assert(key(0x25da4664,0,0,16)==0xe21dff00);   /* Play after Rewind plays, not pause */
    assert(key(0x33cc4664,0,0,16)==0xa659ff00);
    assert(key(0xc7384664,0,0,16)==0xe21dff00);   /* OK after Fast-forward plays too */
    assert(key(0x32cd4664,0,0,16)==0xa35cff00);
    assert(key(0x32cd4664,1,0,16)==0);
    assert(key(0xdeadbeef,0,0,16)==0);
    /* With player-status.so loaded, Left/Right skip 30 s and send no player key. */
    skip_available=1;
    assert(key(0x3cc34664,0,0,16)==0 && skips==1 && last_skip==30000);
    assert(key(0x3ec14664,0,0,16)==0 && skips==2 && last_skip==-30000);
    assert(key(0x3ec14664,1,0,16)==0 && skips==2);           /* release ignored */
    assert(key(0x33cc4664,0,0,16)==0xa659ff00 && skips==2);  /* dedicated FF unchanged */
    assert(key(0x22dd4664,0,0,16)==0xe619ff00 && skips==2);  /* dedicated RW unchanged */
    /* Paused: arrows move the scrub target; OK commits it and plays. */
    player_paused=1;
    assert(key(0x3cc34664,0,0,16)==0 && scrub_sum==1 && skips==2);
    assert(key(0x3cc34664,0,0,16)==0 && scrub_sum==2);
    assert(key(0x3ec14664,0,0,16)==0 && scrub_sum==1);
    assert(key(0xc7384664,0,0,16)==0xe21dff00 && commits==1 && !scrub_on);
    /* Back drops the target (still paused); a second Back stops. */
    assert(key(0x3ec14664,0,0,16)==0 && scrub_on);
    assert(key(0x2ad54664,0,0,16)==0 && cancels==1);
    assert(key(0x2ad54664,0,0,16)==0xa35cff00);
    /* Up and dedicated Play also commit. */
    assert(key(0x3cc34664,0,0,16)==0);
    assert(key(0x3dc24664,0,0,16)==0xe21dff00 && commits==2);
    assert(key(0x3cc34664,0,0,16)==0);
    assert(key(0x25da4664,0,0,16)==0xe21dff00 && commits==3);
    /* Dedicated FF drops the target and fast-forwards. */
    assert(key(0x3cc34664,0,0,16)==0);
    assert(key(0x33cc4664,0,0,16)==0xa659ff00 && cancels==2);
    player_paused=0;
    /* Volume keys from PLAYER_VOLUME_KEYS go to player_status_volume, not the player. */
    assert(key(0x11ee4664,0,0,16)==0 && vols==1 && last_vol==1);
    assert(key(0x12ed4664,0,0,16)==0 && vols==2 && last_vol==-1);
    assert(key(0x13ec4664,0,0,16)==0 && vols==3 && last_vol==0);
    assert(key(0x13ec4664,1,0,16)==0 && vols==3);
    skip_available=0;
    assert(key(0x11ee4664,0,0,16)==0 && vols==3);   /* swallowed without the helper too */
    assert(key(0x1234,0,6,16)==0x1234);
    assert(key(0x1234,0,0,4)==0x1234);
    return 0;
}
