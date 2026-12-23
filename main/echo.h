#pragma once
#include <stdbool.h>
#include <stdint.h>
#define ECHO_CHARS 256

// Normalized recent TTS characters, kept only while audio can return through ASR.
typedef struct { uint16_t text[ECHO_CHARS]; int count; } echo_text_t;
void echo_remember(echo_text_t *out, const char *text);
bool echo_fragment(const char *heard);
bool echo_matches(const echo_text_t *spoken, const char *heard);
