# 本地 Codex 交接

**下一项任务是 [#1 确认板型并备份](https://github.com/polish1020/esp32-ai-speaker/issues/1)。** 先看[调试路线与任务索引](TODO.md)。 先用 [README](../README.md) 完成构建，再执行 [设备操作手册](OPERATIONS.md)。未收到设备时继续离线验证，不要标记真机项目完成。

## 服务器开发交接

已有小爱和微雪服务共用 dsh-session-bridge。服务器任务先读 [服务端说明](../server/README.md)，本地克隆后可单独跑三套测试。继续使用现有服务器时保留当前账号、工作区、会话绑定和设备凭据。不要重新加载旧 lx06-voice。

## 开始前

1. 读取工作树与未提交改动，保留用户修改。确认硬件全称。ESP32-S3 型号检测无法区分 BOX V1/V2。如果实物不同，先记录差异，保持现有 V2 路径，单独移植板级驱动。
2. 使用已激活的 ESP-IDF v5.5.2 终端，在仓库根目录运行 `python tools/init.py`。已有身份会保留。不要覆盖原机备份，不要将密码、令牌或包含它们的文件放进 Git。
3. 编译、验证镜像并运行测试。Mac/Linux 还可用系统 C 编译器跑独立会话测试。

```sh
idf.py build
python -m esptool --chip esp32s3 image_info build/ai_speaker.bin
python -m unittest discover -s tests -v
cc -std=c11 -Wall -Wextra -Werror -I main tests/session_test.c main/session.c -o build/session_test
./build/session_test
```

4. 有硬件后，依次完成 USB 备份、首刷、无密钥本地自检、配网管理、试运行回退、真实语音。先使用低音量。请用户在本机隐藏输入处填写凭据，禁止索取聊天中的明文 Key。
5. 每次调试记录版本、板型、操作、预期、实测结果和待修问题。按[验收标准](PLAN.md)核对，在相应 Issue 记录结果。遇到硬件故障优先保存脱敏日志与复现条件。

## 代码地图

| 文件 | 职责 |
|---|---|
| `components/board_audio/` | 微雪 V2 的 I²C、I²S、ADC/DAC 和原始四通道输入。上游目录名包含 AUDIO_Board，实际选用的是 1.85C V2 示例内的版本 |
| `main/vendor/` | ST77916、CST816、TCA9554、LVGL 显示与触摸 |
| `main/main.c` | 启动顺序、SD 挂载、时钟、触摸、UI 队列、控制指令与设置持久化 |
| `main/voice.c` | WakeNet、AFE、采集与播放任务、分帧、重采样、测试音与打断清队列 |
| `main/duplex.c` | Seeduplex WSS、鉴权、事件与分片重组，API 变更优先检查这里 |
| `main/session.c` | 会话代号、超时、服务选择和中文控制词，能够脱离 IDF 测试 |
| `main/control.c` | USB 设置、Wi-Fi、SNTP、HTTPS 管理和 OTA 回滚确认 |
| `main/device_tools.c` | 设备主动连 WSS，校验工具请求、时效和回执 |
| `bridge/` | Harness MCP、设备桥和模拟器，见[工具联调](DEVICE_TOOLS.md)。微信旧适配器已退出部署 |
| `tools/` | 开发身份生成、管理命令行和仅监听 127.0.0.1 的控制面板 |

## 联调注意事项

- 首刷前可按[无凭据探测](DEVICE_TOOLS.md#从家庭网络检查入口)检查云端工具入口。503 不影响离线硬件和豆包直连验收。
- 服务器目标保持模拟器，直到 #7 开始。先用普通 Harness 会话核对返回的 target。不要通过微信试验音箱工具。
- mic_peak 是两个麦克风峰值的较大值，单路失效也可能有电平。确认两路时临时分别统计 RMNM 中索引 1 和 3 的峰值，与参考索引 0 对照。

- 当前待机页以英文诊断信息为主，使用 LVGL 内置有限 CJK 字库。显示方框时先检查字体，不能据此判断 ASR 失败。
- 唤醒模型为 wn9_hilexin。先确认本地 AFE 能输出，再测云端。无 Key 时触屏或唤醒出现检查网络、时间与 Key 的提示是预期行为。首版通话建议等连接完成再开口。
- 上行 PCM 为 16 kHz、单声道、16 bit、每 20 ms 640 字节。下行选择 24 kHz pcm_s16le，板端转 16 kHz 后复制为立体声。先验证速率、音调与声道顺序，再调降噪。首版采样率转换用于语音调试。
- 当前收到云端转写开始事件就清空播放队列，按响应 ID 过滤旧包。真实插话时延和 AEC 效果待测。若旧回复残留，先检查事件顺序和本地输出缓存。
- [云端工具](DEVICE_TOOLS.md) 已用模拟器验证。[小豆语音联调](VOICE.md) 已用正式域名和模拟音频跑通两轮。先验硬件和家庭网络，再单独配对语音。优先验证回声、长播报插话和共享上下文。
- 观察板上 3.3 V 电源、软件复位原因与空闲内存。检查新版本能否联网并收到 AFE 数据再确认 OTA。程序崩溃或 USB 重新枚举时重新确认串口。
- 电脑端测试覆盖 C 会话逻辑和模拟 HTTPS 设备。无法替代固件端网络、存储、音频和回滚测试。

## 技术资料

[微雪硬件资料](https://docs.waveshare.net/ESP32-S3-Touch-LCD-1.85C/) · [ESP-IDF 示例](https://docs.waveshare.net/ESP32-S3-Touch-LCD-1.85C/ESP-IDF/) · [V2 原理图](https://www.waveshare.net/w/upload/3/3a/ESP32-S3-Touch-LCD-1.85C_V2.pdf) · [乐鑫 OTA](https://docs.espressif.com/projects/esp-idf/en/v5.5.2/esp32s3/api-reference/system/ota.html) · [Seeduplex 协议](https://docs.volcengine.com/docs/doubao-voice/end-to-end-real-time-voice-full-duplex-version)
