// 360 px round LVGL face. Only the UI task reads or mutates these objects.
#include "dial.h"
#include "lvgl.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

LV_FONT_DECLARE(caption_font)
#define BG 0x071421
#define WHITE 0xf3fafb
#define MINT 0x7cebd0
#define MUTED 0x9fb7cb
#define PANEL 0x13293a
#define BLUE 0x8bc6ff
static lv_obj_t *screen, *clock_text, *date_text, *subtitle, *mode, *gear;
static lv_obj_t *settings, *provider, *levels[2], *back;
static lv_obj_t *minutes;
static dial_face_t face;
static int minute_of_day = -1;
static const uint32_t accent[DIAL_FACE_COUNT] = {MINT, 0xffc577, 0xffba94, 0xb8abff};
static dial_action_cb callback;
static phase_t phase;
static bool busy, online, open;
static bool was_online;
static uint32_t offline_since;
static int volume, light, level, frame;
static uint32_t changed, last_frame, touched;
static unsigned taps;
static bool menu_changed;
bool dial_needs_update(void) { return menu_changed; }
static lv_point_t down;
static char words[128];

static void show(lv_obj_t *obj, bool visible) {
    if (visible)
        lv_obj_clear_flag(obj, LV_OBJ_FLAG_HIDDEN);
    else
        lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN);
}

static lv_obj_t *label(lv_obj_t *parent, int x, int y, const lv_font_t *font, uint32_t color) {
    lv_obj_t *l = lv_label_create(parent);
    lv_obj_clear_flag(l, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(color), 0);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_align(l, LV_ALIGN_CENTER, x - 180, y - 180);
    lv_label_set_text(l, "");
    return l;
}

static void set(lv_obj_t *l, const char *value) {
    if (strcmp(lv_label_get_text(l), value))
        lv_label_set_text(l, value);
}

static void pill(lv_draw_ctx_t *ctx, int x, int y, int w, int h, uint32_t color) {
    lv_area_t a = {x-w/2, y-h/2, x-w/2+w-1, y-h/2+h-1};
    lv_draw_rect_dsc_t d;
    lv_draw_rect_dsc_init(&d);
    d.radius = LV_RADIUS_CIRCLE;
    d.bg_color = lv_color_hex(color);
    lv_draw_rect(ctx, &d, &a);
}

static void arc(lv_draw_ctx_t *ctx, int y, int r, int width, int a, int b, uint32_t color) {
    lv_point_t center = {180, y};
    lv_draw_arc_dsc_t d;
    lv_draw_arc_dsc_init(&d);
    d.width = width;
    d.color = lv_color_hex(color);
    d.rounded = true;
    lv_draw_arc(ctx, &d, &center, r, a, b);
}

static void bean(lv_draw_ctx_t *ctx, int y, uint32_t color) {
    pill(ctx, 180, y, 66, 49, color);
    pill(ctx, 170, y, 6, 14, BG);
    pill(ctx, 190, y, 6, 14, BG);
    pill(ctx, 179, y-29, 5, 12, color);
    pill(ctx, 187, y-35, 17, 9, color);
    pill(ctx, 170, y-33, 12, 7, color);
}

static void line(lv_draw_ctx_t *ctx, int x, int y, int x2, int y2, int width, uint32_t color) {
    lv_point_t a = {x,y}, b = {x2,y2};
    lv_draw_line_dsc_t d;
    lv_draw_line_dsc_init(&d);
    d.width = width;
    d.color = lv_color_hex(color);
    d.round_start = d.round_end = true;
    lv_draw_line(ctx, &d, &a, &b);
}

static void radial(lv_draw_ctx_t *ctx, int angle, int inner, int outer, int width, uint32_t color) {
    int dx = lv_trigo_sin(angle), dy = -lv_trigo_sin(angle+90);
    line(ctx, 180+dx*inner/32768, 91+dy*inner/32768,
         180+dx*outer/32768, 91+dy*outer/32768, width, color);
}

