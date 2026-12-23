#include "echo.h"
#include <string.h>

static int normalize(const char *text, uint16_t *out) {
    int count = 0;
    const unsigned char *p = (const unsigned char *)text;
    while (*p && count < ECHO_CHARS) {
        unsigned ch = *p++;
        if (ch >= 0xe0 && ch < 0xf0 && (p[0] & 0xc0) == 0x80 && (p[1] & 0xc0) == 0x80) {
            ch = ((ch & 15) << 12) | ((p[0] & 63) << 6) | (p[1] & 63);
            p += 2;
            if (ch >= 0x4e00 && ch <= 0x9fff)
                out[count++] = ch;
        } else if ((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'z'))
            out[count++] = ch;
        else if (ch >= 'A' && ch <= 'Z')
            out[count++] = ch + 32;
    }
    // Speech recognition can return 8 for a spoken 八, or vice versa.
    static const uint16_t digits[] = {0x96f6, 0x4e00, 0x4e8c, 0x4e09, 0x56db,
                                      0x4e94, 0x516d, 0x4e03, 0x516b, 0x4e5d};
    for (int i = 0; i < count; ++i)
        if (out[i] >= '0' && out[i] <= '9')
            out[i] = digits[out[i] - '0'];
    return count;
}

// A one- or two-syllable fragment over active speaker output is ambiguous.
// Keep short stop requests available even in the middle of speech.
bool echo_fragment(const char *heard) {
    uint16_t words[ECHO_CHARS];
    int n = normalize(heard, words);
    return n <= 2 && strncmp(heard, "停", 3) && strncmp(heard, "等", 3) &&
           strncmp(heard, "别", 3) && strncmp(heard, "不", 3) &&
           strncmp(heard, "继续", 6) && strncmp(heard, "再见", 6);
}

void echo_remember(echo_text_t *out, const char *text) {
    uint16_t words[ECHO_CHARS];
    int n = normalize(text, words);
    int keep = out->count < ECHO_CHARS-n ? out->count : ECHO_CHARS-n;
    memmove(out->text, out->text + out->count-keep, keep * sizeof *words);
    memcpy(out->text + keep, words, n * sizeof *words);
    out->count = keep + n;
}

// Compare with a substring, allowing ASR substitutions, skipped syllables
// and inserted particles. Require an exact suffix so a new request appended
// to a matching prefix can still interrupt playback.
bool echo_matches(const echo_text_t *spoken, const char *heard) {
    uint16_t words[ECHO_CHARS], row[ECHO_CHARS + 1] = {0};
    int n = normalize(heard, words);
    if (!n || n == ECHO_CHARS)
        return false;
    int allowed = n / 4;
    for (int i = 1; i <= n; ++i) {
        int diagonal = row[0];
        row[0] = i;
        for (int j = 1; j <= spoken->count; ++j) {
            int above = row[j];
            int cost = diagonal + (words[i-1] != spoken->text[j-1]);
            if (above + 1 < cost)
                cost = above + 1;
            if (row[j-1] + 1 < cost)
                cost = row[j-1] + 1;
            row[j] = cost;
            diagonal = above;
        }
    }
    for (int j = 1; j <= spoken->count; ++j) {
        if (row[j] <= allowed && words[n-1] == spoken->text[j-1] &&
            (n < 6 || (j > 1 && words[n-2] == spoken->text[j-2])))
            return true;
    }
    return false;
}
