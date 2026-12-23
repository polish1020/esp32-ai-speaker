### ESP-Claw on BOX V2

Adapted from [Espressif ESP-Claw v0.2.0](https://github.com/espressif/esp-claw/tree/31965f93df5d331ed7f215c620fe287fb304fc7c/components/claw_modules/claw_core/src)
under Apache-2.0 (see LICENSE). The C port combines parts of claw_core_context.c,
claw_core_agent_loop.c, llm/claw_llm_types.h, llm/claw_llm_runtime.c and
llm/backends/claw_llm_backend_openai_compatible.c. The synchronous loop uses
the speaker's cancellable transport and UI queue. It limits turns and tools,
checks completion reasons, disables thinking, and omits upstream persistence,
media, event router, logging and runtime backend selection. No upstream firmware
image, Lua code or management server runs on the device.
