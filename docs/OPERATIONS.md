# 首次烧录、管理与恢复

已配对的微雪 0.4.67 使用[长期管理与 OTA](REMOTE.md#已配对音箱的长期入口)，日常操作用 `--link`。保留 NVS、原分区与配对。家庭公网地址变化无需重装或重新授权。下面的首次烧录步骤不适用于已迁移设备。

## 首次烧录

**仅用于 ESP32-S3-Touch-LCD-1.85C-BOX V2 / BOX-EN V2。** 先完成 [README](../README.md) 的本地初始化、构建与测试。下面例子中的 PORT 和 IP 都是占位符，逐条替换后执行。

### 1. 识别与备份

断开其他开发板，连接音箱前后各运行一次端口列表，核对新增设备。关闭占用串口的程序。

```sh
python -m serial.tools.list_ports -v
python -m esptool --chip esp32s3 -p PORT flash_id
python -m esptool --chip esp32s3 -p PORT get_security_info
```

确认芯片为 ESP32-S3，Flash 为 16 MB，并通过机身或原厂程序确认 Rev2.0。若已启用安全启动或 Flash 加密，暂停通用烧录流程，先核对设备自己的烧录和恢复要求。若无法握手，按住 BOOT，短按 RESET 后松开 BOOT，再检查端口。

在本地保存首次备份，同名文件已存在时先换文件名，避免覆盖。

```sh
python -m esptool --chip esp32s3 -p PORT read_flash 0 0x1000000 .local/factory-v2.bin
python -c "from pathlib import Path; import hashlib; b=Path('.local/factory-v2.bin').read_bytes(); assert len(b)==16777216; print(hashlib.sha256(b).hexdigest())"
```

将摘要和副本保存在个人备份位置。备份可能含设备配置，禁止上传。读回校验失败时不要继续。

### 2. 写入完整开发版本

以下操作会擦除设备 Flash。确认设备、备份和用户对刷机的授权后，只在首次迁移时运行。无需插卡。

```sh
idf.py -p PORT erase-flash
idf.py -p PORT flash monitor
```

观察启动日志、屏幕、触摸与声音。按 Ctrl+] 退出监视器。首次刷写包括引导程序、分区表、OTA 初始数据、应用和唤醒模型。应用文件不能独立完成首次刷写。

### 配网前检查音频

先关闭串口监视器。未配网时，通过 USB 发送一行 `audio?`（LF 结尾）可读取一次 AFE 最近 3 秒是否有数据和四路瞬时峰值。以下示例每 50 ms 采样一次，持续约 15 秒。先保持安静，再分别靠近两支麦说话，最后安静时长按屏幕播放低音量测试音，观察参考信号是否同步升高并回落。

```sh
python - PORT <<'PY'
import serial, sys, time
with serial.Serial(sys.argv[1], 115200, timeout=0.2) as port:
    port.reset_input_buffer()
    for _ in range(300):
        port.write(b"audio?\n")
        line = port.readline()
        if b"RMNM=" in line:
            print(line.decode(errors="replace").strip())
        time.sleep(0.05)
PY
```

`RMNM` 依次为播放参考、麦 1、空通道、麦 2。查询不录音、不保存设置。配网后使用局域网状态的 `channels`。

### 3. 配网

```sh
python tools/speaker.py setup PORT
```

局域网证书、私钥、管理令牌和网络配置通过 USB 发送，收到 SETUP_OK 后重启。Wi-Fi 使用 WPA2 或兼容模式，SSID 至多 32 字节，密码 8–63 字节。Key 取自火山引擎已开通 Seeduplex 的账号，输入为空时仅关闭 Seeduplex。使用 [小豆 DSH](VOICE.md) 另行配对。更换网络也使用此命令。出现 Offline 时检查路由器 2.4 GHz、密码及客户端隔离。时间未同步时检查 NTP 和 DNS。

## 同一局域网管理

音箱提供 HTTPS 接口。电脑上的命令行工具先验证设备证书指纹对应的完整证书，再发送管理令牌。浏览器管理界面只在启动 panel 后可用，关闭工具不会中断音箱直连云端。

```sh
python tools/speaker.py status IP
python tools/speaker.py diagnostics IP
python tools/speaker.py panel IP
python tools/speaker.py control IP tone
python tools/speaker.py control IP volume=35
python tools/speaker.py control IP brightness=60
python tools/speaker.py control IP face=2
python tools/speaker.py control IP guard=1
python tools/speaker.py control IP stop
python tools/speaker.py control IP doubao
```

