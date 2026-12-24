"""Run real migration functions against file-backed SD and mock flash. Pass .22 and .25 .bin paths."""
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
src = (root / "rescue/main/rescue.c").read_text()
def section(start, end):
    return src[src.index(start):src.index(end, src.index(start))]

pre = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <openssl/sha.h>
#include "ota_cache.h"
typedef int esp_tls_t, esp_ota_handle_t;
typedef struct {char project_name[32], version[32];} esp_app_desc_t;
#define ESP_OK 0
#define mbedtls_sha256_context SHA256_CTX
#define mbedtls_sha256_init(c) ((void)0)
#define mbedtls_sha256_free(c) ((void)0)
#define mbedtls_sha256_starts(c,v) (!SHA256_Init(c))
#define mbedtls_sha256_update(c,b,n) (!SHA256_Update(c,b,n))
#define mbedtls_sha256_finish(c,b) (!SHA256_Final(b,c))
#define seconds() 0
#define pause_ms(n) ((void)0)
#define direct() true
#define esp_ota_check_rollback_is_possible() can_rollback
#define esp_ota_mark_app_invalid_rollback_and_reboot() assert(false)
#define esp_ota_mark_app_valid_cancel_rollback() (++valid, 0)
#define esp_ota_set_boot_partition(p) (++switched,0)
#define esp_ota_begin(p,n,h) (assert(valid), written=0, *(h)=1, 0)
#define esp_ota_abort(h) ((void)0)
#define esp_ota_end(h) 0
#define esp_ota_get_partition_description(p,d) (memcpy((d)->version,slot+48,32), memcpy((d)->project_name,slot+80,32),0)
#define remember(h,v) true
#define network() online
#define mount_sd() card
#define esp_partition_read(p,i,b,n) (memcpy(b,slot+i,n),0)
#define esp_tls_conn_destroy(t) ((void)0)
static int sd_error;
static void note(int code) {}
static int valid,switched,written,opens,at,corrupt,break_at,stub;
static bool can_rollback=true, online=true, card=true, withdrawn=false;
static unsigned char slot[NEW_SIZE],original[OLD_SIZE],target[NEW_SIZE],buf[4096];
static bool authorized(int n){return !withdrawn || n<NEW_SIZE;}
static int *open_direct(const char *sha,int offset,int *len){
    assert(!strcmp(sha,NEW));opens++;
    *len=NEW_SIZE-offset; at=offset;
    return &stub;
}
static int esp_tls_conn_read(int *tls,unsigned char *b,int n){
    if(opens<3 && at==opens*4096) return -1;
    memcpy(b,target+at,n);
    if(corrupt && !at) b[0]^=1;
    at+=n;
    return n;
}
static int esp_ota_write(int h,unsigned char *b,int n){
    assert(valid && h==1 && written+n<=NEW_SIZE);
    if(break_at && written>=break_at) return 1;
    memcpy(slot+written,b,n);written+=n;
    return 0;
}
"""
tests = r"""
static void reset(void){
    memcpy(slot,original,OLD_SIZE); unlink(PREVIOUS); unlink(STAGED);
    valid=switched=opens=corrupt=break_at=written=0;
    can_rollback=online=card=true;withdrawn=false;
}
static void intact(void){assert(!valid && !switched && !written && !memcmp(original,slot,OLD_SIZE));}
int main(int argc,char **argv){
    FILE *a=fopen(argv[1],"rb"),*b=fopen(argv[2],"rb");
    assert(a && b && fread(original,1,OLD_SIZE,a)==OLD_SIZE && fread(target,1,NEW_SIZE,b)==NEW_SIZE);
    fclose(a);fclose(b);
    reset(); online=false;trial();intact();
    reset(); can_rollback=false;trial();intact();
    reset(); corrupt=1;trial();intact();
    reset(); withdrawn=true;trial();intact();
    reset(); FILE *f=fopen(PREVIOUS,"wb");fputs("other",f);fclose(f);trial();intact();
    reset();trial();assert(valid==1 && switched==1 && opens==3 && !memcmp(slot,target,NEW_SIZE));
    can_rollback=false; restore();assert(switched==2 && !memcmp(slot,original,OLD_SIZE));
    reset();break_at=262144;trial();assert(valid==1 && !switched && written==break_at);
    break_at=0;card=false;restore();assert(!switched);
    card=true;restore();assert(switched==1 && !memcmp(slot,original,OLD_SIZE));
    reset();trial();assert(switched==1);
    f=fopen(PREVIOUS,"r+b");fseek(f,100,SEEK_SET);int ch=fgetc(f);fseek(f,100,SEEK_SET);fputc(ch^1,f);fclose(f);
    restore();assert(switched==1 && !memcmp(slot,target,NEW_SIZE));
    puts("PASS: source intact on failure, resume twice, restore on failed trial/short write, reject corrupt backup");
}
"""
with tempfile.TemporaryDirectory() as tmp:
    code = "#include <stdint.h>\n" + section("#define OLD ", "static char pub").replace("/sdcard/", "")
    code += pre + section("static bool unhex", "static bool verify") + section("static bool fetch", "void app_main") + tests
    Path(tmp, "test.c").write_text(code)
    subprocess.run(["cc","-Wno-deprecated-declarations","-I",str(root/"main"),"test.c",
                    str(root/"main/ota_cache.c"),"-lcrypto","-o","run"],cwd=tmp,check=True)
    subprocess.run(["./run",*[str(Path(x).resolve()) for x in sys.argv[1:3]]],cwd=tmp,check=True)
