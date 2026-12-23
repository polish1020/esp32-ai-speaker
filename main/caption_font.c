// Noto Sans SC subset. See fonts/OFL.txt and tools/make_caption_font.py.
#include "lvgl.h"

extern const uint8_t caption_data[] asm("_binary_caption_2bpp_start");

static int index_of(uint32_t c) {
    // Keep the common path constant-time. No glyph table in RAM.
    const int han = 0x9ff0 - 0x4e00;
    if (c >= 0x4e00 && c < 0x9ff0)
        return c - 0x4e00;
    if (c >= 0x3000 && c <= 0x301f)
        return han + c - 0x3000;
    if (c >= 0xff01 && c <= 0xff5e)
        return han + 32 + c - 0xff01;
    static const uint16_t extra[] = {0xb7, 0x2014, 0x2018, 0x2019, 0x201c, 0x201d, 0x2026, 0x2103};
    for (unsigned i = 0; i < sizeof extra / sizeof extra[0]; i++)
        if (c == extra[i])
            return han + 32 + 94 + i;
    return -1;
}

static bool describe(const lv_font_t *font, lv_font_glyph_dsc_t *g, uint32_t c, uint32_t next) {
    if (index_of(c) < 0)
        return false;
    *g = (lv_font_glyph_dsc_t){.adv_w = 18, .box_w = 18, .box_h = 20, .ofs_y = -4, .bpp = 2};
    return true;
}

static const uint8_t *bitmap(const lv_font_t *font, uint32_t c) {
    int i = index_of(c);
    return i < 0 ? NULL : caption_data + i * (18 * 20 / 4);
}

const lv_font_t caption_font = {.get_glyph_dsc = describe,
                                .get_glyph_bitmap = bitmap,
                                .line_height = 22,
                                .base_line = 5,
                                .fallback = &lv_font_montserrat_18};
