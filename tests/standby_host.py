"""Exercise the firmware's actual idle WebSocket callback and promotion loop with a virtual clock."""
from pathlib import Path
import subprocess
import tempfile

code = (Path(__file__).resolve().parents[1] / "main/duplex.c").read_text()
callback = code[code.index("static void on_ws("):code.index("static bool send_text(")]
park = code[code.index("static uint32_t park("):code.index("static uint32_t run_session(")]
stubs = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
enum { WEBSOCKET_EVENT_ERROR, WEBSOCKET_EVENT_DISCONNECTED, WEBSOCKET_EVENT_DATA,
       AGENT, LOCAL, MAX_MESSAGE=512, wake_worker=1 };
typedef struct {
    int op_code, payload_offset, data_len, payload_len, fin;
    const char *data_ptr;
} esp_websocket_event_data_t;
typedef int esp_event_base_t;
typedef int esp_websocket_client_handle_t;
static int active_provider, checks, opens, events;
static atomic_bool failed, standby_ack, standby_requested;
static atomic_uint socket_epoch, live;
static char wire[MAX_MESSAGE], cert[1];
static size_t used;
static void receive_event(uint32_t epoch) { assert(epoch==live && epoch); events++; }
static int64_t clock_ms;
static int64_t now_ms(void) { return clock_ms; }
#define pdMS_TO_TICKS(ms) (ms)
enum scenario { WAKE, RECHECK, EARLY, SWITCH, OTA, EXPIRY, DROP, NO_ACK, STALE, NO_NET, CANCEL };
static enum scenario scenario;
static bool control_updating(void) { return scenario==OTA && clock_ms>=1000; }
static const char *ops_voice_visit(char *url, size_t n) {
    return scenario==EXPIRY && clock_ms>=1000 ? NULL : cert;
}
static bool esp_websocket_client_is_connected(int ws) { return scenario!=NO_NET && clock_ms>=200; }
'''
transport = r'''
static int64_t due;
static void deliver(const char *msg) {
    int n = strlen(msg);
    esp_websocket_event_data_t d={1,0,5,n,0,msg};
    on_ws(NULL,0,WEBSOCKET_EVENT_DATA,&d);
    d.payload_offset=5; d.data_len=n-5; d.fin=1; d.data_ptr+=5;
    on_ws(NULL,0,WEBSOCKET_EVENT_DATA,&d);
}
static void advance(int ms) {
    clock_ms+=ms;
    assert(clock_ms<30000);
    if (due && clock_ms>=due) {
        due=0;
        deliver("{\"type\":\"standby.ready\"}");
    }
    if (scenario==EARLY && clock_ms>=100) live=7;
    if (scenario==DROP && clock_ms>=1000) on_ws(NULL,0,WEBSOCKET_EVENT_DISCONNECTED,NULL);
    if (scenario==CANCEL && clock_ms>=1000) standby_requested=false;
    if (scenario==SWITCH && clock_ms>=1000) { active_provider=LOCAL; live=7; }
    if (scenario==WAKE && clock_ms>=1000) { standby_requested=false; live=7; }
    if ((scenario==RECHECK || scenario==STALE) && clock_ms>=13000) live=7;
}
static bool send_text(int ws,const char *msg) {
    assert(!due && !socket_epoch);
    if (!strcmp(msg,"{\"type\":\"standby.open\"}")) opens++;
    else {
        assert(!strcmp(msg,"{\"type\":\"standby.check\",\"connect_ms\":200,\"rtt_ms\":30}"));
        checks++;
    }
    if (scenario!=NO_ACK && !(scenario==STALE && live)) due=clock_ms+30;
    return true;
}
#define xSemaphoreTake(sem,n) advance(n)
#define vTaskDelay(n) advance(n)
'''
main = r'''
int main(void) {
    for (scenario=WAKE;scenario<=CANCEL;scenario++) {
        live=socket_epoch=clock_ms=due=opens=events=checks=0;
        standby_requested=true;
        standby_ack=failed=false;
        active_provider=AGENT;
        uint32_t result=park(1,cert,0);
        assert(!events && opens==(scenario==NO_NET?0:1));
        assert(result==((scenario==WAKE || scenario==RECHECK || scenario==EARLY)?7:0));
        if (scenario==RECHECK) assert(checks==3);
        if (scenario==STALE) assert(checks==3 && clock_ms<15000);
        if (scenario==NO_ACK) assert(clock_ms==1700);
        if (scenario==NO_NET) assert(clock_ms<=5020);
    }
    live=7;
    deliver("{\"type\":\"session.created\"}");
    assert(failed && !events);
    failed=false;
    socket_epoch=7;
    deliver("{\"type\":\"session.created\"}");
    assert(events==1 && !failed);
    live=8;
    deliver("{\"type\":\"session.created\"}");
    assert(events==1);
    puts("standby: 11 transport scenarios, fragmented replies, idle and stale epoch isolation passed");
}
'''
with tempfile.TemporaryDirectory() as tmp:
    binary = Path(tmp) / "standby"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-x", "c", "-", "-o", binary],
                   input=stubs + callback + transport + park + main, text=True, check=True)
    subprocess.run([binary], check=True, cwd=tmp)
