#pragma once
#include "cJSON.h"
#include <stdbool.h>

typedef enum { LOCAL_STATUS, LOCAL_VOLUME, LOCAL_BRIGHTNESS } local_op_t;
typedef struct {
    void *context;
    // Borrowed response, valid until the next chat call.
    const char *(*chat)(void *context, const char *body);
    bool (*execute)(void *context, local_op_t op, int value, char result[128]);
} claw_io_t;

// Single-owner synchronous port of ESP-Claw v0.2.0. Caller frees the returned text.
// History is an array of complete user/assistant pairs owned by one voice session.
char *claw_agent_turn(cJSON *history, const char *model, const char *text, const claw_io_t *io);
