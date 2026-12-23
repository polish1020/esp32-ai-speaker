/*
 * SPDX-FileCopyrightText: 2026 Espressif Systems (Shanghai) CO LTD
 *
 * SPDX-License-Identifier: Apache-2.0
 */
// Modified for the BOX. Synchronous, bounded, text-only agent with no persistence,
// telemetry, backend discovery, or arbitrary tools. See README.md for upstream files.
#include "agent.h"
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#ifdef ESP_PLATFORM
#include "esp_err.h"
#else
typedef enum { ESP_OK, ESP_FAIL, ESP_ERR_INVALID_ARG, ESP_ERR_INVALID_STATE,
               ESP_ERR_NO_MEM, ESP_ERR_NOT_SUPPORTED } esp_err_t;
#endif

typedef struct { const char *model; int max_tokens; } openai_compatible_backend_ctx_t;
typedef struct { const char *max_tokens_field; bool supports_tools; } claw_llm_model_profile_t;
typedef struct {
    char *id;
    char *name;
    char *arguments_json;
} claw_llm_tool_call_t;

typedef struct {
    char *text;
    char *reasoning_content;
    char *raw_message_json;
    claw_llm_tool_call_t *tool_calls;
    size_t tool_call_count;
} claw_llm_response_t;

typedef struct {
    const char *system_prompt;
    cJSON *messages;
    const char *tools_json;
    volatile bool *abort_flag;
} claw_llm_chat_request_t;

static esp_err_t dup_tool_call_string(cJSON *json, char **out_value)
{
    if (!out_value || !json || !cJSON_IsString(json) || !json->valuestring) {
        return ESP_ERR_INVALID_ARG;
    }
    *out_value = strdup(json->valuestring);
    return *out_value ? ESP_OK : ESP_ERR_NO_MEM;
}

