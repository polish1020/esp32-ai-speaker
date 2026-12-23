#include "tts_frame.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

int main(void) {
    uint8_t buf[96];
    size_t size = tts_encode(buf, sizeof buf, 1, NULL, "{}");
    const uint8_t connect[] = {17, 20, 16, 0, 0, 0, 0, 1, 0, 0, 0, 2, '{', '}'};
    assert(size == sizeof connect && !memcmp(buf, connect, size));
    assert(!tts_encode(buf, 19, 100, "id", "{}"));
    size = tts_encode(buf, sizeof buf, 352, "id", "pcm!");
    tts_frame_t out;
    buf[1] = 0xb4;
    buf[2] = 0;
    assert(tts_decode(buf, size, "id", &out) && out.event == 352 &&
           out.size == 4 && !memcmp(out.data, "pcm!", 4));
    assert(!tts_decode(buf, size, "no", &out));
    for (size_t i = 0; i < size; ++i)
        assert(!tts_decode(buf, i, "id", &out));
    buf[17] = 3;
    assert(!tts_decode(buf, size - 1, "id", &out));
    buf[8] = 255;
    assert(!tts_decode(buf, size, NULL, &out));
    puts("TTS frames passed");
}
