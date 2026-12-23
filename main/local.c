// ESP-Claw agent runs on the BOX. Only the Agent Plan APIs receive speech and turns.
#include "local.h"
#include "voice.h"
#include "echo.h"
#include "freertos/semphr.h"
#include "esp_claw/agent.h"
#include "esp_crt_bundle.h"
#include "esp_http_client.h"
#include "esp_heap_caps.h"
#include "freertos/idf_additions.h"
#include <stdio.h>
#include <string.h>

#define PLAN_CHAT "https://ark.cn-beijing.volces.com/api/plan/v3/chat/completions"
#define MAX_LINE (256 * 1024)

typedef struct { char model[96], key[192]; } config_t;
typedef struct {
    uint32_t epoch, stream;
    int64_t deadline;
    char text[768];
} turn_t;
typedef struct { unsigned id; char json[128]; } reply_t;
atomic_uint local_asr, local_models, local_tools, local_spoken;
static config_t config;
static atomic_bool configured;
static bool persistent;
static QueueHandle_t turns, replies;
static char *line;
static void agent_worker(void *arg);

// ASR receives partial utterances during playback. Match against the text at the
// DAC, not the next response being downloaded. Never mute the microphone.
atomic_uint echo_skipped;
static SemaphoreHandle_t echo_lock;
static echo_text_t spoken;
static uint32_t output_stream;
static atomic_uint output_at;

// Subtitles arrive independently of audio. Only the DAC clock advances the
// displayed cue. A bounded first page covers the interval before word timings.
typedef struct { unsigned sample; char text[116]; } cue_t;
static cue_t *cues;
static unsigned queued, shown;
atomic_uint tts_sessions, tts_gaps, tts_cues;

void local_begin_output(uint32_t stream, const char *text) {
    xSemaphoreTake(echo_lock, portMAX_DELAY);
    output_stream = stream;
    spoken.count = queued = shown = 0;
    size_t n = 0;
    for (int i = 0; i < 26 && text[n]; ++i) {
        ++n;
        while (((unsigned char)text[n] & 0xc0) == 0x80)
            ++n;
    }
    cues[0].sample = 0;
    memcpy(cues[0].text, text, n);
    cues[0].text[n] = 0;
    ++queued;
    ++tts_sessions;
    xSemaphoreGive(echo_lock);
}

static void append_cue(uint32_t stream, const cue_t *cue) {
    xSemaphoreTake(echo_lock, portMAX_DELAY);
    if (stream == output_stream && queued < 128) {
        cues[queued++] = *cue;
        ++tts_cues;
    }
    xSemaphoreGive(echo_lock);
}

void local_subtitle(uint32_t stream, const char *json) {
    cJSON *root = cJSON_ParseWithOpts(json, NULL, true);
    cJSON *words = cJSON_GetObjectItemCaseSensitive(root, "words");
    cue_t cue = {0};
    size_t used = 0;
    int chars = 0;
    cJSON *word;
    cJSON_ArrayForEach(word, words) {
        const char *w = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(word, "word"));
        cJSON *at = cJSON_GetObjectItemCaseSensitive(word, "startTime");
        if (!w || !*w || !cJSON_IsNumber(at) || !(at->valuedouble >= 0 && at->valuedouble <= 330))
            continue;
        size_t n = strlen(w);
        if (n >= sizeof cue.text)
            continue;
        int len = 0;
        for (size_t i = 0; i < n; ++i)
            len += ((unsigned char)w[i] & 0xc0) != 0x80;
        if (used && (chars + len > 26 || used + n >= sizeof cue.text)) {
            append_cue(stream, &cue);
            used = chars = 0;
        }
        if (!used)
            cue.sample = at->valuedouble * 16000;
        memcpy(cue.text + used, w, n + 1);
        used += n;
        chars += len;
    }
    if (used)
        append_cue(stream, &cue);
    cJSON_Delete(root);
}

void local_output_tick(uint32_t epoch, uint32_t stream, unsigned samples) {
    char page[116] = {0};
    xSemaphoreTake(echo_lock, portMAX_DELAY);
    if (stream == output_stream) {
        output_at = (uint32_t)now_ms();
        while (shown < queued && cues[shown].sample <= samples) {
            strcpy(page, cues[shown++].text);
            echo_remember(&spoken, page);
        }
    }
    xSemaphoreGive(echo_lock);
    if (*page)
        local_caption(epoch, stream, page);
}

bool local_echo(uint32_t stream, const char *text, bool final, bool matching, bool reference) {
    if (!reference && !matching && (uint32_t)now_ms() - output_at > 1700)
        return false;
    xSemaphoreTake(echo_lock, portMAX_DELAY);
    bool echo = output_stream == stream && spoken.count &&
                ((!final && strlen(text) < 16 && !is_farewell(text) &&
                  strncmp(text, "停", 3) && strncmp(text, "等一下", 9)) ||
                 // A delayed final can land in silence after the DAC has stopped.
                 // Retain a tentative short echo through that utterance only.
                 ((reference || matching) && !is_farewell(text) && echo_fragment(text)) ||
                 echo_matches(&spoken, text));
    xSemaphoreGive(echo_lock);
    if (echo && final)
        ++echo_skipped;
    return echo;
}

