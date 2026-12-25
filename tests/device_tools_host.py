"""Exercise BOX session, expiry and endpoint checks with a deterministic clock."""
from pathlib import Path
import subprocess
import tempfile

main = Path(__file__).resolve().parents[1] / "main"
ops = (main / "ops.c").read_text()
tools = (main / "device_tools.c").read_text()
prelude = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#define VOICE_VISIT_PORT 38444
static time_t clock_now = 1800000000;
#define time(p) clock_now
static struct { char ip[16], cert[16]; time_t until; int port; } voice_visit =
    {"192.0.2.5", "cert", 1800000100, VOICE_VISIT_PORT};
typedef struct { int generation, id; time_t expires; } device_call_t;
static device_call_t call = {2, 3, 1800000005};
static int incoming=1, outgoing, generation=2, last_id=2, repeated;
static struct { int generation; } last_reply = {2};
static bool running=true;
static time_t valid_until;
static const char *error;
#define xQueueReceive(q,r,t) (*(r)=call,true)
#define xQueueSend(q,r,t) ((q)++,repeated++)
#define device_tools_reply(r,msg,s,v,l) (error=(msg))
"""
cases = r"""
int main(void) {
    char url[80];
    assert(!ops_tool_visit("192.0.2.6", url, sizeof url, &valid_until));
    assert(!ops_tool_visit("192.0.2.5", url, 5, &valid_until));
    assert(ops_tool_visit("192.0.2.5", url, sizeof url, &valid_until)==voice_visit.cert);
    assert(!strcmp(url, "wss://192.0.2.5:38444/speaker/v1"));
    device_call_t out;
    assert(device_tools_next(&out));
    call.id=2;
    assert(!device_tools_next(&out) && repeated==1);
    call.id=1;
    assert(!device_tools_next(&out) && !strcmp(error,"stale"));
    call.id=4;call.expires=clock_now;
    assert(!device_tools_next(&out) && !strcmp(error,"expired"));
    call.expires=clock_now+11;
    assert(!device_tools_next(&out));
    call.expires=clock_now+5;call.generation=1;
    assert(!device_tools_next(&out));
    call.generation=2;clock_now=valid_until;call.expires=clock_now+5;
    assert(!ops_tool_visit("192.0.2.5", url, sizeof url, &valid_until));
    assert(!device_tools_next(&out));
    clock_now=100;
    assert(!ops_tool_visit("192.0.2.5", url, sizeof url, &valid_until));
}
"""
source = (prelude + ops[ops.index("const char *ops_tool_visit("):ops.index("static bool direct(void) {")]
          + tools[tools.index("bool device_tools_next("):tools.index("void device_tools_cancel(")] + cases)
with tempfile.TemporaryDirectory() as folder:
    exe = Path(folder) / "device"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-x", "c", "-", "-o", exe],
                   input=source, text=True, check=True)
    subprocess.run([exe], check=True)
print("PASS: signed destination, cutoff, duplicate, stale and expired tool calls")