- `GET /api/status` 返回版本、应用槽、试运行状态、IP、设备设置、会话状态、音频峰值、AFE 就绪标记、SD 挂载状态、堆内存和运行时间。主循环定期更新快照。
  `heap` 包含 PSRAM。`largest_internal` 是片内可按字节分配的最大连续空闲块（字节）。唤醒后若串口提示 `Error create websocket task`，检查是否能容纳 10240 字节的任务栈。升级旧构建目录时，确认本机 `sdkconfig` 中 `CONFIG_SPIRAM_MALLOC_ALWAYSINTERNAL=1024`，再运行 `idf.py reconfigure build`。仅修改默认配置不会覆盖已有值。
- `POST /api/control` 接收一条文本指令。除上述命令外还有 `agent`、`local`、`voice=0..8`（云端小豆下次会话生效）和 `confirm`。收到 queued 表示进入队列，随后检查实际状态。
- `POST /api/ota` 接收应用镜像，附带 X-SHA256。使用配套工具上传。不要把管理接口开放到公网。

### 待机表盘和打断方式

待机时左右滑动，或轻点齿轮两侧的箭头。四种表盘依次为小豆、金针、落日、星轨，对应 `face=0..3`。点齿轮或上下滑动进入设置。中央轻点和长按仍为对话和测试音。表盘每分钟更新时间，无秒针动画。

在已配对的管理面板切换表盘或打断方式。两项只在待机时接受，写入设备偏好后重启保持。回读 `status` 中的 `face`、`guard` 核对实际结果。选择“喊小豆打断”时，播报中先单独叫名字，等屏幕回到“我在听”再问。点中央仍能直接停止。选择“自由插话”恢复边播边听，大音量下可能把外放当作提问。

### 区分 Wi-Fi、工具和对话故障（0.4.46 起）

诊断表中 `cpu0`、`cpu1` 是上条记录至本条记录的平均忙碌百分比，按上一行的状态归类。101 表示无有效区间，面板显示横线。短于 250 ms 或超过采样时限的间隔不用于统计。`internal_free` 为当前片内可用字节，`internal_min` 是低水位。`rx_overruns`、`tts_gaps`、`wake_compute_ms` 为本次启动累计值。高频状态查询本身会占用处理时间，做性能对照时优先事后读取历史。

时钟页开机显示“正在连接”，拿到 IP 后显示日期或校时状态。丢失连接后先显示“正在重连”。从初始化或这次掉线算起，满 15 秒仍无 IP 才显示“网络未连接”。该提示只针对局域网，不反映 DSH、语音或工具认证状态。

配对后打开面板的“连接与音频诊断”，点击刷新或导出 JSON。也可通过上面的命令读取同一个需要管理凭据的 `GET /api/diagnostics`。故障后尽快采集，断网时要等设备重新连上，重启会清空历史。每约两秒和状态变化时采样，PSRAM 仅保留最新 60 条。用 `python tools/speaker.py control IP diagnostics=0` 暂停并清空，`diagnostics=1` 恢复。仅控制这份本次开机的历史，瞬时状态和已配对的远程运维独立运行。

- 按 `columns` 解析每条 `rows`。顶层 `reset` 为 ESP-IDF 复位原因。时间为开机毫秒，`online` 表示已有 IP，`rssi` 为 dBm，0 表示无读数。先看累计 `disconnects`、最近的 Wi-Fi `reason` 和主动 Mesh 切换次数 `moves`。
- `tools` 表示工具连接已发送握手，成功执行以 MCP 的 `target=device` 和回执为准。对话阶段看 `phase`，语音最近一次加入、识别完成与首音时间看 `joined_ms`、`final_ms` 和 `pcm_ms`，0 表示尚无对应事件。单个字段不能证明服务在线。
- 四路峰值取采样间隔内的快照最大值。丢帧、队列峰值、内部堆及 PSRAM 最低可用字节数、主任务最小剩余栈字节数来自本次运行计数。导出不包含录音、正文、IP、Wi-Fi 标识或凭据。

## 无线更新

