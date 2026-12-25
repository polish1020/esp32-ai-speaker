"""Verify the firmware's long-lived enrollment code with the actual IDF libraries."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from server.ops import private_ops

root = Path(__file__).resolve().parents[1]
idf = Path(os.environ["IDF_PATH"]) / "components"
library = Path(sys.argv[1]).resolve()
src = (root / "main/ops.c").read_text()
code = r'''
#include <assert.h>
#include <arpa/inet.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "cJSON.h"
#include "mbedtls/pk.h"
#include "mbedtls/sha256.h"
static const char *pub;
typedef int nvs_handle_t;
enum { ESP_OK, NVS_READWRITE };
static char blob[2304];
static int writes, fail;
static int nvs_set_blob(int h, const char *k, const char *s, size_t n) {
    assert(!strcmp(k,"link") && n<=sizeof blob);
    if (fail) return 1;
    writes++; memcpy(blob,s,n); return 0;
}
static int nvs_commit(int h) { return 0; }
static int nvs_open(const char *k,int m,int *h) { *h=1;return 0; }
static void nvs_close(int h) {}
static int nvs_get_blob(int h,const char *k,char *s,size_t *n) {
    if(s) memcpy(s,blob,*n);
    else *n=strlen(blob)+1;
    return 0;
}
''' + src[src.index("static bool unhex("):src.index("bool ops_save_visit(")] + \
    src[src.index("// A single NVS"):src.index("static bool direct(")] + r'''
int main(int argc,char **argv) {
    pub=argv[1];
    assert(!accept_link(1,argv[2],true)); // no original IP
    strcpy(visit.ip,"127.0.0.1"); strcpy(voice_visit.ip,visit.ip);
    for(int i=3;i<argc;i++) assert(!accept_link(1,argv[i],true));
    fail=1;
    assert(!accept_link(1,argv[2],true) && !visit.port && !voice_visit.port);
    fail=0;
    assert(accept_link(1,argv[2],true));
    assert(!accept_link(1,argv[2],true) && writes==1);
    visit.port=voice_visit.port=visit.until=voice_visit.until=0;
    load_link();
    char url[96]; time_t until=0;
    assert(writes==1 && visit.port==38445 && voice_visit.port==38446);
    assert(!ops_tool_visit("127.0.0.2",url,sizeof url,&until));
    assert(ops_tool_visit(visit.ip,url,sizeof url,&until) && until==visit.until);
    assert(!strcmp(url,"wss://127.0.0.1:38446/speaker/v1"));
    assert(ops_voice_visit(url,sizeof url));
    assert(!strcmp(url,"wss://127.0.0.1:38446/speaker/voice/v1"));
    voice_visit.until=time(NULL)-1;
    assert(!ops_voice_visit(url,sizeof url));
    puts("BOX link signatures, IP, expiry, roles, failed write and NVS reload passed");
}
'''
with tempfile.TemporaryDirectory() as temp:
    d = Path(temp)
    (d / "test.c").write_text(code)
    cj = idf / "json/cJSON"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-I", cj,
                    "-I", idf / "mbedtls/mbedtls/include", d / "test.c",
                    cj / "cJSON.c", library, "-lm", "-o", d / "test"], check=True)
    with patch.multiple(private_ops.ops, CONFIG=d, DATA=d):
        private_ops.ops.init()
        pub = private_ops.ops.openssl("pkey", "-in", d/"sign.pem", "-pubout", "-outform", "DER").hex()
        for name in ("server", "voice"):
            subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-nodes", "-pkeyopt",
                            "ec_paramgen_curve:P-256", "-subj", "/CN=test", "-days", "10",
                            "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", d/(name+".key"),
                            "-out", d/(name+".crt")], check=True, capture_output=True)
        expiry = int(time.time()) + 300000
        pair = private_ops.enrollment("127.0.0.1", expiry, d, d)
        for ip, end in (("127.0.0.2", expiry), ("127.0.0.1", expiry + 1000000)):
            try:
                private_ops.enrollment(ip, end, d, d)
                raise AssertionError("bad cert accepted")
            except (ValueError, subprocess.CalledProcessError):
                pass
        bad = [dict(ops=pair["voice"], voice=pair["ops"]), dict(ops=pair["ops"]),
               dict(pair, voice=dict(pair["voice"], until=expiry+1)),
               dict(pair, ops=dict(pair["ops"], sig="00"*70))]
        subprocess.run([d/"test", pub, json.dumps(pair), *map(json.dumps, bad)], check=True)
