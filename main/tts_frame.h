#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>

typedef struct {
    uint32_t event;
    uint8_t *data;
    size_t size;
} tts_frame_t;

size_t tts_encode(uint8_t *dst, size_t capacity, unsigned event, const char *session, const char *body);
bool tts_decode(uint8_t *src, size_t size, const char *session, tts_frame_t *out);
