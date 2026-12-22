#pragma once
#include "speaker.h"
#define SAMPLES 320
typedef struct {
    uint32_t epoch;
    int16_t pcm[SAMPLES];
} pcm_frame_t;
extern QueueHandle_t upstream;
extern atomic_uint live;
void duplex_init(void);
extern atomic_int active_provider;
bool play_delta(uint32_t epoch, const char *base64);
void cut_audio(void);
bool finish_audio(uint32_t epoch, bool farewell);