static void analog(lv_draw_ctx_t *ctx) {
    if (ctx->clip_area->y1 > 162)
        return;
    arc(ctx, 91, 70, 2, 0, 360, 0x6c5035);
    for (int i = 0; i < 60; ++i)
        radial(ctx, i*6, i%5 ? 61 : 54, 63, i%5 ? 2 : 4, i%5 ? 0x465469 : accent[ANALOG]);
    if (minute_of_day >= 0) {
        radial(ctx, minute_of_day%720/2, -6, 33, 7, WHITE);
        radial(ctx, minute_of_day%60*6, -10, 48, 4, accent[ANALOG]);
        pill(ctx, 180, 91, 12, 12, accent[ANALOG]);
        pill(ctx, 180, 91, 5, 5, BG);
    }
}

static void sunset(lv_draw_ctx_t *ctx) {
    lv_draw_rect_dsc_t sky;
    lv_draw_rect_dsc_init(&sky);
    sky.bg_color = lv_color_hex(0x171833);
    sky.bg_grad.dir = LV_GRAD_DIR_VER;
    sky.bg_grad.stops[0].color = sky.bg_color;
    sky.bg_grad.stops[1].color = lv_color_hex(0xd76d71);
    sky.bg_grad.stops[0].frac = 80;
    lv_area_t a = {0,0,359,223};
    lv_draw_rect(ctx, &sky, &a);
    if (ctx->clip_area->y2 < 160)
        return;
    pill(ctx, 215, 198, 64, 64, 0xffd191);
    pill(ctx, 138, 191, 105, 3, 0xf5a588);
    pill(ctx, 101, 181, 45, 3, 0xf5a588);
    pill(ctx, 257, 205, 70, 3, 0xf49e7d);
    for (int i = 0; i < 2; i++) {
        int x = 115+i*22, y = 170-i*8;
        line(ctx, x-7,y-3,x,y+1,2,BG);
        line(ctx, x,y+1,x+6,y-4,2,BG);
    }
    // Two headlands and their reflections, drawn as spans without bitmaps.
    for (int i = 0; i < 2; ++i) {
        int w = i ? 117 : 175;
        pill(ctx, i ? 360 : 0, 226, w*2, 58, 0x674264);
        pill(ctx, i ? 360 : 0, 236, w*2-60, 66, 0x322e50);
    }
    a.y1 = 224; a.y2 = 359;
    sky.bg_color = sky.bg_grad.stops[0].color = lv_color_hex(0x513959);
    sky.bg_grad.stops[0].frac = 0;
    sky.bg_grad.stops[1].color = lv_color_hex(0x101831);
    lv_draw_rect(ctx, &sky, &a);
    for (int i = 0; i < 6; i++)
        pill(ctx, 215+(i%2 ? 5 : -5), 225+i*5, 70-i*11, 2, i<3 ? 0xffb581 : 0xab6473);
    pill(ctx, 98, 235, 48, 2, 0x855471);
    pill(ctx, 133, 245, 27, 2, 0x855471);
}

static void flip(lv_draw_ctx_t *ctx) {
    if (ctx->clip_area->y1 < 102) {
        pill(ctx, 180, 64, 46, 46, 0xb8abff);
        line(ctx, 141,77,219,51,4,0x7364bf);
        line(ctx, 141,77,203,56,4,0xffcc9d);
        for (int i = 0; i < 6; ++i) {
            int x = 80+i*40, y = (int[]){86,55,35,89,72,94}[i];
            int r = i%3 ? 2 : 5;
            line(ctx,x-r,y,x+r,y,2,WHITE);
            line(ctx,x,y-r,x,y+r,2,WHITE);
        }
    }
    lv_draw_rect_dsc_t tile;
    lv_draw_rect_dsc_init(&tile);
    tile.radius = 18;
    for (int i = 0; i < 2; ++i) {
        int x = 112+i*136;
        lv_area_t a = {x-56,106,x+55,204};
        tile.bg_color = lv_color_hex(i ? 0x473978 : 0x273754);
        lv_draw_rect(ctx, &tile, &a);
        pill(ctx,x,156,114,3,BG);
    }
    pill(ctx,180,144,7,7,accent[FLIP]);
    pill(ctx,180,168,7,7,accent[FLIP]);
}

