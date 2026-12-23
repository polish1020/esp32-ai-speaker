// Same wire format as bridge/voice-stream.mjs. All length fields are big-endian.
#include "tts_frame.h"
#include <string.h>

static uint32_t read32(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | (p[1] << 16) | (p[2] << 8) | p[3];
}

static void write32(uint8_t *p, uint32_t value) {
    p[0] = value >> 24;
    p[1] = value >> 16;
    p[2] = value >> 8;
    p[3] = value;
}

size_t tts_encode(uint8_t *dst, size_t capacity, unsigned event, const char *session, const char *body) {
    size_t id = session ? strlen(session) : 0, n = strlen(body);
    size_t header = 12 + (id ? 4 + id : 0);
    if (header > capacity || n > capacity - header)
        return 0;
    write32(dst, 0x11141000);
    write32(dst + 4, event);
    if (id) {
        write32(dst + 8, id);
        memcpy(dst + 12, session, id);
    }
    write32(dst + header - 4, n);
    memcpy(dst + header, body, n);
    return header + n;
}

bool tts_decode(uint8_t *src, size_t size, const char *session, tts_frame_t *out) {
    if (size < 16 || src[0] != 0x11 || (src[1] != 0x94 && src[1] != 0xb4) || (src[2] & 15))
        return false;
    size_t id = read32(src + 8);
    if (id > size - 16 || (session && (id != strlen(session) || memcmp(src + 12, session, id))))
        return false;
    size_t n = read32(src + 12 + id);
    uint32_t event = read32(src + 4);
    if (n != size - 16 - id || (event == 352 && (src[1] != 0xb4 || (n & 1))))
        return false;
    *out = (tts_frame_t){event, src + 16 + id, n};
    return true;
}
