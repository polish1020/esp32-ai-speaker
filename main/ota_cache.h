#pragma once
#include <stdio.h>

// The file is untrusted. Only a fresh signed manifest can authorize its use.
// Returns an append-ready stream or NULL if the path is unavailable/foreign.
FILE *ota_cache_open(const char *path, const char *digest, int size, int *offset);
int ota_cache_read_from_start(FILE *file);