static void standby(lv_draw_ctx_t *ctx) {
    if (face == ANALOG)
        analog(ctx);
    else if (face == SUNSET)
        sunset(ctx);
    else if (face == FLIP)
        flip(ctx);
    else {
        arc(ctx, 180, 168, 2, 0, 360, PANEL);
        for (int i = 0; i < 60; ++i) {
            int x = 180 + lv_trigo_sin(i*6)*160/32768;
            int y = 180 - lv_trigo_sin(i*6+90)*160/32768;
            int dot = i%5 ? 3 : 6;
            pill(ctx, x, y, dot, dot, i%5 ? 0x29445b : 0x60839b);
        }
        bean(ctx, 92, online ? MINT : MUTED);
    }
    pill(ctx, 180, 286, 48, 48, face == SUNSET ? 0x28223f : PANEL);
    for (int side = -1; side <= 1; side += 2) {
        int x = 180+side*72;
        line(ctx,x,279,x+side*7,286,3,MUTED);
        line(ctx,x,293,x+side*7,286,3,MUTED);
    }
    for (int i = 0; i < DIAL_FACE_COUNT; ++i)
        pill(ctx, 156+i*16, 323, i == (int)face ? 12 : 5, 5, i == (int)face ? accent[face] : 0x51607b);
}

static void paint(lv_event_t *ev) {
    lv_draw_ctx_t *ctx = lv_event_get_draw_ctx(ev);
    if (open) {
        pill(ctx, 180, 107, 228, 48, PANEL);
        for (int row = 0; row < 2; ++row) {
            int y = 177 + row*65, v = row ? light : volume;
            pill(ctx, 64, y, 48, 48, PANEL);
            pill(ctx, 296, y, 48, 48, PANEL);
            pill(ctx, 64, y, 18, 3, WHITE);
            pill(ctx, 296, y, 18, 3, WHITE);
            pill(ctx, 296, y, 3, 18, WHITE);
            pill(ctx, 180, y+14, 146, 6, PANEL);
            int filled = 146*v/100;
            if (filled)
                pill(ctx, 107+filled/2, y+14, filled, 6, row ? BLUE : MINT);
        }
        return;
    }
    if (phase == IDLE) {
        standby(ctx);
        return;
    }
    uint32_t color = phase == SPEAKING ? BLUE : busy ? 0xffc686 : MINT;
    for (int i = 0; i < 3; ++i) {
        int p = (frame + 8*i)%24;
        int r = 38 + p + level*p/24;
        arc(ctx, 100, r, 2, 0, 360, p < 7 ? 0x316876 : p < 15 ? 0x204656 : 0x112e40);
    }
    bean(ctx, 100, color);
    for (int i = -7; i <= 7; ++i) {
        int h = 4 + (level + 1)*(8 - abs(i))*(36000 + lv_trigo_sin((frame*30+i*55+720)%360))/390000;
        pill(ctx, 180+i*10, 222, 5, h, color);
    }
}

static void clock_visible(bool visible) {
    show(clock_text, visible);
    show(minutes, visible && face == FLIP);
    show(date_text, visible);
    show(gear, visible);
}

dial_face_t dial_face(void) { return face; }

void dial_set_face(dial_face_t next) {
    static const int time_y[] = {166,193,91,155};
    static const int date_y[] = {217,238,137,235};
    if (face == next)
        return;
    face = next;
    lv_obj_align(clock_text, LV_ALIGN_CENTER, face == FLIP ? -68 : 0, time_y[face]-180);
    lv_obj_align(date_text, LV_ALIGN_CENTER, 0, date_y[face]-180);
    lv_obj_set_style_text_color(date_text, lv_color_hex(face == SUNSET ? WHITE : MUTED), 0);
    lv_obj_set_style_text_color(gear, lv_color_hex(accent[face]), 0);
    clock_visible(!open && phase == IDLE);
    menu_changed = true;
    lv_obj_invalidate(screen);
}

static void menu(bool visible) {
    if (open == visible)
        return;
    open = visible;
    menu_changed = true;
    touched = lv_tick_get();
    show(settings, open);
    clock_visible(!open && phase == IDLE);
    show(subtitle, !open);
    show(mode, !open && phase != IDLE);
    lv_obj_invalidate(screen);
}

