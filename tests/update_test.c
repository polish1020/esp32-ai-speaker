#include "update_policy.h"
#include <assert.h>
#include <string.h>
#include <stdio.h>
int main(void) {
    char hash[65], msg[160];
    memset(hash, 'a', 64);
    hash[64] = 0;
    assert(update_newer("0.10.0", "0.9.9"));
    assert(!update_newer("1.0.0", "1.0.0"));
    assert(!update_newer("0.9.9", "1.0.0"));
    assert(!update_newer("01.0.0", "0.9.9"));
    assert(!update_newer("1.9.0-rc1", "0.9.9"));
    assert(!update_newer("1.9.12345", "0.9.9"));
    assert(!update_newer("1.9", "0.9.9"));
    assert(!update_newer(NULL, "0.9.9"));
    assert(update_manifest(msg, sizeof msg, "0.3.1", "0.3.0", 1024, hash, "", 2000000000, 1999999999));
    assert(!strcmp(msg, "box-v2-16m-v1 0.3.1 1024 "
                        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 2000000000"));
    assert(
        !update_manifest(msg, sizeof msg, "0.3.1", "0.3.0", 1024, hash, hash, 2000000000, 1999999999));
    assert(!update_manifest(msg, sizeof msg, "0.3.1", "0.3.0", 1024, hash, "", 2000000000, 2000000001));
    assert(
        !update_manifest(msg, sizeof msg, "0.3.1", "0.3.0", 5242881, hash, "", 2000000000, 1999999999));
    assert(
        !update_manifest(msg, sizeof msg, "0.3.1", "0.3.0", 1024, "bad", "", 2000000000, 1999999999));
    update_budget_t budget = {0};
    assert(update_allowed(&budget, hash, 0));
    update_failed(&budget, hash, 1000);
    assert(!update_allowed(&budget, hash, 60999));
    assert(update_allowed(&budget, hash, 61000));
    update_failed(&budget, hash, 62000);
    assert(!update_allowed(&budget, hash, 361999));
    assert(update_allowed(&budget, hash, 362000));
    update_failed(&budget, hash, 370000);
    assert(!update_allowed(&budget, hash, 86400000));
    hash[0] = 'b';
    assert(update_allowed(&budget, hash, 371000));
    update_failed(&budget, hash, 372000);
    assert(budget.starts == 1 && update_allowed(&budget, hash, 432000));
    const char *boot = "0123456789abcdef";
    assert(update_confirmable(true, true, 20, boot, boot));
    assert(!update_confirmable(true, true, 19, boot, boot));
    assert(!update_confirmable(false, true, 21, boot, boot));
    assert(!update_confirmable(true, false, 21, boot, boot));
    assert(!update_confirmable(true, true, 25, boot, "0000000000000000"));
    assert(selection_message(msg, sizeof msg, boot, 0, "agent", 2000000060, 2000000000));
    assert(!strcmp(msg, "box-select-v1 0123456789abcdef 0 agent 2000000060"));
    assert(selection_message(msg, sizeof msg, boot, 4, "local", 2000000060, 2000000001));
    assert(!strcmp(msg, "box-select-v1 0123456789abcdef 4 local 2000000060"));
    assert(!selection_message(msg, sizeof msg, boot, 0, "wake", 2000000060, 2000000000));
    assert(!selection_message(msg, sizeof msg, boot, 0, "local", 2000000060, 2000000060));
    assert(!selection_message(msg, sizeof msg, boot, 0, "agent", 2000000063, 2000000000));
    assert(reboot_message(msg, sizeof msg, boot, 0, 2000000060, 2000000000));
    assert(!strcmp(msg, "box-reboot-v1 0123456789abcdef 0 2000000060"));
    assert(reboot_message(msg, sizeof msg, boot, UINT32_MAX, 2000000060, 2000000000));
    assert(!strcmp(msg, "box-reboot-v1 0123456789abcdef 4294967295 2000000060"));
    assert(!reboot_message(msg, 8, boot, 0, 2000000060, 2000000000));
    assert(!reboot_message(msg, sizeof msg, "bad", 0, 2000000060, 2000000000));
    assert(!reboot_message(msg, sizeof msg, boot, 0, 2000000060, 2000000060));
    assert(!reboot_message(msg, sizeof msg, boot, 0, 2000000063, 2000000000));
    puts("OTA policy passed");
}