static bool valid(const char *s, size_t min, size_t cap) {
    return s && strlen(s) >= min && strlen(s) < cap &&
           strspn(s, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-") == strlen(s);
}

static bool activate(const config_t *next, bool save) {
    if (configured || !turns || !replies || !line)
        return false;
    config = *next;
    persistent = save;
    configured = true;
    return true;
}

bool local_provision(cJSON *root) {
    const char *model = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "local_model"));
    const char *key = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "local_plan"));
    cJSON *temp = cJSON_GetObjectItemCaseSensitive(root, "volatile");
    if (!model || !key || !cJSON_IsBool(temp) || cJSON_GetArraySize(root) != 3)
        return false;
    bool clear = !*key && !*model;
    config_t next = {0};
    if (!clear) {
        if (!valid(model, 1, sizeof next.model) || !valid(key, 16, sizeof next.key))
            return false;
        strcpy(next.key, key);
        strcpy(next.model, model);
    }
    if (cJSON_IsTrue(temp))
        return !clear && activate(&next, false);
    nvs_handle_t h;
    if (nvs_open("network", NVS_READWRITE, &h) != ESP_OK)
        return false;
    esp_err_t err = clear ? nvs_erase_key(h, "claw_plan") :
                            nvs_set_blob(h, "claw_plan", &next, sizeof next);
    bool ok = (err == ESP_OK || (clear && err == ESP_ERR_NVS_NOT_FOUND)) && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
}

bool local_ready(void) { return configured; }
bool local_persistent(void) { return configured && persistent; }
const char *local_key(void) { return config.key; }

void local_init(nvs_handle_t h) {
    cues = heap_caps_calloc(128, sizeof(cue_t), MALLOC_CAP_SPIRAM);
    echo_lock = xSemaphoreCreateMutex();
    turns = xQueueCreate(1, sizeof(turn_t));
    replies = xQueueCreate(1, sizeof(reply_t));
    line = heap_caps_malloc(MAX_LINE, MALLOC_CAP_SPIRAM);
    if (!cues || !echo_lock || !turns || !replies || !line ||
        xTaskCreateWithCaps(agent_worker, "claw", 16384, NULL, 4, NULL, MALLOC_CAP_SPIRAM) != pdPASS) {
        free(line);
        line = NULL;
        return;
    }
    config_t next;
    size_t n = sizeof next;
    if (nvs_get_blob(h, "claw_plan", &next, &n) == ESP_OK && n == sizeof next &&
        !next.key[sizeof next.key - 1] && !next.model[sizeof next.model - 1] &&
        valid(next.model, 1, sizeof next.model) && valid(next.key, 16, sizeof next.key))
        activate(&next, true);
}

static bool current(const turn_t *t) {
    return live == t->epoch && voice_stream_current(t->stream);
}

void local_caption(uint32_t epoch, uint32_t stream, const char *text) {
    speaker_event_t e = {.kind = CAPTION, .epoch = epoch, .stream = stream};
    size_t len = strlen(text);
    if (len >= sizeof e.text) {
        text += len - (sizeof e.text - 1);
        while (((unsigned char)*text & 0xc0) == 0x80)
            text++;
    }
    strcpy(e.text, text);
    post(e);
}

bool local_greet(uint32_t epoch, uint32_t stream) {
    turn_t t = {.epoch = epoch, .stream = stream, .deadline = now_ms() + 45000, .text = "小豆"};
    return !current(&t) || xQueueSend(turns, &t, 0) == pdTRUE;
}

bool local_transcript(uint32_t epoch, const char *text, bool final, bool start) {
    if (live != epoch)
        return false;
    if (start) {
        ++interruptions;
        cut_audio();
        post((speaker_event_t){.kind = PLAY_END, .epoch = epoch, .stream = voice_stream()});
    }
    turn_t t = {.epoch = epoch, .stream = voice_stream(), .deadline = now_ms() + 45000};
    local_caption(epoch, t.stream, text);
    if (!final)
        return true;
    if (strlen(text) >= sizeof t.text)
        return false;
    if (local_switch(text) >= 0 || local_action(text) != NO_ACTION) {
        speaker_event_t e = {.kind = HEARD, .epoch = epoch, .stream = t.stream};
        strlcpy(e.text, text, sizeof e.text);
        return post(e);
    }
    strcpy(t.text, text);
    return post((speaker_event_t){.kind = WORKING, .epoch = epoch, .stream = t.stream}) &&
           xQueueOverwrite(turns, &t) == pdTRUE;
}

