# ESP32 桌面 AI 音箱

**v0.4 · 小豆圆屏与本地 Agent**　面向微雪 **ESP32-S3-Touch-LCD-1.85C-BOX V2** 和同版 BOX-EN。支持[本地小豆](docs/OPERATIONS.md#本地小豆和云端小豆)、[云端小豆 DSH](docs/VOICE.md) 和火山引擎 Seeduplex。三者均需联网，无需常驻电脑。本地小豆在板上编排对话，语音和推理由火山 Agent Plan 提供。

> **刷机前看外壳标签。** 需要 ESP32-S3、Rev2.0、16 MiB Flash、8 MiB PSRAM。用 [V2 标签示例](https://docs.waveshare.net/assets/images/product_05-7a49b04e37110838c0250267342aebd3.webp)、原厂界面 Rev2.0 或 PCB 丝印核实。仅凭外观或 BOX-EN 后缀无法确定硬件版本。V1、RP2350 和 AUDIO-Board 引脚不同，请勿刷入本工程。

**[回家实测清单](docs/HOME_TEST.md)** · **[复制本地 Codex 接手提示词](#交给本地-codex)** · [远程 OTA 与日志](docs/REMOTE.md) · **[到货调试路线与待办](docs/TODO.md)** · [GitHub Issues](https://github.com/polish1020/esp32-ai-speaker/issues) · [开发计划及验收标准](docs/PLAN.md) · [本地会话交接](docs/HANDOFF.md) · [设备管理与恢复](docs/OPERATIONS.md) · [云端工具与模拟器](docs/DEVICE_TOOLS.md)

## 服务器与会话桥接

[服务器交接、迁移和延迟测试](server/README.md) · [私有 DSH 插件](server/dsh-session-bridge) · [米家 MCP](server/mijia-mcp/README.md) · [旧中继源码](server/lx06/model.py) · [微雪双流 TTS](bridge/voice-stream.mjs)

## 当前能调试什么

[浏览器语音实验室](docs/VOICE_LAB.md) · 设备到货前，使用 DSH 同域的 `/speaker/lab/` 测试真实语音、连续追问、插话和首音延迟。打开[音色库](docs/VOICE_LAB.md#音色库)可试听并更换实验室音色。

| 模块 | 已写入代码 | 真机验收要点 |
|---|---|---|
| 圆屏、触摸 | 360 × 360 LVGL 时钟、日期、设置、声波与字幕 | 触控方向、中文缺字、背光 |
| 音频 | ES7210 采集、ES8311 播放、ESP-SR 双麦前端、AEC、WakeNet | 检查真实声道、唤醒率和回声参考 |
| 云端对话 | 服务切换、PCM 分帧、字幕、插话清队列、播完后 45 秒空闲退出 | 需要有权限的火山引擎 Key、实际联网与收听测试 |
| 设备管理 | USB 配网、自动重连、时间同步、局域网 HTTPS、Mac 回环管理页、NVS 设置 | 首次配网、掉线重连和断电保持 |
| 升级 | 两个 5 MiB 应用分区、远程签名清单、HTTPS 取包、试运行确认与回滚 | 验证 A → B、超时回退、确认后重启 |
| 云端控制 | Harness 经 MCP 调用状态、音量、亮度、停止，已切至 V2 实机 | 限时 WSS 与真机回执已验，正式域名待验 |
| 扩展 | 可选 FAT32/exFAT SD 卡与 IP 升级断点缓存、服务切换状态和旧回复隔离 | 0.3.8 内置 20,976 个汉字，天气和音乐见计划 |

已在 V2 真机验证局域网升级、本地小豆语音与音量查询。DSH 限时独立 WSS 和签名 OTA 已通过真机验证。正式域名 443、连续插话与 Seeduplex 仍待实测。请区分[已安装版本和候选代码](docs/TODO.md)。

## 在 Mac 或 Windows 上开始

安装 [ESP-IDF v5.5.2](https://docs.espressif.com/projects/esp-idf/en/v5.5.2/esp32s3/get-started/index.html)，选择 esp32s3。打开已激活 ESP-IDF 的终端，确保 Git、Python 3.10+、OpenSSL 可用。Windows 可用 ESP-IDF PowerShell，确保 OpenSSL 在 PATH 内。

```sh
git clone https://github.com/polish1020/esp32-ai-speaker.git
cd esp32-ai-speaker
git switch fix/usb-audio-diagnostics
idf.py --version
python tools/init.py
idf.py build
python -m unittest discover -s tests -v
```

**从旧版本升级构建环境**　0.4.25 启用 exFAT。0.4.26 要求 WebSocket 客户端使用 PSRAM 栈和缓冲，沿用仓库锁定的 esp_websocket_client 1.9.0。0.4.27 将主任务调到 CPU1，LVGL 刷新周期改为 16 ms。已有工程先备份根目录的 `sdkconfig` 到仓库外并移走原文件，保留 `.local/`。用 ESP-IDF 5.5.2 运行 `idf.py reconfigure build`，让新版 `sdkconfig.defaults` 生效。自定义配置请核对差异后再合入。也可用独立目录 `idf.py -B build-react -D SDKCONFIG="$PWD/build-react/sdkconfig" reconfigure build`（Bash），注意发布工具默认读取 `build/`，不能将旧产物当成新版本。已配对设备先读[交接](docs/HANDOFF.md)。本台 V2 已完成[一次性过渡升级](rescue/README.md)，后续只用常规 OTA。

第一次构建需要联网下载组件和语音模型。目标芯片和默认配置在项目中指定。测试使用本机模拟 HTTPS 设备和刚编译的镜像，无需音箱和云端密钥。

**保存好本机生成的 `.local/`。** 其中有设备证书、私钥与管理令牌。每台音箱使用独立的一份。v0.3.0 起管理身份在 USB 配网时写入 NVS，不再编入应用镜像。请勿分享原厂备份、旧固件或带有设备身份的文件。Wi-Fi 密码与语音密钥在 USB 配置时输入，不写入源码。

## 到货后第一次操作

1. 先用原厂程序确认硬件版本、屏幕和声音。用支持数据的 USB-C 线连接，首次调试可以不装 SD 卡。
2. [备份原机 Flash 并完成首次烧录](docs/OPERATIONS.md#首次烧录)。首次切换分区会清除原设备数据，不能将整个出厂镜像当作 OTA 应用上传。
3. 不配网络也可在时钟页长按中央约一秒、松手播放短测试音。唤醒词为 **“小豆”**，使用 MultiNet5 Q8 模型。老设备需要另行备份和更新模型分区。
4. 关闭串口监视器，用下面的命令配置设备。将 PORT 换成实际串口，如 `/dev/cu.usbmodem1101` 或 `COM5`。输入 2.4 GHz Wi-Fi 名称、密码和可选的火山引擎 API Key。留空会清除直连 Key。云端小豆另用 [USB 语音配对](docs/VOICE.md)，不需要直连 Key。

```sh
python tools/speaker.py setup PORT
```

5. 等设备重启，在路由器客户端列表或 USB 串口的 network 日志中查看 IP。将下面的 IP 换成实际地址，打开终端打印的完整 `http://127.0.0.1:8765/…/` 链接。

```sh
python tools/speaker.py status 192.168.1.50
python tools/speaker.py panel 192.168.1.50
```

6. 首次验证局域网回滚后，可用 [USB 运维配对](docs/REMOTE.md) 启用远程 OTA 与云端诊断。运维密钥与小豆语音配对相互独立。

7. 在底部齿轮设置中选择已配置的服务，点底部箭头返回。说“小豆”或轻点中央，等“我在听”后再提问。可直接插话，再点中央结束。

### 语音指令

唤醒使用本地模型。以下控制词在豆包返回最终转写后由设备精确匹配，依赖联网。请单独说完整指令。

| 说法 | 动作 |
|---|---|
| 音量调高 / 音量调低 | 每次调整 10，范围 0–100 |
| 屏幕调亮 / 屏幕调暗 | 每次调整 10，范围 5–100 |
| 再见 / 小豆再见 | 模型告别播完后退出，中途插话继续聊。“结束对话”作为普通话语 |
| 切换到本地小豆 | 使用 ESP-Claw 和 Agent Plan，需先通过 USB 配置 |
| 切换到云端小豆 / 切换到我的助手 / 切换到小豆 | 连接现有 DSH 小豆会话，默认团子 2.0 |
| 切换到豆包 | 切回 Seeduplex，需独立授权 |

待机时麦克风用于本地唤醒和电平显示。会话开始后音频经小豆网关或直接发送到火山引擎，可能产生费用。首版未实现物理静音，私密场景请断电。

## 交给本地 Codex

复制下面的提示词给本地 Codex。当前这台设备保留已有身份，首次装机步骤仅供新设备使用。

```text
请接手微雪 BOX V2 小豆音箱真机调试。仓库 https://github.com/polish1020/esp32-ai-speaker ，使用 fix/usb-audio-diagnostics。没有仓库时按分支克隆，已有时先查看 git status -sb 和远端进度，保留本地改动。
先读 docs/HANDOFF.md、docs/TODO.md、docs/OPERATIONS.md、docs/REMOTE.md、docs/VOICE.md、docs/VOICE_LAB.md、server/README.md 和 server/mijia-mcp/README.md，核对最新 Issues 与验收记录。

1. 先只读核对当前版本、槽位、pending、模式和上报时间。已有备份、首刷、配对、超时回滚及远程切换测试不重做。保留 .local 身份，凭据在本机隐藏输入。
2. 复用 DSH、小豆工作区、原会话、standard、该会话关闭 Thinking 及团子音色。保持小爱监听和自启关闭。米家只读，音箱工具已切到微雪，先读 get_status 核对 target=device。
3. 现场测试真人“小豆”、字幕、开头卡顿、无人外放十分钟、连续五轮、故事第 50 秒插话、45 秒空闲退出及告别尾音回归。标明实际固件和网关版本。运维通道不能远程开麦。需要合成测试音时只用豆包。
4. 当前处于测试阶段，用户已授权按需操作线上网关、配置、模式切换、OTA 和回归测试，无需逐项询问。先跑离线回归，保留回滚能力，再按 docs/HANDOFF.md 核对部署和设备状态。
5. 0.4.67 起本机使用 docs/REMOTE.md 的长期入口，优先执行 python3 -m tools.cloud_ops --link status。旧临时入口独立关停。保留签名、证书验证和健康检查。
6. 按 docs/TODO.md 的模板记录板型、实际刷入的提交和版本、槽位、实测结果、未解决问题及下一步。区分模拟和真机结果，最后给我一段能直接发给云端 Codex 的交接说明。
```

## 来源

底层代码来自 [微雪官方 V2 工程](https://github.com/waveshareteam/ESP32-S3-Touch-LCD-1.85C/tree/eb7b13a699fe3a1b1a23b49efc459e8caca3bd81/ESP-IDF/ESP32-S3-Touch-LCD-1.85C-Test)，保留 [NOTICE](NOTICE) 与 [Apache-2.0 许可证](LICENSE)。协议参照 [豆包 Seeduplex 实时语音](https://docs.volcengine.com/docs/doubao-voice/end-to-end-real-time-voice-full-duplex-version)。