static esp_err_t parse_chat_response(const char *body,
                                     claw_llm_response_t *out_response,
                                     char **out_error_message)
{
    cJSON *root = NULL;
    cJSON *choices;
    cJSON *choice0;
    cJSON *message;
    cJSON *content;
    cJSON *reasoning_content;
    cJSON *tool_calls;
    cJSON *tool_call;
    size_t tool_count = 0;
    size_t tool_index = 0;

    if (!body || !out_response || !out_error_message) {
        return ESP_ERR_INVALID_ARG;
    }

    memset(out_response, 0, sizeof(*out_response));
    root = strstr(body, "\\u0000") ? NULL : cJSON_ParseWithOpts(body, NULL, true);
    if (!root) {
        *out_error_message = strdup("Failed to parse LLM JSON response");
        return ESP_FAIL;
    }

    choices = cJSON_GetObjectItemCaseSensitive(root, "choices");
    choice0 = choices && cJSON_IsArray(choices) ? cJSON_GetArrayItem(choices, 0) : NULL;
    message = choice0 ? cJSON_GetObjectItemCaseSensitive(choice0, "message") : NULL;
    if (!message || !cJSON_IsObject(message)) {
        cJSON_Delete(root);
        *out_error_message = strdup("LLM response missing message");
        return ESP_FAIL;
    }
    {
        cJSON *role = cJSON_GetObjectItemCaseSensitive(message, "role");

        if (!cJSON_IsString(role) || !role->valuestring ||
                strcmp(role->valuestring, "assistant") != 0) {
            cJSON_Delete(root);
            *out_error_message = strdup("LLM response message is not assistant");
            return ESP_FAIL;
        }
    }

    out_response->raw_message_json = cJSON_PrintUnformatted(message);
    if (!out_response->raw_message_json) {
        cJSON_Delete(root);
        *out_error_message = strdup("Out of memory copying LLM raw message");
        return ESP_ERR_NO_MEM;
    }

    content = cJSON_GetObjectItemCaseSensitive(message, "content");
    if (content && cJSON_IsString(content) && content->valuestring[0]) {
        out_response->text = strdup(content->valuestring);
        if (!out_response->text) {
            cJSON_Delete(root);
            *out_error_message = strdup("Out of memory copying LLM response");
            return ESP_ERR_NO_MEM;
        }
    }

    reasoning_content = cJSON_GetObjectItemCaseSensitive(message, "reasoning_content");
    if (reasoning_content && cJSON_IsString(reasoning_content)) {
        out_response->reasoning_content = strdup(reasoning_content->valuestring ?
                                                 reasoning_content->valuestring : "");
        if (!out_response->reasoning_content) {
            cJSON_Delete(root);
            *out_error_message = strdup("Out of memory copying LLM reasoning");
            return ESP_ERR_NO_MEM;
        }
    }

    tool_calls = cJSON_GetObjectItemCaseSensitive(message, "tool_calls");
    const char *finish = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(choice0, "finish_reason"));
    int count = cJSON_GetArraySize(tool_calls);
    if (!finish || (tool_calls && !cJSON_IsArray(tool_calls)) || count > 1 ||
        strcmp(finish, count ? "tool_calls" : "stop")) {
        cJSON_Delete(root);
        return ESP_FAIL;
    }
    if (count) {
        tool_count = (size_t)cJSON_GetArraySize(tool_calls);
        if (tool_count > 0) {
            out_response->tool_calls = calloc(tool_count, sizeof(claw_llm_tool_call_t));
            if (!out_response->tool_calls) {
                cJSON_Delete(root);
                *out_error_message = strdup("Out of memory copying tool calls");
                return ESP_ERR_NO_MEM;
            }
            out_response->tool_call_count = tool_count;
        }

        cJSON_ArrayForEach(tool_call, tool_calls) {
            claw_llm_tool_call_t *dst = &out_response->tool_calls[tool_index];
            cJSON *id_json = cJSON_GetObjectItemCaseSensitive(tool_call, "id");
            cJSON *function_json = cJSON_GetObjectItemCaseSensitive(tool_call, "function");
            cJSON *name_json = function_json ? cJSON_GetObjectItemCaseSensitive(function_json, "name") : NULL;
            cJSON *args_json = function_json ? cJSON_GetObjectItemCaseSensitive(function_json, "arguments") : NULL;
            esp_err_t err;

            const char *type = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(tool_call, "type"));
            if (!type || strcmp(type, "function") || !id_json || !function_json || !name_json || !args_json) {
                cJSON_Delete(root);
                *out_error_message = strdup("Malformed tool call in LLM response");
                return ESP_FAIL;
            }

            err = dup_tool_call_string(id_json, &dst->id);
            if (err == ESP_OK) {
                err = dup_tool_call_string(name_json, &dst->name);
            }
            if (err == ESP_OK) {
                err = dup_tool_call_string(args_json, &dst->arguments_json);
            }
            if (err != ESP_OK) {
                cJSON_Delete(root);
                *out_error_message = strdup("Out of memory copying tool call");
                return err;
            }
            tool_index++;
        }
    }

    if (!out_response->text && out_response->tool_call_count == 0) {
        cJSON_Delete(root);
        *out_error_message = strdup("LLM returned empty text response");
        return ESP_FAIL;
    }

    cJSON_Delete(root);
    return ESP_OK;
}

