#include "session.h"
#include <assert.h>
#include <stdio.h>
int main(void) {
    session_t s = {0};
    assert(!session_reply(&s, 0, 1));
    session_listen(&s, 10);
    uint32_t first = s.epoch;
    assert(session_reply(&s, first, 12));
    session_listen(&s, 14);
    assert(!session_reply(&s, first, 15));
    assert(!session_expire(&s, 30013));
    assert(session_expire(&s, 30014));
    session_listen(&s, 40000);
    uint32_t previous = s.epoch;
    session_switch(&s, AGENT);
    assert(s.provider == AGENT && s.phase == IDLE);
    assert(!session_reply(&s, previous, 40001));
    assert(local_switch("切换到豆包。") == DOUBAO);
    assert(local_switch("切换到我的助手") == AGENT);
    assert(local_switch("不要切换到我的助手") == -1);
    assert(local_switch("切换到豆包了吗") == -1);
    assert(local_action("音量调高。") == LOUDER);
    assert(local_action("请不要结束对话") == NO_ACTION);
    assert(local_action("结束对话") == END_CHAT);
    assert(adjust_level(6, -10, 5) == 5);
    assert(adjust_level(99, 10, 0) == 100);
    puts("session tests passed");
}
