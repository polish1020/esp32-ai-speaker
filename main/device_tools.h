#pragma once
#include "speaker.h"

// The UI task owns all operations. The network task never accesses audio or LVGL.
typedef enum { TOOL_STATUS, TOOL_VOLUME, TOOL_BRIGHTNESS, TOOL_STOP } tool_op_t;
typedef struct {
    uint32_t generation;
    int id, value;
    int64_t expires;
    tool_op_t op;
} device_call_t;
void device_tools_init(void);
bool device_tools_online(void);
void device_tools_network(bool online);
bool device_tools_next(device_call_t *request);
void device_tools_reply(const device_call_t *request, const char *error, const session_t *s, int volume,
                        int brightness);
void device_tools_cancel(void);