static void touch(lv_event_t *ev) {
    lv_indev_t *input = lv_indev_get_act();
    if (!input)
        return;
    lv_point_t p;
    lv_indev_get_point(input, &p);
    if (lv_event_get_code(ev) == LV_EVENT_PRESSED) {
        down = p;
        touched = lv_tick_get();
        return;
    }
    ++taps;
    int dx = p.x - down.x, dy = p.y - down.y;
    if (abs(dx) > 45 || abs(dy) > 45) {
        if (!open && phase == IDLE && abs(dx) > abs(dy))
            callback(DIAL_SWIPE, dx < 0 ? 1 : -1);
        else if (phase == IDLE)
            menu(!open);
        return;
    }
    if (open) {
        if (p.y >= 278)
            menu(false);
        else if (p.y >= 80 && p.y < 139)
            callback(DIAL_PROVIDER, 0);
        else if (p.y >= 146 && p.y < 273 && (p.x < 102 || p.x > 258)) {
            bool sound = p.y < 210;
            // The display may still show the previous value during a burst of taps.
            callback(sound ? DIAL_VOLUME : DIAL_LIGHT, p.x < 102 ? -5 : 5);
        }
    } else if (phase == IDLE && abs(p.y-286) <= 29 && abs(abs(p.x-180)-76) <= 29)
        callback(DIAL_SWIPE, p.x > 180 ? 1 : -1);
    else if (phase == IDLE && p.y >= 253 && abs(p.x - 180) < 45)
        menu(true);
    else
        callback(phase == IDLE && lv_tick_elaps(touched) >= 700 ? DIAL_TONE : DIAL_TAP, 0);
}