void local_tool_reply(const speaker_event_t *e, const char *error, int vol, int light) {
    reply_t r = {.id = e->stream};
    snprintf(r.json, sizeof r.json, "{\"ok\":%s,\"volume\":%d,\"brightness\":%d,\"provider\":\"local\"}",
             error ? "false" : "true", vol, light);
    ++local_tools;
    xQueueOverwrite(replies, &r);
}

static bool execute(void *context, local_op_t op, int value, char result[128]) {
    turn_t *t = context;
    event_kind_t kind = op == LOCAL_STATUS ? LOCAL_READ :
                        op == LOCAL_VOLUME ? LOCAL_SET_VOLUME : LOCAL_SET_LIGHT;
    if (!current(t) || now_ms() >= t->deadline ||
        !post((speaker_event_t){.kind = kind, .epoch = t->epoch, .stream = t->stream, .value = value}))
        return false;
    reply_t reply;
    while (current(t) && xQueueReceive(replies, &reply, pdMS_TO_TICKS(800))) {
        if (reply.id == t->stream) {
            strcpy(result, reply.json);
            return true;
        }
    }
    return false;
}

static bool request(turn_t *t, const char *body) {
    if (!current(t) || now_ms() >= t->deadline)
        return false;
    esp_http_client_config_t cfg = {.url = PLAN_CHAT, .method = HTTP_METHOD_POST,
        .crt_bundle_attach = esp_crt_bundle_attach, .disable_auto_redirect = true,
        .timeout_ms = 10000, .buffer_size = 4096, .buffer_size_tx = 1024};
    esp_http_client_handle_t c = esp_http_client_init(&cfg);
    if (!c)
        return false;
    bool ok = false;
    size_t used = 0;
    char auth[208], buf[2048];
    snprintf(auth, sizeof auth, "Bearer %s", config.key);
    if (esp_http_client_set_header(c, "Content-Type", "application/json") != ESP_OK ||
        esp_http_client_set_header(c, "Authorization", auth) != ESP_OK)
        goto out;
    int n = strlen(body);
    if (esp_http_client_open(c, n) != ESP_OK || !current(t) ||
        esp_http_client_write(c, body, n) != n || esp_http_client_fetch_headers(c) < 0 ||
        esp_http_client_get_status_code(c) != 200)
        goto out;
    while (current(t) && now_ms() < t->deadline) {
        int got = esp_http_client_read(c, buf, sizeof buf);
        if (got < 0)
            break;
        if (!got) {
            if (!esp_http_client_is_complete_data_received(c))
                break;
            line[used] = 0;
            ok = used != 0;
            break;
        }
        if (used + got >= 32768 || memchr(buf, 0, got))
            break;
        memcpy(line + used, buf, got);
        used += got;
    }
out:
    esp_http_client_cleanup(c);
    return ok && current(t);
}

static const char *chat(void *context, const char *body) {
    if (!request(context, body))
        return NULL;
    ++local_models;
    return line;
}

static bool speak(turn_t *t, char *text) {
    char *dst = text;
    for (const char *p = text; *p; ++p) {
        if (strchr("#*_~`", *p))
            continue;
        if (strchr("\r\n\t ", *p)) {
            if (dst != text && dst[-1] != ' ')
                *dst++ = ' ';
        } else
            *dst++ = *p;
    }
    *dst = 0;
    return *text && current(t) && local_tts(t->epoch, t->stream, text, line, MAX_LINE) &&
           current(t) && finish_on_stream(t->epoch, t->stream, is_farewell(t->text));
}

static void agent_worker(void *arg) {
    uint32_t epoch = 0;
    cJSON *history = NULL;
    for (;;) {
        turn_t t;
        if (epoch && live != epoch) {
            cJSON_Delete(history);
            history = NULL;
            epoch = 0;
        }
        if (!xQueueReceive(turns, &t, pdMS_TO_TICKS(200)) || !current(&t))
            continue;
        if (epoch != t.epoch) {
            cJSON_Delete(history);
            epoch = t.epoch;
            history = cJSON_CreateArray();
        }
        claw_io_t io = {.context = &t, .chat = chat, .execute = execute};
        char *reply = history ? claw_agent_turn(history, config.model, t.text, &io) : NULL;
        if (reply && speak(&t, reply)) {
            ++local_spoken;
            const char *roles[] = {"user", "assistant"};
            for (int i = 0; i < 2; ++i) {
                cJSON *m = cJSON_CreateObject();
                cJSON_AddStringToObject(m, "role", roles[i]);
                cJSON_AddStringToObject(m, "content", i ? reply : t.text);
                cJSON_AddItemToArray(history, m);
            }
            while (cJSON_GetArraySize(history) > 12)
                cJSON_DeleteItemFromArray(history, 0);
        } else if (current(&t)) {
            speaker_event_t e = {.kind = FAILURE, .epoch = epoch, .stream = t.stream};
            strcpy(e.text, reply ? "语音合成失败" : "模型请求失败");
            post(e);
        }
        free(reply);
    }
}
