#include "esp_claw/agent.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CALL(finish, name, args) "{\"choices\":[{\"finish_reason\":\"" finish "\",\"message\":{" \
    "\"role\":\"assistant\",\"tool_calls\":[{\"type\":\"function\",\"id\":\"id1\",\"function\":{" \
    "\"name\":\"" name "\",\"arguments\":\"" args "\"}}]}}]}"
static const char ok[] = "{\"choices\":[{\"finish_reason\":\"stop\",\"message\":"
                         "{\"role\":\"assistant\",\"content\":\"ok\"}}]}";
static const char volume[] = CALL("tool_calls", "set_volume", "{\\\"value\\\":32}");
static int n, calls;
static const char *responses[3];

static const char *chat(void *ctx, const char *body) {
    assert(ctx == &n && n < 3);
    cJSON *req = cJSON_Parse(body);
    assert(req && strstr(body, "\"thinking\":{\"type\":\"disabled\"}"));
    assert(cJSON_GetArraySize(cJSON_GetObjectItem(req, "messages")) == 2 + n * 2);
    assert(cJSON_GetArraySize(cJSON_GetObjectItem(req, "tools")) == (n == 2 ? 0 : 3));
    if (n)
        assert(strstr(body, "\"tool_call_id\":\"id1\"") && strstr(body,"actual"));
    cJSON_Delete(req);
    return responses[n++];
}

static bool tool(void *ctx, local_op_t op, int value, char result[128]) {
    assert(ctx == &n && op == LOCAL_VOLUME && value == 32);
    ++calls;
    strcpy(result, "{\"actual\":32}");
    return true;
}

int main(void) {
    cJSON *history = cJSON_CreateArray();
    claw_io_t io = {&n, chat, tool};
    responses[0] = responses[1] = volume;
    responses[2] = ok;
    char *reply = claw_agent_turn(history, "model", "test", &io);
    assert(reply && !strcmp(reply, "ok") && n == 3 && calls == 1);
    free(reply);
    const char *bad[] = {CALL("length", "set_volume", "{\\\"value\\\":32}"),
                         CALL("tool_calls", "set_volume", "{\\\"value\\\":101}"),
                         CALL("tool_calls", "set_brightness", "{\\\"value\\\":4}"),
                         CALL("tool_calls", "set_volume", "{\\\"value\\\":0.1}"),
                         CALL("tool_calls", "set_volume", "{\\\"value\\\":32,\\\"x\\\":0}"),
                         CALL("tool_calls", "stop", "{}"), CALL("tool_calls", "ota", "{}"),
                         "{}", "bad", NULL};
    for (size_t i = 0; i < sizeof bad / sizeof *bad; i++) {
        n = 0;
        responses[0] = bad[i];
        assert(!claw_agent_turn(history, "model", "test", &io));
        assert(n == 1 && calls == 1 && !cJSON_GetArraySize(history));
    }
    cJSON_Delete(history);
    puts("ESP-Claw tests passed");
}
