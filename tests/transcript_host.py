"""Replay gateway events through the BOX parser with the ESP-IDF cJSON library."""
import os
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
src = (root / "main/duplex.c").read_text()
json_dir = Path(os.environ["IDF_PATH"]) / "components/json/cJSON"
pre = r"""
#include "cJSON.h"
#include "session.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#ifndef strlcpy
#define strlcpy(dst, src, n) snprintf(dst, n, "%s", src)
#endif
enum { WORKING, CAPTION, PLAY_END, HEARD };
static int active_provider = AGENT, volume = 20, heard;
static unsigned stream = 1;
static unsigned brief_reply_stream;
static unsigned voice_stream(void) { return stream; }
static const char *wire, *failure_reason;
static bool speaking_over, direct_farewell, failed, joined;
static char current_id[128], skipped[128], caption[128];
static unsigned interruptions;
static struct { unsigned start, joined, final, text, pcm, farewell; } voice_trace;
static int now_ms(void) { return 100; }
static void cut_audio(void) { ++stream; }
static bool play_delta(unsigned epoch, const char *delta) { return true; }
static bool finish_audio(unsigned epoch, bool farewell) { return true; }
static void append_text(unsigned epoch, const char *text) {}
static void emit(unsigned epoch, int kind, const char *text) {
    if (kind == HEARD) {
        ++heard;
        if (local_action(text) == LOUDER) volume = adjust_level(volume, 10, 0);
    }
}
"""
cases = r"""
static void event(const char *kind) {
    char json[512];
    snprintf(json, sizeof json, "{\"type\":\"%s\",\"transcript\":\"音量调高。\",\"delta\":\"音量调高\"}", kind);
    wire = json;
    receive_event(1);
}
int main(void) {
    event(ASR "started"); event(ASR "failed");
    printf("after failure %d\n", volume);
    event(ASR "started"); event(ASR "completed"); event(ASR "completed");
    printf("after repeated final %d\n", volume);
    event("response.output_text.delta");
    event(ASR "started"); event(ASR "completed");
    printf("after another turn %d\n", volume);
    fflush(stdout);
    assert(volume == 40 && heard == 2);
    active_provider = DOUBAO;
    event(ASR "failed");
    assert(heard == 2);
    event(ASR "completed");
    assert(heard == 3);
    assert(!brief_reply_stream);
    active_provider = AGENT;
    event(ASR "started");
    wire = "{\"type\":\"" ASR "completed\",\"transcript\":\"小豆\"}";
    receive_event(1);
    assert(brief_reply_stream == stream);
    event(ASR "started");
    assert(brief_reply_stream != stream);
    wire = "{\"type\":\"" ASR "completed\",\"transcript\":\"小豆讲个故事\"}";
    receive_event(1);
    assert(brief_reply_stream != stream);
    event(ASR "started");
    wire = "{\"type\":\"" ASR "completed\",\"transcript\":\"再见。\"}";
    receive_event(1);
    assert(brief_reply_stream == stream);
    event(ASR "started");
    event(ASR "failed");
    wire = "{\"type\":\"" ASR "completed\",\"transcript\":\"小豆\"}";
    receive_event(1);
    assert(brief_reply_stream != stream);
    event(ASR "started");
    event(ASR "completed");
    wire = "{\"type\":\"response.output_text.delta\",\"delta\":\"9。\"}";
    receive_event(1);
    assert(brief_reply_stream == stream);
    assert(short_number("4") && short_number("56") && short_number("123!"));
    assert(!short_number("") && !short_number("2026") && !short_number("9个苹果"));
    event(ASR "started");
    event(ASR "completed");
    event("response.output_text.delta");
    wire = "{\"type\":\"response.output_text.delta\",\"delta\":\"9\"}";
    receive_event(1);
    assert(brief_reply_stream != stream);
}
"""
code = (pre + src[src.index("#define ASR "):src.index("#define MAX_MESSAGE")] +
        src[src.index("static const char *field("):src.index("static void on_ws(")] + cases)
with tempfile.TemporaryDirectory() as folder:
    exe = Path(folder) / "transcript"
    subprocess.run(["cc", "-std=c11", "-I", str(json_dir), "-I", str(root / "main"),
                    "-x", "c", "-", str(json_dir / "cJSON.c"), str(root / "main/session.c"),
                    "-lm", "-o", exe], input=code, text=True, check=True)
    subprocess.run([exe], check=True)
