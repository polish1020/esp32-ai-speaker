# 小豆音箱 · 本地与云端 Codex 交接

**接手从 `fix/usb-audio-diagnostics` 开始。** 先读 [TODO 最新验收](TODO.md) 并与真机上报核对。历史版本、测试结果和当时的操作范围按日期查阅。

**测试阶段授权（2026-12-24）**　用户已授权本项目测试所需的线上网关更新、服务重启、配置调整、模式切换、固件发布、OTA、回滚及复测。云端和本地会话可直接按需执行，无需逐项询问。保留设备身份、现有会话与可恢复版本。先确认设备和服务状态，操作后检查实际结果并记录。OTA 的试运行健康检查和设备确认仍须执行。

**12 月 24 日 18 时后更新**　家中为同名多节点网络。新目标 0.4.31 包含 0.4.30 全部改动，新增 [Mesh 弱信号优化](REMOTE.md#0431-及之后的-mesh-选点) 和诊断。上一次确认的真机是 0.4.28 / ota_1，不能按目标版本推断实际版本。查 `private_ops.py status`、`box-trial-431` 和 `box-trial-430`，只让当前发布摘要对应的监测单元处理试运行。若上报长期超时，在 Mesh App 检查音箱到底连到哪个 2.4 GHz 节点。不要以为靠近路由器就一定连接到它。安装后检查 `channel`、`node_changed`、`moves` 和 RSSI 实际变化，再跑[回家实测清单](HOME_TEST.md)。

**12 月 24 日 18:29 续传记录**　0.4.28 不支持独立远程重启或切换 Wi-Fi 节点。18:22:35 的有效上报为 −78 dBm，缓存 107328 字节，服务器发过清单。18:27 已上线[按时间重发策略](REMOTE.md#临时-ip-链路的升级与重试)，未替换固件。18:28:33 至 18:28:38 独立端口多次收到建连请求并回复，未见握手完成。此阶段无法认证请求来源。先核对最新上报，若仍卡住，可在 Mesh 管理端将音箱指定到附近的 2.4 GHz 节点。保留 `box-trial-431`，不要重发不同镜像或重复启用监测。

**0.4.31 发布记录**　北京时间 12 月 24 日 18:17:05 已发布，监测由 `box-trial-431` 接管。18:20:56 设备仍为 0.4.28，SD 缓存 107328 / 4008656 字节，信号 −79 dBm。独立 IP 服务已上线[按 SD 进度续传的策略](REMOTE.md)，接手时查最新状态及 `OTA resume offer`、`OTA interrupted start` 日志。仅以设备上报确认写入量。不要重复创建发布。若未提前撤下，签名清单到期时间为 12 月 25 日 18:17:05，临时 IP 暂定至同日 21:00。确认升级后检查云端模式与 `BOX standby`。

**12 月 24 日 17 时后更新（历史）**　[0.4.30 测试清单](HOME_TEST.md) 和 [待机语音连接](VOICE.md) 已准备好。0.4.29 传输未成功并已撤下，0.4.30 包含这部分改动。新版本使用全信道扫描，按 RSSI 排序选择同一 SSID 下的接入点，不降低 WPA2 配置。若家庭中有多个节点，先核对升级前后的 rssi_dbm、日志间隔和切换耗时。不可从镜像或服务器版本推断已升级，先查设备实际版本、槽位和 pending。

**0.4.30 升级追踪（历史）**　2026 年 12 月 24 日 17:41:10（北京时间）发布 0.4.30。阿里云一次性监测单元 `box-trial-430` 已启动，针对 0.4.28 / ota_1 → 0.4.30 / ota_0，最迟 12 月 25 日 17:41:10 发布到期。接手时先查最新上报、release 和单元日志。单元运行期间不要同时启动其他升级或手动确认。确认后核对 provider 为 agent、日志中有 BOX standby、无待发固件。若发布到期或单元停止，先看设备实际版本、attempt 和 pending。若仍运行旧版，在稳定 Wi-Fi 下重新评估。参见 [监测说明](REMOTE.md#单个发布的试运行监测)。

**12 月 24 日 16 时交接（北京时间，历史）**　真机已确认 0.4.28 / ota_1，回滚槽为 0.4.27 / ota_0。已撤销本轮发布。16:54:38 已验证云端小豆 WSS 认证，设备回报 agent 待机。远程选择仅在当前开机和临时授权期内生效。已通过[一次性过渡固件](../rescue/README.md)和常规 SD 暂存 OTA 完成升级。无需重新升级、配对或格式化。过渡程序已被覆盖，卡根目录 XD22.BAK 和 XD25.PRT 不再参与回滚，可暂留。正常升级缓存使用 XDOTA.PRT。

**可以给本地 Codex 的指令**

> 在原仓库保留本机改动和 .local 身份，拉取 fix/usb-audio-diagnostics，先查 docs/TODO.md 最新记录与真机版本、槽位、pending、AFE、SD 和 provider。不要擦除配对、卡或模型区。已升级的版本不要重刷。检查云端小豆 WSS 和实际唤醒、播报中插话、触摸及告别，对照 docs/REMOTE.md 的时延与丢帧指标记录结果。重编译请用 ESP-IDF 5.5.2、仓库锁定组件和全新 sdkconfig。构建时核实主任务 CPU1、LVGL 刷新周期 16 ms、WebSocket 栈和缓冲区在 PSRAM。

0.4.25 包含触摸修复、性能统计、关闭 Wi-Fi 省电、接收队列调整及 IP 断点续传。0.4.26 将 WebSocket 任务栈和收发缓冲区放到 PSRAM。保留在内部内存的任务负责 Flash、NVS 等操作。新增 WebSocket 回调时不要直接操作 Flash、NVS 或进入睡眠。

0.4.28 保留 0.4.27 的主循环、触摸和上行改进，修正待机唤醒推理期间 UI 长时间得不到调度的问题。稳定待机对照可运行 `python3 -m tools.cloud_ops --private-ip logs -n 20 | python3 -m tools.box_metrics --idle`。将末尾参数改为 `--idle-vad` 可单独检查检测到人声活动但没有唤醒的待机区间。若没有输出，则缺少符合条件的样本。实际点按、唤醒或插话仍需现场测量。详见 [TODO 最新验收](TODO.md)。

**远程调试**　通过 Workbench 使用 [IP 运维入口](REMOTE.md#微雪独立-ip-运维窗口) 和 [WSS 语音回放](VOICE.md#ip-入口真实服务回放)。两个临时入口定于北京时间 2026-12-25 21:00 停止，到期后[复核清理](REMOTE.md#临时入口到期复核)。重启会恢复已保存的模式。需要云端小豆时，待设备健康空闲后执行 `python3 -m tools.cloud_ops --private-ip select agent`，用新上报核对。运维协议不支持远程开麦。真人唤醒、收音和听感按现场测试记录。

**本台微雪 V2 已备份、首刷、配网和配对。** 先核对[最新验收记录](TODO.md)和设备状态。保留原有身份、密钥与模型，不要重复擦除。家庭网络至原域名 443 的板端 TLS 仍受阻，临时 IP 入口已通过真机握手。当前可在[本地小豆](OPERATIONS.md#本地小豆和云端小豆)模式验证语音和圆屏。

## 先恢复现场

**现在只调微雪 BOX V2。** [本地接手提示词](../README.md#交给本地-codex)可以直接复制。先执行 `git status -sb`、`git fetch origin` 和 `git log --oneline -10 origin/fix/usb-audio-diagnostics`，核对本地分支和最新 Issue。工作树干净且可快进时再同步。已有服务器保持运行，无需在 Mac 开公网端口。

- **会话**　浏览器与微雪通过 `speaker-voice → box-voice.socket → model.py → dsh-session-bridge` 进入同一 DSH 进程、原小豆工作区和绑定会话。保留 `standard`、该会话的 `xiaodouThinking=off`、记忆和工具。继续通过 Agent Plan 使用豆包流式 ASR、DSH 增量回答和双向流式 TTS，默认团子 2.0。Seeduplex 直连另需授权，不经过这条链路。
- **旧服务**　`lx06.service`、`lx06-ai.socket` 均已停止且禁用自启。不要为调试微雪或米家重新启用。保留旧路径中的会话绑定、Python 中继和单元模板，见[服务器迁移](../server/README.md#新服务器部署)。
- **浏览器基线**　在自己的 DSH 主站登录后打开 `/speaker/lab/`。先用耳机，结束并释放连接后再上板。两者共用一个语音名额。可在 `/speaker/lab/voices.html` 试听并选择，浏览器选择不会同步到音箱。详见[语音实验室](VOICE_LAB.md)。
- **家居**　小豆工作区内，网页、实验室和微雪 DSH 都能使用[米家 MCP](../server/mijia-mcp/README.md)。授权保存在服务器，无需在板上登录小米。先查状态，结果不明先读回。另一个[音箱 MCP](DEVICE_TOOLS.md)负责音箱本身的四项工具，#7 前目标仍为模拟器。模拟音箱不会隔离真实米家调用。

## 语音回归顺序

| 操作 | 预期与检查点 |
|---|---|
| 实验室单喊“小豆”，再试“小豆，讲个故事” | 单喊时模型回答一次，连说时只提交问题。点击光球静默进入。网页待唤醒会上传音频，真机在时钟页离线检测“小豆”。板端语音唤醒会在 session.create 中给新版 DSH 网关附带 wake=true，旧网关仍可静默进入 |
| 问“家里的灯开着吗”，必要时补充房间 | 检查 DSH 工具轨迹，目标不明先追问，只读设备状态。语音中不念内部 ID。换到普通工作区检查没有自动挂载米家 |
| 连聊五轮，讲两分钟故事，在第 50 或 90 秒插话 | 清掉旧音频，继续原会话。普通回答在播放队列排空后开始 45 秒空闲计时。另测无人说话时外放十分钟，检查自答与丢帧 |
| 单独说“再见”或“小豆再见” | 让模型回答最后一轮，听完告别再退出。进度播报不触发退出。“结束对话”按普通话语处理，手动结束仍立即断开 |
| 再说“再见”，分别在等待、播报和尾音时插话 | 取消本次退出，接入新问题，旧包不应断开新一轮。实验室另测点击“打断”。最后完整告别一次，检查麦克风和连接释放 |

**定位退出问题**　`bridge/voice.mjs` 在告别最终音频的 `response.output_audio.done` 上设置 `end_session=true`。这时客户端可能还有音频。`bridge/lab/app.js` 等播放完成再等 350 ms 并复核响应 ID。板端 `main/duplex.c` 在 DSH 路径读标记，在直连路径根据最终转写判断。`main/voice.c` 排入 FAREWELL，等尾音窗口并校验会话和流编号，`main/main.c` 处理 FAREWELL_END。不要收到转写就断开。0.4.20 的尾音保护为 350 ms。真机 0.4.22 已将板端 DSH 改为 1200 ms，浏览器、本地小豆和豆包直连保持原值。详见[离线复现](VOICE.md#告别与回采离线复现)。

**已验证的边界**　此前用合成语音在正式网关打断告别，追问灯的状态，DSH 实际调用了 `mcp__mijia__get_device_properties`，该轮没有退出。再次完整告别收到带退出标记的音频。此结果只覆盖服务端链路。真实麦克风、尾音、双麦 AEC、连续对话、实体设备写入和 OTA 仍按 [TODO](TODO.md) 逐项验收。

## 在本地和云端之间切换

新会话从 Git 和 Issues 恢复进度，不依赖上一段聊天。先核对当前分支、未提交改动、已完成的验收记录及真机运行版本。下文描述首次调试起点。若已有首刷记录，从最后通过的步骤继续，避免再次擦机。

| 工作 | 推荐环境 | 交接依据 |
|---|---|---|
| 版本确认、备份、首刷和 USB 配对 | 家中 Mac 或 Windows，接数据线 | #1–#3，见[操作手册](OPERATIONS.md)和[语音配对](VOICE.md) |
| 局域网 OTA 与回滚 | 同一网络的电脑，保留首刷身份 | [#5](https://github.com/polish1020/esp32-ai-speaker/issues/5) 记录旧版 → 新版 → 超时回退，再更新、手动确认、重启验证 |
| 固件改动、编译、自动测试和服务端开发 | 随时可交给云端 Codex | 提交源码和测试结果。服务器权限需单独连接，仓库不含生产凭据 |
| 正式更新与声学验收 | 首次 USB 配对后可从云端发布应用，声学验收仍需现场试听 | 记录设备实际运行的提交、版本、槽位、pending 和测试结果 |

**配对和验收优先级**　先确认家庭网络能访问语音入口，再走小豆 DSH。用“小豆”验证本地唤醒，重点测连续五轮、播放时不自答、长故事中途打断和播完后 45 秒退出。按[语音验收](VOICE.md)记录结果，云端 BOX 网关和本地小豆分别记录回采过滤次数，浏览器实验室不走 BOX 过滤。检查误拦短句及同词追问。Seeduplex 另行验收。

**换电脑**　首刷后私下备份同一台设备的 `.local/device.crt`、`.local/device.key` 和 `.local/token`。更换局域网管理电脑时先恢复这三项。自 v0.3.0 起，设备管理身份随 USB 配网写入 NVS，云端构建不需要它们。云端可使用临时身份跑离线测试。旧版镜像和原始备份仍然保密。

**家里电脑关机后继续开发**　已配对的设备可直接按[远程 OTA 和日志](REMOTE.md)操作。现有 ECS 已装 speaker-ops，管理员通过 Workbench CLI 发布固件和读取事件。普通 Agent、语音和 MCP 工具都没有发布权限。保持双 5 MiB 分区。音乐等大文件优先使用 SD，不把持续日志写入 Flash。本台已完成首刷、配对和远程升级。断网回退和声学结果查最新验收。不要把模拟上报记成真机通过。

### 结束本地调试时

按 [验收记录模板](TODO.md#每次验收记录) 在对应 Issue 留下脱敏结果，注明实际刷入的提交与最新源码是否相同、下一项操作和未解决的问题。推送已验证的代码并核对远端提交。设备身份、原厂备份、语音令牌和家庭资料只留在私有位置。

切回云端时可以直接发送以下内容。

> 请读取 docs/HANDOFF.md、docs/TODO.md、docs/VOICE.md、docs/VOICE_LAB.md、docs/REMOTE.md、server/README.md 和 server/mijia-mcp/README.md，核对最近提交与 GitHub Issue 中最后一次真机验收。继续首个未完成项，区分模拟测试和实测。保留小豆原会话及工作区，不重置配对。需要家庭网络、USB 或实际试听时，给出本地复测步骤并记录尚未验证的部分。

## 服务器开发交接

服务器任务先读[服务端说明](../server/README.md)，本地克隆后可独立跑离线测试。继续使用现有服务器时保留当前账号、工作区、会话绑定和设备凭据。不要重新加载旧 lx06-voice。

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
| `main/duplex.c` | 小豆网关和 Seeduplex WSS、鉴权、事件与分片重组，API 变更优先检查这里 |
| `main/session.c` | 会话代号、超时、服务选择和中文控制词，能够脱离 IDF 测试 |
| `main/control.c` | USB 设置、Wi-Fi、SNTP、HTTPS 管理和 OTA 回滚确认 |
| `main/ops.c`、`main/update_policy.c` | 诊断事件、验签、版本检查、备用分区写入与试运行确认 |
| `server/ops/`、`tools/cloud_ops.py` | ECS 独立运维服务与管理员 CLI |
| `main/device_tools.c` | 设备主动连 WSS，校验工具请求、时效和回执 |
| `bridge/lab/`、`bridge/voice*.mjs` | 语音实验室、音色库、ASR、DSH 会话和流式合成 |
| `server/dsh-session-bridge/`、`server/mijia-mcp/` | 绑定小豆会话、语音追问与米家工作区工具 |
| `bridge/` | Harness MCP、设备桥和模拟器，见[工具联调](DEVICE_TOOLS.md)。微信旧适配器已退出部署 |
| `tools/` | 开发身份生成、管理命令行和仅监听 127.0.0.1 的控制面板 |

## 联调注意事项

- 首刷前可按[无凭据探测](DEVICE_TOOLS.md#从家庭网络检查入口)检查云端工具入口。503 不影响离线硬件和豆包直连验收。
- 服务器目标保持模拟器，直到 #7 开始。先用普通 Harness 会话核对返回的 target。不要通过微信试验音箱工具。
- mic_peak 是两个麦克风峰值的较大值，单路失效也可能有电平。确认两路时临时分别统计 RMNM 中索引 1 和 3 的峰值，与参考索引 0 对照。

- 0.3.8 的字幕与服务标签从应用分区读取 Noto Sans SC 点阵，覆盖 U+4E00 至 U+9FEF、常用中文标点，英文回退至 Montserrat。构建无需联网下载字体或插卡。缺字时先对照码点与 tools/make_caption_font.py 的范围，扩展汉字与 emoji 未覆盖。字体授权见 main/fonts/OFL.txt。
- 当前唤醒使用 mn5q8_cn，只允许“小豆”触发。旧模型分区仅含 wn9_hilexin 时只能点按。先确认本地 AFE 能输出，再测云端。无 Key 时触屏或唤醒出现检查网络、时间与 Key 的提示是预期行为。首版通话建议等连接完成再开口。
- 上行 PCM 为 16 kHz、单声道、16 bit、每 20 ms 640 字节。下行选择 24 kHz pcm_s16le，板端转 16 kHz 后复制为立体声。先验证速率、音调与声道顺序，再调降噪。首版采样率转换用于语音调试。
- 当前收到云端转写开始事件就清空播放队列，按响应 ID 过滤旧包。真实插话时延和 AEC 效果待测。若旧回复残留，先检查事件顺序和本地输出缓存。
- [云端工具](DEVICE_TOOLS.md) 已用模拟器验证。[小豆语音联调](VOICE.md) 已用正式域名和模拟音频跑通两轮。先验硬件和家庭网络，再单独配对语音。优先验证回声、长播报插话和共享上下文。
- 观察板上 3.3 V 电源、软件复位原因与空闲内存。检查新版本能否联网并收到 AFE 数据再确认 OTA。程序崩溃或 USB 重新枚举时重新确认串口。
- 电脑端测试覆盖 C 会话逻辑和模拟 HTTPS 设备。无法替代固件端网络、存储、音频和回滚测试。

## 技术资料

[微雪硬件资料](https://docs.waveshare.net/ESP32-S3-Touch-LCD-1.85C/) · [ESP-IDF 示例](https://docs.waveshare.net/ESP32-S3-Touch-LCD-1.85C/ESP-IDF/) · [V2 原理图](https://www.waveshare.net/w/upload/3/3a/ESP32-S3-Touch-LCD-1.85C_V2.pdf) · [乐鑫 OTA](https://docs.espressif.com/projects/esp-idf/en/v5.5.2/esp32s3/api-reference/system/ota.html) · [Seeduplex 协议](https://docs.volcengine.com/docs/doubao-voice/end-to-end-real-time-voice-full-duplex-version)
