#!/usr/bin/env bash
# Run at repository root after IDF has fetched the managed LVGL 8 component.
set -euo pipefail
lv="$PWD/managed_components/lvgl__lvgl"
test -f "$lv/lvgl.h" || { echo "Fetch LVGL with idf.py reconfigure first" >&2; exit 1; }
dir="$PWD/build-dial-host"
mkdir -p "$dir"
flags=(-I"$lv" -DLV_CONF_SKIP=1 -DLV_FONT_MONTSERRAT_18=1 -DLV_FONT_MONTSERRAT_28=1 -DLV_FONT_MONTSERRAT_48=1)
(
    cd "$dir"
    find "$lv/src" -type f -name '*.c' -print0 | xargs -0 -P4 -n8 cc "${flags[@]}" -c
    ar rcs liblvbench.a ./*.o
)
dial=main/dial.c
if [[ "${1:-}" == "--compare-422" ]]; then
    git show 420c066:main/dial.c > "$dir/old_dial.c"
    cc "${flags[@]}" -Imain -Dcaption_font=lv_font_montserrat_18 -DCHECK_OLD_ABSOLUTE \
        tests/dial_host_test.c "$dir/old_dial.c" main/session.c "$dir/liblvbench.a" -lm -o "$dir/test_old"
    "$dir/test_old"
fi
cc "${flags[@]}" -Imain -Dcaption_font=lv_font_montserrat_18 \
    tests/dial_host_test.c "$dial" main/session.c "$dir/liblvbench.a" -lm -o "$dir/test"
"$dir/test"
