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
bool cloud_configured(void);
bool play_delta(uint32_t epoch, const char *base64);
void cut_audio(void);
void finish_audio(uint32_t epoch);
