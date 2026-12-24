#include "session.h"
#include <assert.h>
#include <stdio.h>

static void test_farewell_tail(void) {
    // Replay offsets are relative to first PCM. Duration is a test variable:
    // the server trace has no measurement of the last DAC write.
    const int asr_at = 121 + 802;
    for (int drain = 121; drain <= asr_at; drain++) {
        const int elapsed = asr_at - drain;
        assert(farewell_tail(AGENT, elapsed, true, true) == TAIL_WAIT);
        assert(farewell_tail(AGENT, elapsed, true, false) == TAIL_CANCEL);
    }
    // A stale epoch or a changed stream wins even at the deadline.
    assert(farewell_tail(AGENT, 1199, true, true) == TAIL_WAIT);
    assert(farewell_tail(AGENT, 1200, true, true) == TAIL_EXIT);
    assert(farewell_tail(AGENT, 1200, false, true) == TAIL_CANCEL);
    assert(farewell_tail(AGENT, 1201, true, false) == TAIL_CANCEL);
    assert(farewell_tail(AGENT, 839, true, true) == TAIL_WAIT);
    assert(farewell_tail(LOCAL, 349, true, true) == TAIL_WAIT);
    assert(farewell_tail(LOCAL, 350, true, true) == TAIL_EXIT);
    assert(farewell_tail(DOUBAO, 350, true, true) == TAIL_EXIT);
}

int main(void) {
    test_farewell_tail();
    session_t s = {0};
    assert(!session_reply(&s, 0, 1));
    session_listen(&s, 10);
    uint32_t first = s.epoch;
    assert(session_reply(&s, first, 12));
    session_listen(&s, 14);
    assert(!session_reply(&s, first, 15));
    assert(!session_expire(&s, 45013));
    assert(session_expire(&s, 45014));
    session_listen(&s, 0);
    s.working = true;
    assert(!session_expire(&s, 150000));
    s.working = false;
    assert(session_reply(&s, s.epoch, 150001));
    assert(!session_expire(&s, 270001));
    session_listen(&s, 270002);
    assert(!session_reply(&s, s.epoch - 1, 270003));
    assert(session_expire(&s, 315002));
    assert(local_switch("切换到小豆！") == AGENT);
    assert(is_farewell("小豆再见。"));
    assert(is_farewell("小豆，再见。"));
    assert(is_farewell("再见"));
    assert(is_farewell("小豆、 再见？"));
    assert(!is_farewell("小豆，请说再见。"));
    assert(is_farewell("再见！"));
    assert(!is_farewell("下次再见"));
    assert(!is_farewell("再见是什么意思？"));
    assert(!is_farewell("结束对话"));
    assert(local_action("再见") == NO_ACTION);
    assert(local_action("小豆再见。") == NO_ACTION);
    assert(local_action("下次再见") == NO_ACTION);
    assert(local_action("再见是什么意思？") == NO_ACTION);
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
    assert(local_action("结束对话") == NO_ACTION);
    assert(adjust_level(6, -10, 5) == 5);
    assert(adjust_level(99, 10, 0) == 100);
    int level = 35;
    for (int i = 0; i < 3; i++)
        level = adjust_level(level, 5, 0);
    assert(level == 50);
    assert(adjust_level(adjust_level(98, 5, 0), -5, 0) == 95);
    assert(local_switch("切换到本地小豆。") == LOCAL);
    assert(local_switch("切换到云端小豆") == AGENT);
    assert(local_switch("不要切换到本地小豆") == -1);
    session_listen(&s, 80000);
    previous = s.epoch;
    session_switch(&s, LOCAL);
    assert(s.phase == IDLE && !session_reply(&s, previous, 80100));
    puts("session tests passed");
}