void dial_init(dial_action_cb action) {
    offline_since = lv_tick_get();
    callback = action;
    screen = lv_scr_act();
    lv_obj_clear_flag(screen, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(screen, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_style_bg_color(screen, lv_color_hex(BG), 0);
    lv_obj_add_event_cb(screen, paint, LV_EVENT_DRAW_MAIN, NULL);
    lv_obj_add_event_cb(screen, touch, LV_EVENT_PRESSED, NULL);
    lv_obj_add_event_cb(screen, touch, LV_EVENT_RELEASED, NULL);
    clock_text = label(screen, 180, 166, &lv_font_montserrat_48, WHITE);
    lv_obj_set_style_text_letter_space(clock_text, 2, 0);
    date_text = label(screen, 180, 217, &caption_font, MUTED);
    minutes = label(screen, 248, 155, &lv_font_montserrat_48, WHITE);
    lv_obj_set_style_text_letter_space(minutes, 2, 0);
    show(minutes, false);
    gear = label(screen, 180, 286, &lv_font_montserrat_28, MINT);
    set(gear, LV_SYMBOL_SETTINGS);
    mode = label(screen, 180, 185, &caption_font, MINT);
    show(mode, false);
    subtitle = label(screen, 180, 284, &caption_font, WHITE);
    lv_obj_set_size(subtitle, 218, 74);
    lv_obj_set_style_text_line_space(subtitle, 3, 0);
    lv_label_set_long_mode(subtitle, LV_LABEL_LONG_WRAP);
    settings = lv_obj_create(screen);
    lv_obj_remove_style_all(settings);
    lv_obj_set_size(settings, 360, 360);
    lv_obj_clear_flag(settings, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
    set(label(settings, 180, 50, &caption_font, WHITE), "设置");
    provider = label(settings, 180, 107, &caption_font, MINT);
    set(label(settings, 265, 107, &lv_font_montserrat_18, MUTED), LV_SYMBOL_RIGHT);
    for (int i = 0; i < 2; i++)
        levels[i] = label(settings, 180, 166+i*65, &caption_font, WHITE);
    back = label(settings, 180, 305, &lv_font_montserrat_28, MUTED);
    set(back, LV_SYMBOL_DOWN);
    show(settings, false);
}

void dial_message(const char *text) {
    changed = lv_tick_get();
    size_t len = strlen(text);
    if (len >= sizeof words) {
        text += len - sizeof words + 1;
        while (((unsigned char)*text & 0xc0) == 0x80)
            ++text;
    }
    strcpy(words, text);
}

// The active view only animates the bean/rings and the waveform. The
// largest ring has radius 80 and the tallest bar is 33 pixels high.
static void redraw_meter(void) {
    const lv_area_t rings = {96, 16, 264, 184}, bars = {104, 202, 256, 242};
    lv_obj_invalidate_area(screen, &rings);
    lv_obj_invalidate_area(screen, &bars);
}

void dial_update(const session_t *s, const struct tm *local, bool connected, int vol, int brightness) {
    char buf[96];
    menu_changed = false;
    bool redraw = (phase == IDLE) != (s->phase == IDLE);
    if (!redraw && !open) {
        if (phase != IDLE && (phase != s->phase || busy != s->working))
            redraw_meter();
        if (phase == IDLE && face == BEAN && online != connected) {
            const lv_area_t icon = {144, 49, 216, 120};
            lv_obj_invalidate_area(screen, &icon);
        }
    }
    if (open && !redraw) {
        for (int i = 0; i < 2; i++) {
            if (i ? light == brightness : volume == vol)
                continue;
            int y = 177 + i*65;
            lv_area_t bar = {105, y+10, 255, y+18};
            lv_obj_invalidate_area(screen, &bar);
        }
    }
    phase = s->phase;
    busy = s->working;
    if (online && !connected)
        offline_since = lv_tick_get();
    was_online |= connected;
    online = connected;
    volume = vol;
    light = brightness;
    if (open && (lv_tick_elaps(touched) > 30000 || phase != IDLE))
        menu(false);
    if (redraw) {
        clock_visible(!open && phase == IDLE);
        show(mode, !open && phase != IDLE);
        lv_obj_invalidate(screen);
    }
    if (open) {
        set(provider, s->provider == LOCAL ? "本地小豆" : s->provider == AGENT ? "云端小豆" : "豆包");
        snprintf(buf, sizeof buf, "音量   %d", vol);
        set(levels[0], buf);
        snprintf(buf, sizeof buf, "亮度   %d", brightness);
        set(levels[1], buf);
        return;
    }
    if (phase == IDLE) {
        const char *week[] = {"日","一","二","三","四","五","六"};
        bool synced = local->tm_year >= 124;
        int minute = synced ? local->tm_hour*60+local->tm_min : -1;
        if (face == ANALOG && minute != minute_of_day) {
            const lv_area_t hands = {127, 38, 233, 144};
            lv_obj_invalidate_area(screen, &hands);
        }
        minute_of_day = minute;
        if (synced)
            strftime(buf, sizeof buf, "%H:%M", local);
        else
            strcpy(buf, "--:--");
        if (face == FLIP) {
            buf[2] = 0;
            set(minutes, buf+3);
        }
        set(clock_text, buf);
        if (synced)
            snprintf(buf, sizeof buf, "%d月%d日  周%s", local->tm_mon+1, local->tm_mday, week[local->tm_wday]);
        bool notice = words[0] && lv_tick_elaps(changed) < 3200;
        const char *date = synced ? buf : "正在校时";
        if (!online)
            date = lv_tick_elaps(offline_since) >= 15000 ? "网络未连接" :
                   was_online ? "正在重连" : "正在连接";
        set(date_text, notice ? words : date);
        set(subtitle, "");
        return;
    }
    set(mode, phase == SPEAKING ? "正在说话" : busy ? "正在思考" : "我在听");
    const char *text = lv_tick_elaps(changed) < 6500 || busy ? words : "";
    if (!strcmp(text, "我在听"))
        text = "";
    unsigned count = _lv_txt_get_encoded_length(text);
    if (count > 29)
        text += _lv_txt_encoded_get_byte_id(text, count - 29);
    set(subtitle, text);
}

void dial_meter(int mic, int reference) {
    // Reserve time for the offline keyword decoder while rendering speech.
    if (open || phase == IDLE || lv_tick_elaps(last_frame) < (phase == SPEAKING ? 200 : 100))
        return;
    last_frame = lv_tick_get();
    frame = (frame+1)%24;
    int strength = phase == SPEAKING ? reference*8 : busy ? 0 : mic;
    int next = strength > 3200 ? 20 : strength/160;
    level = next > level ? next : level*3/4;
    redraw_meter();
}

bool dial_settings(void) { return open; }
unsigned dial_taps(void) { return taps; }
