#include "echo.h"
#include <assert.h>
#include <stdio.h>

int main(void) {
    echo_text_t spoken = {0};
    assert(!echo_matches(&spoken, "再见"));
    assert(echo_fragment("嗯。"));
    assert(!echo_fragment("停！"));
    assert(!echo_fragment("再见。"));
    assert(!echo_fragment("继续。"));
    assert(!echo_fragment("等一下。"));
    assert(!echo_fragment("结束对话"));
    echo_remember(&spoken, "答案是八。");
    assert(echo_matches(&spoken, "答案是8！"));
    assert(!echo_matches(&spoken, "答案是9。"));
    echo_remember(&spoken, "音量是32。");
    assert(echo_matches(&spoken, "音量是32！"));
    assert(echo_matches(&spoken, "是32"));
    assert(!echo_matches(&spoken, "请再说一遍"));
    assert(!echo_matches(&spoken, "音量是32，调低一点。"));
    echo_remember(&spoken, "好的，明天见。");
    assert(echo_matches(&spoken, "32好的"));
    assert(!echo_matches(&spoken, "结束对话"));
    assert(!echo_matches(&spoken, "再见"));
    echo_remember(&spoken, "松鼠穿过了安静的森林。");
    assert(echo_matches(&spoken, "松鼠穿过安静的森林"));
    assert(echo_matches(&spoken, "松鼠就穿过了安静的森林"));
    assert(!echo_matches(&spoken, "松鼠穿过了安静的森林，等一下"));
    assert(!echo_matches(&spoken, "森林在哪里"));
    for (int i = 0; i < 300; ++i)
        echo_remember(&spoken, "甲");
    assert(!echo_matches(&spoken, "好的"));
    puts("echo test passed");
}