static esp_err_t build_chat_body(const openai_compatible_backend_ctx_t *ctx,
                                 const claw_llm_model_profile_t *profile,
                                 const claw_llm_chat_request_t *request,
                                 char **out_post_data,
                                 char **out_error_message)
{
    cJSON *body = NULL;
    cJSON *messages = NULL;
    cJSON *system_msg = NULL;
    cJSON *item;
    char *post_data = NULL;

    body = cJSON_CreateObject();
    messages = cJSON_CreateArray();
    system_msg = cJSON_CreateObject();
    if (!body || !messages || !system_msg) {
        *out_error_message = strdup("Out of memory building request");
        cJSON_Delete(body);
        cJSON_Delete(messages);
        cJSON_Delete(system_msg);
        return ESP_ERR_NO_MEM;
    }

    cJSON_AddStringToObject(body, "model", ctx->model);
    cJSON_AddStringToObject(cJSON_AddObjectToObject(body, "thinking"), "type", "disabled");
    cJSON_AddNumberToObject(body, profile->max_tokens_field, ctx->max_tokens);

    cJSON_AddStringToObject(system_msg, "role", "system");
    cJSON_AddStringToObject(system_msg, "content", request->system_prompt);
    cJSON_AddItemToArray(messages, system_msg);
    system_msg = NULL;

    cJSON_ArrayForEach(item, request->messages) {
        cJSON *dup = cJSON_Duplicate(item, true);
        if (!dup) {
            *out_error_message = strdup("Out of memory copying messages");
            cJSON_Delete(body);
            cJSON_Delete(messages);
            return ESP_ERR_NO_MEM;
        }
        cJSON_AddItemToArray(messages, dup);
    }

    cJSON_AddItemToObject(body, "messages", messages);
    messages = NULL;

    if (request->tools_json && request->tools_json[0]) {
        if (!profile->supports_tools) {
            cJSON_Delete(body);
            *out_error_message = strdup("Selected backend does not support tool calls");
            return ESP_ERR_NOT_SUPPORTED;
        }
        cJSON *tools = cJSON_Parse(request->tools_json);

        if (!tools || !cJSON_IsArray(tools)) {
            cJSON_Delete(tools);
            cJSON_Delete(body);
            *out_error_message = strdup("Invalid tools JSON");
            return ESP_ERR_INVALID_ARG;
        }
        cJSON_AddItemToObject(body, "tools", tools);
    }

    post_data = cJSON_PrintUnformatted(body);
    cJSON_Delete(body);
    if (!post_data) {
        *out_error_message = strdup("Out of memory serializing request");
        return ESP_ERR_NO_MEM;
    }

    *out_post_data = post_data;
    return ESP_OK;
}

static esp_err_t claw_core_append_user_message(cJSON *messages, const char *text)
{
    cJSON *user_msg = NULL;

    if (!messages || !text) {
        return ESP_ERR_INVALID_ARG;
    }

    user_msg = cJSON_CreateObject();
    if (!user_msg) {
        return ESP_ERR_NO_MEM;
    }

    cJSON_AddStringToObject(user_msg, "role", "user");
    cJSON_AddStringToObject(user_msg, "content", text);
    cJSON_AddItemToArray(messages, user_msg);
    return ESP_OK;
}

static esp_err_t claw_core_append_assistant_tool_calls(cJSON *messages,
                                                const claw_llm_response_t *response)
{
    cJSON *assistant = NULL;

    if (!messages || !response) {
        return ESP_ERR_INVALID_ARG;
    }
    if (!response->raw_message_json || !response->raw_message_json[0]) {
        return ESP_ERR_INVALID_STATE;
    }

    assistant = cJSON_ParseWithOpts(response->raw_message_json, NULL, 1);
    if (!assistant) {
        cJSON_Delete(assistant);
        return ESP_ERR_INVALID_STATE;
    }
    cJSON_AddItemToArray(messages, assistant);
    return ESP_OK;
}

static void claw_llm_response_free(claw_llm_response_t *response)
{
    size_t i;

    if (!response) {
        return;
    }

    free(response->text);
    free(response->reasoning_content);
    free(response->raw_message_json);
    for (i = 0; i < response->tool_call_count; i++) {
        free(response->tool_calls[i].id);
        free(response->tool_calls[i].name);
        free(response->tool_calls[i].arguments_json);
    }
    free(response->tool_calls);
    memset(response, 0, sizeof(*response));
}

static const char prompt[] =
    "你是小豆，家庭音箱语音助手。用简短自然的中文口语回答，不用 Markdown。"
    "只有用户明确要求时才调整音量或亮度，一次只调用一个工具，按实际结果回答。"
    "没有其他设备控制能力。单喊小豆时，简短自然地回应一声，别自我介绍。听到再见时简短道别。";
#define SET_TOOL(name, desc, min) \
    "{\"type\":\"function\",\"function\":{\"name\":\"" name "\",\"description\":\"" desc "\"," \
    "\"parameters\":{\"type\":\"object\",\"properties\":{\"value\":{\"type\":\"integer\"," \
    "\"minimum\":" #min ",\"maximum\":100}},\"required\":[\"value\"],\"additionalProperties\":false}}}"
