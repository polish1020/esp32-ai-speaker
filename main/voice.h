#pragma once
#include "speaker.h"
#define SAMPLES 320
typedef struct {
    uint32_t epoch;
    int16_t pcm[SAMPLES];
    bool reference;
} pcm_frame_t;
extern QueueHandle_t upstream;
extern atomic_uint live, keyword_epoch;
extern atomic_uint brief_reply_stream;
void duplex_init(void);
void duplex_notify(void);
extern atomic_int active_provider;
bool play_delta(uint32_t epoch, const char *base64);
void cut_audio(void);
uint32_t voice_stream(void);
bool queue_pcm(uint32_t epoch, uint32_t stream, const void *data, size_t bytes);
bool finish_on_stream(uint32_t epoch, uint32_t stream, bool farewell);
bool finish_audio(uint32_t epoch, bool farewell);
