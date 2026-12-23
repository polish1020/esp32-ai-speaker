# 首次烧录、管理与恢复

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
python tools/speaker.py panel IP
python tools/speaker.py control IP tone
python tools/speaker.py control IP volume=35
python tools/speaker.py control IP brightness=60
python tools/speaker.py control IP stop
python tools/speaker.py control IP doubao
```

- `GET /api/status` 返回版本、应用槽、试运行状态、IP、设备设置、会话状态、音频峰值、AFE 就绪标记、SD 挂载状态、堆内存和运行时间。设备每半秒更新快照。
  `heap` 包含 PSRAM。`largest_internal` 是片内可按字节分配的最大连续空闲块（字节）。唤醒后若串口提示 `Error create websocket task`，检查是否能容纳 10240 字节的任务栈。升级旧构建目录时，确认本机 `sdkconfig` 中 `CONFIG_SPIRAM_MALLOC_ALWAYSINTERNAL=1024`，再运行 `idf.py reconfigure build`。仅修改默认配置不会覆盖已有值。
- `POST /api/control` 接收一条文本指令。除上述命令外还有 `agent`、`voice=0..8`（小豆下次会话生效）和 `confirm`。收到 queued 表示进入队列，随后检查实际状态。
- `POST /api/ota` 接收应用镜像，附带 X-SHA256。使用配套工具上传。不要把管理接口开放到公网。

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

## 恢复

- 证书不匹配时检查 IP 和原始 `.local/`，不要关闭证书校验。遗失凭据时使用新身份重新运行 USB setup 并填写原网络与语音配置。
- 启动异常时先保存串口日志，核对型号、镜像、供电和报错。BOOT + RESET 可用于重新进入下载模式。
- 如需还原，在同一台未启用加密或安全启动的设备上核对本机备份大小和摘要，确认会覆盖全部现有数据后执行 `python -m esptool --chip esp32s3 -p PORT write_flash 0 .local/factory-v2.bin`。
- 没有可用备份时参考 [微雪对应版本固件与恢复说明](https://docs.waveshare.net/ESP32-S3-Touch-LCD-1.85C/Firmware-Flashing/)。区分 V1 和 V2。
