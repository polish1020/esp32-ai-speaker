#include "ota_cache.h"
#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <unistd.h>

static const char magic[] = "BOX-V2-OTA-CACHE-v1\n";
enum { HEADER = sizeof magic - 1 + 64 };

int ota_cache_read_from_start(FILE *file) {
    return fseek(file, HEADER, SEEK_SET);
}

FILE *ota_cache_open(const char *path, const char *digest, int size, int *offset) {
    *offset = 0;
    if (size <= 0 || size > 5 * 1024 * 1024 || strlen(digest) != 64 ||
        strspn(digest, "0123456789abcdef") != 64)
        return NULL;
    char header[HEADER + 1];
    FILE *file = fopen(path, "r+b");
    if (file) {
        // Never truncate or remove an unrelated file with the same name.
        if (fread(header, 1, HEADER, file) != HEADER ||
            memcmp(header, magic, sizeof magic - 1) || fseek(file, 0, SEEK_END))
            goto fail;
        header[HEADER] = 0;
        const char *old = header + sizeof magic - 1;
        long end = ftell(file);
        if (end < HEADER || end > HEADER + 5 * 1024 * 1024 || strspn(old, "0123456789abcdef") != 64)
            goto fail;
        if (!strcmp(old, digest) && end - HEADER <= size) {
            *offset = (int)end - HEADER;
            return file;
        }
        if (fclose(file) || unlink(path))
            return NULL;
    } else if (errno != ENOENT) {
        return NULL;
    }
    int fd = open(path, O_CREAT | O_EXCL | O_RDWR, 0600);
    if (fd < 0)
        return NULL;
    file = fdopen(fd, "r+b");
    if (!file) {
        close(fd);
        unlink(path);
        return NULL;
    }
    memcpy(header, magic, sizeof magic - 1);
    memcpy(header + sizeof magic - 1, digest, 64);
    if (fwrite(header, 1, HEADER, file) == HEADER && !fflush(file))
        return file;
    fclose(file);
    unlink(path);
    return NULL;
fail:
    fclose(file);
    return NULL;
}
