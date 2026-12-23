#pragma once
#include "speaker.h"
#include "cJSON.h"
#include "nvs.h"

bool local_provision(cJSON *root);
void local_init(nvs_handle_t h);
bool local_ready(void);
const char *local_session(uint32_t epoch, char *wire, size_t capacity);
void local_tool_reply(const speaker_event_t *event, const char *error, int vol, int light);

bool local_persistent(void);
const char *local_key(void);
bool local_greet(uint32_t epoch, uint32_t stream);
bool local_transcript(uint32_t epoch, const char *text, bool final, bool start);
void local_caption(uint32_t epoch, uint32_t stream, const char *text);
extern atomic_uint local_asr, local_models, local_tools, local_spoken;

extern atomic_uint echo_skipped;
void speech_uuid(char id[37]);
bool local_tts(uint32_t epoch, uint32_t stream, const char *text, char *scratch, size_t size);
void local_begin_output(uint32_t stream, const char *text);
void local_subtitle(uint32_t stream, const char *json);
void local_output_tick(uint32_t epoch, uint32_t stream, unsigned samples);
extern atomic_uint tts_sessions, tts_gaps, tts_cues;
extern atomic_uint tts_buffered_stream, tts_preload_ms, tts_tail_waits, dac_interval_ms, dac_errors;
bool local_echo(uint32_t stream, const char *text, bool final, bool matching, bool reference);
