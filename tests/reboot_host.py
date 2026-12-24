"""Exercise signed reboot reception with the actual IDF cJSON and Mbed TLS on a host."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

from test_ops import sample
from server.ops import ops

root = Path(__file__).resolve().parents[1]
idf = Path(os.environ["IDF_PATH"]) / "components"
library = Path(sys.argv[1]).resolve()
src = (root / "main/ops.c").read_text()
ui = (root / "main/main.c").read_text()
control = (root / "main/control.c").read_text()
code = r'''
#include <assert.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include "cJSON.h"
#include "mbedtls/pk.h"
#include "mbedtls/sha256.h"
#include "update_policy.h"
enum { IDLE, REMOTE_REBOOT };
typedef struct { unsigned epoch; int phase; bool settings, pending, healthy; } state_t;
typedef struct { int kind; unsigned epoch, expires; } speaker_event_t;
static const char *pub, *boot = "0123456789abcdef";
static state_t session;
static speaker_event_t received;
static bool settings;
static atomic_bool pending, updating, voice_busy, planned_reconnect;
static atomic_int reboot_at;
static bool control_pending(void) { return pending; }
static bool dial_settings(void) { return settings; }
static void message(const char *s) { (void)s; }
static void post(speaker_event_t e) { received=e; }
static void control_confirm(void) { assert(0); }
static int64_t now_ms(void) { return 10000; }
''' + control[control.index("bool control_lock_update("):control.index("static esp_err_t command(")] + \
    src[src.index("static bool unhex("):src.index("// Only a profile")] + \
    src[src.index("static const char *field("):src.index('    const char *target = field(obj, "select");')] + '''
}
static void dispatch(speaker_event_t e) {
    switch(e.kind) {
''' + ui[ui.index("    case REMOTE_REBOOT:"):ui.index("    case REMOTE_SELECT:")] + r'''
    }
}
int main(int argc, char **argv) {
    assert(argc==4);
    pub=argv[1];
    cJSON *ok=cJSON_Parse(argv[2]), *bad=cJSON_Parse(argv[3]);
    assert(ok && bad);
    process(bad,session);
    pending=true;
    process(ok,session);
    pending=false;
    process(ok,(state_t){.settings=true});
    process(ok,(state_t){.phase=1});
    process(ok,(state_t){.epoch=1});
    assert(!received.kind);
    process(ok,session);
    assert(received.kind==REMOTE_REBOOT);
    session.epoch=1; dispatch(received); session.epoch=0;
    session.phase=1; dispatch(received); session.phase=IDLE;
    settings=true; dispatch(received); settings=false;
    pending=true; dispatch(received); pending=false;
    voice_busy=true; dispatch(received); voice_busy=false;
    planned_reconnect=true; dispatch(received); planned_reconnect=false;
    updating=true; dispatch(received); updating=false;
    speaker_event_t late=received;
    late.expires=time(NULL); dispatch(late);
    assert(!updating && !reboot_at);
    dispatch(received);
    assert(updating && reboot_at==1);
    cJSON_Delete(ok); cJSON_Delete(bad);
    puts("BOX signed reboot: valid request accepted, tampering and UI races rejected");
}
'''
with tempfile.TemporaryDirectory() as temp:
    d = Path(temp)
    (d / "test.c").write_text(code)
    cjson = idf / "json/cJSON"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-I", root / "main", "-I", cjson,
                    "-I", idf / "mbedtls/mbedtls/include", d / "test.c", root / "main/update_policy.c",
                    cjson / "cJSON.c", library, "-lm", "-o", d / "test"], check=True)
    with patch.multiple(ops, CONFIG=d, DATA=d):
        ops.init()
        pub = ops.openssl("pkey", "-in", d / "sign.pem", "-pubout", "-outform", "DER").hex()
        row = dict(sample(), version="0.4.34", epoch=0)
        ops.record(row)
        ops.queue_reboot(d)
        cmd = ops.record(row)
        bad = dict(cmd, expires=cmd["expires"]-1)
        subprocess.run([d / "test", pub, json.dumps(cmd), json.dumps(bad)], check=True)