static const char tools[] =
    "[{\"type\":\"function\",\"function\":{\"name\":\"get_status\",\"description\":\"查询音箱状态\","
    "\"parameters\":{\"type\":\"object\",\"properties\":{},\"additionalProperties\":false}}},"
    SET_TOOL("set_volume", "设置音箱音量", 0) "," SET_TOOL("set_brightness", "设置屏幕亮度", 5) "]";

static bool parse_call(const claw_llm_tool_call_t *call, local_op_t *op, int *value) {
    if (!*call->id || strlen(call->id) > 128 || strlen(call->arguments_json) > 96 ||
        strchr(call->arguments_json, '\\'))
        return false;
    cJSON *args = cJSON_ParseWithOpts(call->arguments_json, NULL, true);
    bool ok = false;
    if (cJSON_IsObject(args)) {
        int n = cJSON_GetArraySize(args);
        if (!strcmp(call->name, "get_status")) {
            *op = LOCAL_STATUS;
            ok = n == 0;
        } else if (!strcmp(call->name, "set_volume") || !strcmp(call->name, "set_brightness")) {
            *op = !strcmp(call->name, "set_volume") ? LOCAL_VOLUME : LOCAL_BRIGHTNESS;
            cJSON *v = cJSON_GetObjectItemCaseSensitive(args, "value");
            ok = n == 1 && cJSON_IsNumber(v) && v->valuedouble == v->valueint &&
                 v->valueint >= (*op == LOCAL_VOLUME ? 0 : 5) && v->valueint <= 100;
            if (ok)
                *value = v->valueint;
        }
    }
    cJSON_Delete(args);
    return ok;
}

// Adapted from claw_core_agent_loop_task and claw_core_append_tool_results_messages.
// At most one status query and one write. Repeated call IDs reuse the first result.
char *claw_agent_turn(cJSON *history, const char *model, const char *text, const claw_io_t *io) {
    const openai_compatible_backend_ctx_t ctx = {.model = model, .max_tokens = 512};
    const claw_llm_model_profile_t profile = {.max_tokens_field = "max_tokens", .supports_tools = true};
    cJSON *messages = cJSON_Duplicate(history, true);
    claw_llm_chat_request_t req = {.system_prompt = prompt, .messages = messages, .tools_json = tools};
    claw_llm_response_t response = {0};
    char *err = NULL, *body = NULL, *reply = NULL;
    char prior[129] = "", result[128] = {0};
    local_op_t last = LOCAL_STATUS;
    int previous = 0;
    if (claw_core_append_user_message(messages, text) != ESP_OK)
        goto done;
    for (int iteration = 0; iteration < 3; ++iteration) {
        if (iteration == 2)
            req.tools_json = NULL;
        if (build_chat_body(&ctx, &profile, &req, &body, &err) != ESP_OK)
            break;
        const char *raw = io->chat(io->context, body);
        free(body);
        body = NULL;
        if (!raw || parse_chat_response(raw, &response, &err) != ESP_OK)
            break;
        if (!response.tool_call_count) {
            if (strlen(response.text) > 4096)
                break;
            reply = response.text;
            response.text = NULL;
            break;
        }
        local_op_t op;
        int value = 0;
        claw_llm_tool_call_t *call = response.tool_calls;
        if (!req.tools_json || !parse_call(call, &op, &value) ||
            claw_core_append_assistant_tool_calls(messages, &response) != ESP_OK)
            break;
        if (!strcmp(prior, call->id)) {
            if (op != last || previous != value)
                break;
        } else {
            if ((iteration && (last != LOCAL_STATUS || op == LOCAL_STATUS)) ||
                !io->execute(io->context, op, value, result))
                break;
            strcpy(prior, call->id);
            last = op;
            previous = value;
        }
        cJSON *item = cJSON_CreateObject();
        if (!item)
            break;
        cJSON_AddItemToArray(messages, item);
        cJSON_AddStringToObject(item, "role", "tool");
        cJSON_AddStringToObject(item, "tool_call_id", call->id);
        cJSON_AddStringToObject(item, "content", result);
        claw_llm_response_free(&response);
    }
done:
    claw_llm_response_free(&response);
    cJSON_Delete(messages);
    free(err);
    return reply;
}