本节为局域网主动上传。另行配对[远程运维](REMOTE.md)后，设备会在 HTTPS 状态上报时检查待发布应用。按 [分区表](../partitions.csv)，16 MiB Flash 中两个应用槽各占 5 MiB，模型区占 5.9375 MiB，开头 64 KiB 留给引导、分区表、NVS 和 OTA 状态等。备用槽固定占整片的 31.25%。第一次升级前即使空着也不能存普通文件。升级后新旧应用轮流使用两个槽，后续更新覆盖非运行槽，不会逐版累积。应用槽不占 PSRAM 或 SD 卡。关于换电脑和远程发布，见[交接说明](HANDOFF.md)。

只更新相同目标、分区布局、设备管理身份和唤醒模型下的应用程序。变更分区、引导程序或语音模型时先按 USB 路径评估并备份。**不要例行擦除 Flash。**

1. 修改代码及 `version.txt`，重新构建。设备保持稳定供电、联网、待机。关闭正在自动刷新的管理页。
2. 记录旧版本与槽位，上传并等待重启。

```sh
idf.py build
python tools/speaker.py status IP
python tools/speaker.py ota IP
```

3. 新版启动后在 **180 秒内** 查看新 IP、版本、槽位与 pending，确认 AFE 就绪、触摸有效、收音正常、测试音可听。通过后手动确认。

```sh
python tools/speaker.py status IP
python tools/speaker.py control IP tone
python tools/speaker.py control IP confirm
python tools/speaker.py status IP
```

4. 等下一次快照显示 pending 为 false。试运行期间不确认，固件会在超时后申请回滚。若新版卡死，复位后由引导程序尝试回到上个有效版本。回滚依赖可用的旧槽，仅覆盖应用，不恢复 NVS 或 SD 文件。

工具在上传前检查项目名、芯片、大小和运维版本标记。固件检查令牌、长度、摘要、应用格式和项目名。远程升级另验签名清单。局域网通道只校验设备管理凭据及镜像完整性。当前未开启硬件安全启动、Flash 加密或 NVS 加密。此构建用于个人开发，防止凭据外泄依赖保管好设备和本地文件。

### 用已编译的 0.4.25 做局域网升级

> 历史流程，适用于尚未升级的旧版。本台微雪已在 2026-12-24 通过过渡程序安装并确认 0.4.25。无需执行本节。后续发布会替换服务器的 app.bin，请核对版本和摘要。

适用于已经配对的本台微雪 V2。云端有待发布版本时，先等远程操作结束并核对状态，避免同时更新。需要在音箱同一网络的电脑，使用配对时保留的 `.local/device.crt` 和 `.local/token`，以及从当前会话保存的 `Xiaodou-BOX-V2-0.4.25.bin`。若没有固件文件，可用已授权访问原 ECS 的 Workbench CLI 下载，先设置好 `BOX_INSTANCE`。在仓库根目录执行，`.local/lan-ip` 应为当前音箱地址。若地址已变，先从路由器核实。无需重新配对或写模型区。

```sh
(
  set -eu
  ip="$(cat .local/lan-ip)"
  python3 tools/speaker.py status "$ip"
  image="$HOME/Downloads/Xiaodou-BOX-V2-0.4.25.bin"
  if [ ! -f "$image" ]; then
    dir="$(mktemp -d .local/box425.XXXXXX)"
    workbench download /opt/box-visit/release/app.bin "$dir/" -i "$BOX_INSTANCE" -r cn-shanghai
    image="$dir/app.bin"
  fi
  python3 tools/speaker.py ota "$ip" --image "$image" \
    --sha256 f2475921e0b66718515d4a05720b4d9dad4bd1092b11adaf724877af034e9a39
)
```

这个摘要仅对应 2026-12-24 构建的 0.4.25 镜像（应用源文件见 f0fbcce），长度 4000432 字节。远端文件可能已被后续发布替换。工具会校验指定的摘要、板型、版本递增和空闲状态。如果镜像不同，按上面的本地构建流程重新编译，切勿改用未知摘要。重启后需在 180 秒内按[无线更新](OPERATIONS.md#无线更新)检查新版本、音频与触摸，验证通过再确认，核对 pending=false。云端小豆模式可能需要重新选择。

## 恢复

- 证书不匹配时检查 IP 和原始 `.local/`，不要关闭证书校验。遗失凭据时使用新身份重新运行 USB setup 并填写原网络与语音配置。
- 启动异常时先保存串口日志，核对型号、镜像、供电和报错。BOOT + RESET 可用于重新进入下载模式。
- 如需还原，在同一台未启用加密或安全启动的设备上核对本机备份大小和摘要，确认会覆盖全部现有数据后执行 `python -m esptool --chip esp32s3 -p PORT write_flash 0 .local/factory-v2.bin`。
- 没有可用备份时参考 [微雪对应版本固件与恢复说明](https://docs.waveshare.net/ESP32-S3-Touch-LCD-1.85C/Firmware-Flashing/)。区分 V1 和 V2。

## 本地小豆和云端小豆

本地小豆在 BOX 上运行 ESP-Claw 的精简 C 版本。设备负责本次会话最近六轮的上下文、工具校验与结果回填。唤醒后音频直达豆包流式识别，问题和工具结果发到方舟，回复交给豆包团子合成。只使用 Agent Plan 地址。云端小豆仍使用原有 DSH 工作区和会话。两个模式不共享对话记录。切换、断网或结束会话时丢弃本地上下文。没有 SD 卡也能使用。

1. IDF 5.5.2 的旧构建目录需要在 menuconfig 确认 `CONFIG_COMPILER_OPTIMIZATION_PERF=y`、`CONFIG_WS_BUFFER_SIZE=4096`、`CONFIG_SR_MN_CN_MULTINET5_RECOGNITION_QUANT8=y`、`CONFIG_SR_WN_WN9_HILEXIN=y`。WebSocket 升级响应头可能超过默认的 1024 字节。应用 OTA 不会更新模型区。旧模型区只有 WakeNet 时只能触摸开始。已按本工程 V2 分区表部署的机器，先核对并备份 model 分区，再通过 USB 写入并校验同一构建的 `build/srmodels/srmodels.bin`，起点 `0xa10000`。不要擦全片或覆盖 NVS。
2. 在本机终端运行 `python tools/speaker.py setup-local PORT --volatile`，输入支持工具调用的 Agent Plan 模型名和专属密钥。首次试用仅在本次启动有效，必须待机，已有配置时不可临时覆盖。先验证再决定是否持久保存。普通方舟 Key、Seeduplex Key 和 DSH 配对码不能替代套餐密钥。USB 配置不会修改 Wi-Fi、局域网证书或运维身份。
3. 持久保存需在已确认固件上执行 `python tools/speaker.py setup-local PORT`。注意本板 NVS 未加密，可物理读取。用 `--clear` 删除本地配置，若设备遗失请在服务端轮换密钥。保存和清除都会重启。
4. 待机时点底部齿轮或上下滑动打开设置，点服务名循环切换已配置的服务，点底部箭头返回，或用本机面板和 `python tools/speaker.py control IP local`、`python tools/speaker.py control IP agent`。会话中可说“切换到本地小豆”或“切换到云端小豆”。“切换到小豆”仍选择云端。切换时终止旧播报和旧工具请求。云端不可用时请点击切换，不自动向其他服务转发音频。
5. 本地模式固定团子。在时钟页说“小豆”，识别连接就绪后约 1.2 秒内没有收到问题就交给模型问候。轻点中央静默开始，再点中央停止。单独的“再见”在播报结束后退出，插话取消退出，“结束对话”不会触发退出。播完后 45 秒无交互退出。
6. 本机 HTTPS 状态中 `local_configured` 表示本地模式可选，`xiaodou_wake` 表示小豆唤醒模型已加载。`local_counts` 依次为本次启动以来的识别连接就绪、模型 HTTP 成功、工具回执、完整语音入队次数。入队不代表实际听到声音。`wake_counts` 依次为待机人声段、关键词候选、成功投递的语音唤醒事件。`echo_skipped` 是判作回采而过滤的识别定稿数，包含与外放重叠的短片段，不能当成已证实的回声次数。`flush_ms` 是最近一次整屏传输耗时，单位为毫秒，不含绘制。`tts` 依次为双向合成会话数、已排入的时间戳字幕数和播放队列空等超过 80 毫秒后仍收到同轮音频的次数。`audio_timing` 依次是最近一次起播缓冲的音频时长、最近一轮写入音频间隔的最大值（前两项为毫秒）、累计仅等待结束标志的次数和音频写入失败次数。这些数据不能替代听音。远程日志与设备工具服务需支持 provider 值 `local` 后再部署，语音不依赖它们。
