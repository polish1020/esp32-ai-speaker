# BOX V2 远程 OTA 与云端日志

## 已配对音箱的长期入口

这台微雪从 0.4.67 起使用 `--link`。操作员仍通过 Workbench OAuth 登录，操作员登录过期不影响音箱运行。使用已有的私有实例标识，勿在聊天和仓库内粘贴凭据或原始日志。

```sh
export BOX_INSTANCE="$(cat .local/box-instance)"
python3 -m tools.cloud_ops --link status
python3 -m tools.cloud_ops --link logs -n 12 | python3 -m tools.box_metrics
```

先核对 UTC 时间、版本和开机标识。待机约 30 秒一次，对话约 8 秒，试运行约 5 秒，另加网络时间。音箱主动连 ECS，无需家庭端口映射或固定公网 IP。家庭出口、DHCP 地址或 Mesh 节点变化不需要修改云端。换 Wi-Fi 名称或密码后需重新配网。网络应支持校时和出站 IPv4 TCP 38445、38446。

- `box-link.service` 在 38445 验证设备对随机挑战的 HMAC 响应。管理员通过 Workbench 操作。数据在 `/var/lib/box-link`，发布目录在 `/opt/box-link/release`。管理通道不能开麦。
- `box-link-voice.service` 在 38446 只转发两个 WSS 路径，语音与工具各自鉴权。检查 `speaker-voice` 的待机握手和设备的 `tool_online`。两个 TLS 端口接受任意来源 IPv4 的连接，保留证书、配对和签名校验。不要开放中继后端、终端或 DSH 管理接口。
- `--private-ip` 只用于旧临时通道，38443 和 38444 按原计划关停。不带参数操作域名服务。三个入口的记录与清单独立。

### 日常升级和重启

普通升级使用干净的 ESP-IDF 5.5.2 构建目录和原分区，不设置 `BOX_LINK_FILE`。配对及签名路由从 NVS 读取。仅在设备空闲、上报新鲜、无在途发布时操作。先构建和回归测试更高版本，再执行下列命令。

```sh
python3 -m tools.cloud_ops --link publish "$(cat version.txt)"
python3 -m tools.cloud_ops --link status
python3 -m tools.cloud_ops --link logs -n 10 | python3 -m tools.box_metrics
```

核对新槽位、版本、`attempt` 与发布摘要相同、同一新 boot、`pending=true` 和 AFE 健康。观察至少 20 秒，云端模式检查工具和语音探测成功、无新增错误。在启动后 180 秒内只确认一次，否则让设备回滚。若 Workbench 超时先读状态，不盲目重发。

```sh
python3 -m tools.cloud_ops --link confirm BOOT_ID
python3 -m tools.cloud_ops --link status
# 同一 boot、目标版本、pending=false 且清单仍属本次发布后执行
python3 -m tools.cloud_ops --link withdraw
```

待机时可用 `--link reboot` 和 `--link reboot-status` 复核。迁移已完成，不再双写清单。

### 迁移和轮换

`server/ops/install-link.sh` 仅供首次安装，依赖原临时配置和已配对 ECS，不负责安全组。不要在现有实例重装或自动换证。独立安全备份证书、私钥和配对资料。一次性构建用 `-D BOX_LINK_FILE=绝对路径` 嵌入两份公开证书、地址及角色签名，仅私下分发。启动时检查原配对 IP、角色和签名，原子写入一个 NVS blob。保留旧配对键，旧固件失去临时通道后需局域网或 USB 恢复。

当前配置至 **2036-12-01 08:00（北京时间）**。在此之前安排证书和签名配置轮换。ECS 目标地址与证书受校验，若云服务器要换公网 IP，先趁旧服务可达时迁移固件和工具配对地址，实测新连接再关闭旧入口。家庭宽带换 IP 无需此操作。

## 直连更新和重启验收

适用于已配对的微雪 1.85C-BOX V2。电脑和音箱在同一局域网。保留仓库原有的 `.local/device.crt` 和 `.local/token`。使用 Python 3.10 或以上。把下方 IP 改成当前设备地址。预编译文件只包含应用，不能作为整片 Flash 镜像使用。

```sh
IP=192.0.2.1
python3 tools/speaker.py status "$IP"
python3 tools/speaker.py ota "$IP" --image "$HOME/Downloads/Xiaodou-BOX-V2-0.4.34.bin" --sha256 02897042f2f151d57867b494137563d9e60bdfd02d31a271a61789407e09112b
```

安装前确认板型、旧版本、Idle 和 pending=false。也可按[局域网更新](OPERATIONS.md#无线更新)在本机重新构建并使用自己的构建产物，以上摘要只对应本次预编译文件。新版本启动后 180 秒内查看新槽、版本、触摸、麦克风和声音，必要时更新 IP。健康后才确认，否则让设备回滚。

```sh
python3 tools/speaker.py status "$IP"
python3 tools/speaker.py control "$IP" tone
# 确认 0.4.34、AFE 就绪、屏幕和声学功能正常后执行
python3 tools/speaker.py control "$IP" confirm
python3 tools/speaker.py status "$IP"
```

确认 pending=false。如启动回到本地模式且已配置云端小豆，可在屏幕切换或使用 `python3 tools/speaker.py control "$IP" agent` 保存选择。临时云端选择只在当次开机有效。原升级监测仅针对 0.4.31，收到其他槽位或版本可能退出并撤销旧清单，不会替本次安装确认。以本地 status 和新上报为准。

### 云端重启（旧通道示例）

当前音箱用上文的 `--link`，下方命令仅供迁移前的设备使用。

使用已有 Workbench 登录和 BOX_INSTANCE。仅当正在使用临时 IP 管理时才带 `--private-ip`。正式域名恢复后去掉此选项，使用同一条正在上报的通道查询。新设备首次升级前需同步更新正式入口 ops.py 和独立入口的 ops.py、private_ops.py。旧版没有此能力。

```sh
python3 -m tools.cloud_ops --private-ip status
python3 -m tools.cloud_ops --private-ip reboot
python3 -m tools.cloud_ops --private-ip reboot-status
python3 -m tools.cloud_ops --private-ip status
```

- 必须有最近 45 秒内的已确认 0.4.34 或更高版本待机上报。管理端签名绑定开机标识、会话序号和 60 秒有效期。仅经设备下一次主动上报取回。无需新增公网端口，不向模型或语音工具开放。
- 对话中、设置页、升级写入、网络切换、未确认试运行时不会执行。SD 预取只在两轮之间处理。新会话或重启使原命令失效。网络断开时无法执行，命令过期后不会在恢复联网时补执行。
- Queued 仅表示排队。reboot-status 对比请求和最新上报的开机标识。核对时间、uptime、reset、pending、provider、afe 和版本。boot 变化本身不能排除人为断电。该命令不清除配对或 SD 卡，重启后自动读回持久化偏好。
- 主机回归测试可使用 ESP-IDF 5.5.2 源码中的 cJSON 和 Mbed TLS。先加载 IDF 环境，再用系统主机编译器运行下列命令。

```sh
cmake -S "$IDF_PATH/components/mbedtls/mbedtls" -B .local/mbed-host -DENABLE_TESTING=OFF -DENABLE_PROGRAMS=OFF
cmake --build .local/mbed-host --target mbedcrypto
PYTHONPATH=. python3 tests/reboot_host.py .local/mbed-host/library/libmbedcrypto.a
```

## 微雪独立 IP 运维窗口

北京时间 2026-12-25 21:00 前，本台 BOX V2 已启用。音箱只需独立 USB 供电和原家庭 Wi-Fi，Mac 可以离家，旧 Mac 诊断中继已停止。家庭宽带公网出口变化会导致安全组的单一来源规则失效。先看设备最新上报时间，不能只看数据库中最后一条状态。

设备主动连接上海 ECS 的专用 TLS 端口。由配对签名公钥验证 USB 下发的短期配置，校验目标证书和 IP，设备以运维凭据响应随机挑战。沿用原固件签名、摘要、版本和回滚策略。有效期最长 48 小时，到期使用原运维地址。只上报状态、事件与计数，不发送录音、字幕或密钥。该通道不能唤醒、录音或转发 DSH 对话。

管理员在外网使用已登录的 Workbench CLI 和现有 BOX_INSTANCE，以下命令从仓库根目录执行。省略 `--private-ip` 会操作原服务，两个发布目录相互独立。

```sh
python3 -m tools.cloud_ops --private-ip status
python3 -m tools.cloud_ops --private-ip logs -n 8
```

- `tools.box_metrics` 的 `wake_to_joined_ms` 把云端小豆的 wake 事件与本次 session.created 配对。含触摸或关键词触发之后到识别准备好的等待，无需手动计时。不含唤醒词发音、推理或扬声器起声时间。没有足够事件时省略，跨重启和跨服务时重置。
- 正常待机约 30 秒上报一次，对话约 8 秒，试运行约 5 秒。事件时间为开机后毫秒，行首时间为 UTC。diag 中 wake、echo_skipped、gaps、dac_errors 和 touch_errors 用于检查唤醒、疑似回采、播放断流、音频写入和触摸错误。计数不能证明听感。
- 仅在确需中止当前对话时使用 `python3 -m tools.cloud_ops --private-ip stop`。0.4.17 起同时限定开机标识与会话，20 秒失效，试运行时禁用。
- 0.4.20 起，用 `python3 -m tools.cloud_ops --private-ip select agent` 切到 DSH，用 `python3 -m tools.cloud_ops --private-ip select local` 切回本地。仅支持已有配置。需独立运维服务同步更新 private_ops.py，并保留原始配对。仅在最近 45 秒有健康待机上报且试运行已确认时下发。指令使用配对签名，绑定开机标识、会话序号和目标，60 秒过期。打开设置或有对话时不会执行，切换及新对话会使旧指令失效。
- 命令返回排队后检查新的 `logs -n 3`，确认 provider、diag.epoch 和状态。切到 DSH 前设备用已签名的临时语音入口做一次带配对认证的 WSS 握手。只验证连接，不创建对话、不上传音频，失败时保留原模式。若 60 秒后未切换，先核对当前状态、配对与临时入口，再决定是否重新下发。远程选择仅在内存中生效，重启恢复原设置，临时配置过期后在待机时恢复。现场主动切换仍按原规则保存。
- 完成同板型构建和检查后，用 `python3 -m tools.cloud_ops --private-ip publish X.Y.Z` 发布更高版本。核对本地和服务器摘要。只在待机且音频健康时安装。0.4.18 起，设置页打开时推迟安装，0.4.28 对同一镜像首次和第二次计入失败后分别等至少 1 分钟和 5 分钟，本次开机累计三次计入失败后停止重试。SD 分段预取写入了新数据就不计为零进度失败，但也不清空过去的失败次数。
- 核对新版本、槽位、attempt、pending、afe 和实际功能，试运行健康满 20 秒后在 180 秒内执行 `python3 -m tools.cloud_ops --private-ip confirm BOOT_ID`。只在私人终端使用当次标识。再次读取状态确认 pending=false。超时会回滚，已尝试摘要不重复安装。用 `python3 -m tools.cloud_ops --private-ip withdraw` 撤销发布，无法取消已开始写入的升级。
- 服务端仅检查独立的 `box-visit-ip.service` 和 `box-visit-deadline.timer`，管理程序为 `/opt/box-visit/private_ops.py`。截止时由 ECS 独立停服。安全组精确撤销任务在 Mac 上执行，需要登录会话、网络和有效 OAuth。到期后另行核实规则已删除。不要开放全网来源或改动现有站点。

### 云端模式切换没有生效时

先检查授权窗口、心跳和对话状态。命令排队后，至少等到下一次待机心跳取走指令，再看后续心跳的 provider 和 epoch。若停留在 local，检查 WSS 握手和设备资源。0.4.25 的云端探测、实时语音和本地 ASR 都申请 10240 字节的 WebSocket 任务栈。即使 heap 还有数 MB，internal 也可能只有 8192 字节。该值是心跳采样时内部 RAM 可分配的最大连续块，不能替代出错瞬间的串口日志。

0.4.26 使用锁定的 esp_websocket_client 1.9.0，把 WebSocket 栈和收发缓冲区分配到 PSRAM。检查生成配置中 ESP_WS_CLIENT_TASK_STACK_IN_EXT_RAM 和 ESP_WS_CLIENT_BUFFERS_IN_EXT_RAM 均为 y。TCB 仍在内部 RAM。客户端事件回调不得执行会关闭缓存的操作，如写 Flash、操作 NVS 或进入睡眠，需转发给内部栈任务执行。若上报已变为 agent，说明设备的 WSS 认证探测通过，语音收发仍需另行验证。

### 0.4.31 及之后的 Mesh 选点

- 首次 USB 配网写入成功后会重启，和普通开机、断线重连使用相同策略。先扫描可用的 2.4 GHz 信道，在同名且符合认证要求的接入点中按信号强度优先连接，不锁定信道或节点。此时无需等待弱信号采样。候选节点拒绝接入或扫描时未被发现，仍可能连到较弱的节点。
- 已连接后才启用以下检测。配对过运维服务的设备由运维任务在待机时采样，间隔至少 5 秒。五次均不高于 −75 dBm 才扫描同名网络。有效采样间隔超过 50 秒、离开待机或信号恢复时重置。上报阻塞会延长采样间隔。
- 当前节点仍弱，另一个同名且认证方式相同的节点至少达到 −67 dBm、并强出 12 dB 时才触发重连。重连由驱动按信号重新选择，不锁死节点。两分钟内不重复扫描，触发重连后至少冷却五分钟。没有更好的候选时保留原连接。语音、设置、试运行及传输和刷写时不主动切换。重连有短时离线，不能保证无缝漫游。
- 先升级独立运维服务的 `ops.py` 以兼容新旧诊断字段，校验后再发布固件。运行 `python3 tests/mesh_host.py` 可复现挑选候选、扫描失败与对话抢占。临时 IP 上报增加 `channel`、`scans`、`moves` 和 `node`。计数 scans、moves 分别是本次启动后发起扫描与触发重连的次数。node 是使用当前配对密钥生成的短标记，不上传 SSID 或原始 BSSID。工具仅显示同次启动中两次有效标记不同的 `node_changed`。重连次数本身不能证明切换成功，需结合新信号和时间间隔。
- 若旧设备在弱链路上没法下载，先在 Mesh 管理端检查它实际连接的节点。若提供首选节点功能，可选附近的 2.4 GHz 接入点。无需关掉全屋其他节点，也不要在刷写期间断电。

### 单个发布的试运行监测

`server/ops/watch_trial.py` 是可选的单次运维脚本，和 `private_ops.py` 放在同一目录。输入当前应用和目标应用的完整 SHA-256、目标槽位及版本，可选 `--restore-agent`。只在已授权、已发布和无人并行写入该发布时运行。脚本不开放端口，不修改签名、设备身份或有效期。2026-12-24 的实例使用隔离网络的临时 systemd 单元 `box-trial-431-resume`，文件系统仅开放发布目录写入。可在服务器运行以下命令。

```sh
systemctl is-active box-trial-431-resume
journalctl -u box-trial-431-resume -n 12 -o cat
python3 -I /opt/box-visit/private_ops.py status
```

- 监测单元启动后用已保留的运维记录恢复本次发布、同一开机周期内的下载失败统计。按设备事件毫秒数去重，用服务器接收时间、设备运行时长和事件时间近似排除上次发布的延迟事件。日志中 `cached` 为缓存字节数，`percent` 为占当前发布大小的百分比，`delta` 为相邻报告的缓存差值。断线时这些值不更新。设备未上报的事件不会被统计，`failures` 不等于可直接读取的固件内部计数。恢复旧记录只更新统计，确认和撤回判断仍只用最新合格报告。
- 下载失败仅记录计数，监测程序不会按网速延迟清单或因下载失败次数而撤销。收到回滚、校验或写入错误、拒绝事件或目标不符时撤销本轮发布。若管理员替换发布，监测停止。试运行确认尚未排队时，提前四分钟停止发布以留出试运行余量。
- 只有最近 15 秒内的上报、目标摘要和版本及槽位匹配、试运行 20–154 秒、AFE 就绪、待机、SD 可用、无丢帧及触摸和播放错误，才通过原管理命令确认当前启动。必须再收到同一启动的 pending=false 才算安装完成。可选的恢复只对尚无操作的本地默认模式下发，依旧要用设备实际回报核实。
- 命令输出可能含启动标识，请勿公开。维护时先检查当前是否在试运行。停止监测不会自动撤销已有发布，若需取消请用原管理命令撤回。

### 临时 IP 链路的升级与重试

- 0.4.28 没有通过运维服务单独重启或断开 Wi-Fi 的命令。远程切换服务商不重启 Wi-Fi。升级未完成时保持供电。若上报长时间中断，优先检查 Mesh 控制器的节点关联以及附近节点是否提供 2.4 GHz。
- 诊断顺序为服务器放行清单（`OTA report_ms=… offer cached=…`）、音箱请求固件（`OTA requested start`）、设备回报 SD 写入量（`diag.cached`）、启动新版本并完成确认。第一步不能证明设备已收到清单。不要为重试更换镜像摘要，否则缓存会被替换。

- 下载能力由**当前运行的固件**决定。0.4.22 和 0.4.23 的设备下载失败后从头开始，单次读写超时 7 秒。不要把待安装版本的新能力用于判断本次传输。
- 服务端 `private_ops.py` 兼容原来的 64 字节镜像摘要请求。升级只影响独立的 IP 运维服务，设置 TCP_NODELAY，首段后按 1376 字节分块。服务器日志的 queued 仅表示已交给本机网络栈的字节量，不能替代真机安装确认。
- 弱网诊断仅针对 Linux 的独立运维端口。默认不改 TCP 分段。如果上报持续卡在 TLS 之后，且新建连接前已确认无下载和试运行，可在服务目录放置 `visit-mss`（单行 536、720、1024 或 1200），重启独立运维服务。用 `ss -tin` 核对协商值和重传，观察应用层完整上报和 SD 缓存进展。移除文件再重启恢复默认。它只影响监听套接字的新连接，不改系统 MTU、语音服务、证书或授权截止时间。分段更小有额外开销，不能保证改善。日志的 tls 表示握手阶段，transfer 表示握手后，不能单凭超时判断原因。
- 独立运维端口每次收到已认证、版本可升、非试运行、音频健康且空闲的合格上报就返回当前有效清单。连接建立耗时、相同或倒退的断点均不影响下发。旧 `prefer_fast.json` 已废弃。只有设备成功收到清单，才会进一步请求镜像。单次连接仍会超时，以便重新建立连接。
- 从**已运行 0.4.32** 开始，SD 预取的网络停顿不会占用安装失败次数。收到下一次合法清单后继续从实际缓存长度读取，无需更换摘要或重启。直接写 Flash 的安装路径仍限制重复擦写。用 `python3 tests/ota_stage_host.py` 测试连续 50 次无进度后续传。0.4.28 至 0.4.31 本机仍有累计三次停止的限制。即使服务器不停提供清单，也无法远程修改已运行的代码。
- 0.4.24 开始，已打开的 IP 下载流中断时，设备在本次安装内最多重连两次，镜像连接超时 12 秒，保留 180 秒下载时间检查。断点由已写入的字节数决定，重连后重新验证服务器证书并进行配对认证。请求为原摘要加 4 字节网络字节序偏移，响应长度须等于剩余长度。服务端核对发布状态、有效期和完整镜像摘要。设备继续累计整包 SHA-256，写完核验完整性、项目和版本，再设置下次启动槽。重启或外层重试不保存进度。局域网和原域名流程未改。
- 从**已运行 0.4.25** 的设备开始，临时 IP 升级优先使用开机挂载的 SD 卡。支持 FAT32 和 exFAT。不会格式化卡。只使用卡根目录的 `XDOTA.PRT`（最多 5 MiB 加文件头），不存音频。已有同名非缓存文件时保留，回退到直接下载。卡不可用时也可直接安装。
- 在空闲期分段预取。0.4.28 到 0.4.32 的每轮 45 秒包含固件连接建立时间，通常再等 30 秒才上报。0.4.33 起完成固件连接之后开始计算 90 秒读取窗口。这些时限都可能被最后一次阻塞读取延长。此阶段不锁语音，进入对话后会在读块间停止。心跳重新验证签名，按同一摘要继续，重启后也可续传。撤销发布不主动清卡。新摘要替换旧缓存。下载完成后的下次有效指令才锁定更新，边从卡读取边写入备用 Flash 槽，核对整包 SHA、应用和版本后切换。成功后尝试删除临时文件。确认流程与分区表不变。原域名和局域网更新不使用缓存。
- 0.4.33 在 SD 缓存关闭成功、写入量增加且仍处于空闲时约 1 秒就重新上报，重验清单后再下载或安装。语音抢占、没有进度及上报失败仍走原调度。构建需核对 `CONFIG_LWIP_TCP_SACK_OUT=y`，旧构建目录不会因 defaults 更新而自动改值。
- 给设备返回含镜像摘要的升级清单后，Linux 运维服务在仍有未确认或待发数据时暂时保持连接，让小流量重传机制有机会在 ESTABLISHED 状态生效。最长 5 秒，收到 TCP 确认、对端关闭或有新连接到达时提前结束。无需设备另发确认消息。仅凭服务端 `offer` 无法确认设备已收到清单，需查后续 `requested`。
- 镜像请求日志中的 `first=384` 表示 4 字节长度和最初 384 字节镜像（若不足则取剩余部分）合为一次 TLS 写入。旧版接收端仍按原协议读取长度与数据。即使下一段断开，也有机会保住这部分进度。用下一条设备上报的 `cached` 与本次 `start` 相减确认。
- 只有 Linux 运维连接已建立、未协商 SACK、平滑 RTT ≥ 300 毫秒，且至少 3 个报文未确认或存在待发数据时才暂缓入队。每 20 毫秒检查一次，每块最多检查等待 50 次。中断日志的 `polls` 是全连接累计等待次数，和网络传输时间重叠。正常链路或缺少计数器时不等待。不以速度决定是否提供镜像。
- 读取 `box-visit-ip` 日志时，`OTA tcp` 是管理连接关闭前的 Linux TCP_INFO 快照，计数含 TLS。retrans_bytes / sent 代表累计发送字节中重传的比例，不能等同于无线丢包率。rwnd_ms 与 busy_ms 可辅助判断接收窗口是否长时间阻塞发送。acked 是 TCP 确认量，queued 是排入本地缓冲的上限，只有下一次设备的 cached 能证实缓存进度。TCP_THIN_LINEAR_TIMEOUTS 仅用于此服务的新连接，Linux 在少量报文未确认时可缩短早期超时退避，不影响三次握手或其他服务。
- 新固件需要服务端先接受 `ota_bytes`、`ota_connect_ms`、`ota_read_ms`、`ota_write_ms` 四个整型字段。它们对应上轮 SD 新缓存量、连接和获取长度的时间、等待 TLS 数据的累计时间、写入及关闭文件的累计时间。以毫秒计时，短操作有取整误差。不要把 0.4.28 的服务端起止时间当成射频速率。真实有效速度应按两次确认的缓存差值除以包含等待的时间差计算。
- 桌面版固定关闭 Wi-Fi 调制解调器休眠，连续供电时优先降低响应延迟。离电运行的耗电可能增加。使用旧构建目录时，核对 `CONFIG_LWIP_TCP_WND_DEFAULT=14400` 与 `CONFIG_LWIP_TCP_RECVMBOX_SIZE=12`。旧值分别为 5760 和 6。同时确认启用下文的 CPU 统计。保留板型和原分区。
- 判断更新结果时先核对原始事件、设备版本和开机标识。设备安装期间不传运维心跳，下载结束后才会补发记录。用设备事件中同一次启动的毫秒时间差估算下载耗时，不用两条服务器日志的间距。多次失败时查同一时段 TCP 重传和上报间隔，保留可启动版本，按[局域网应用更新](OPERATIONS.md#无线更新)排除公网因素。

### 真机性能与收音诊断

从仓库根目录打印最近的性能样本。先看上报时间和 `age_s`，旧样本不能用于判断当前状态。工具不输出开机标识、固件摘要、字幕或录音。`new_` 为同一次开机相邻上报的计数增量，仅显示非零变化。`poll_hz` 根据整数秒估算。最近一轮首段耗时只显示一次，轮间丢失的上报无法还原。

```sh
python3 -m tools.cloud_ops --private-ip logs -n 12 | python3 -m tools.box_metrics
python3 -m tools.cloud_ops --private-ip logs -n 20 | python3 -m tools.box_metrics --idle
python3 -m tools.cloud_ops --private-ip logs -n 20 | python3 -m tools.box_metrics --idle-vad
```

加 `--idle` 后只比较同次开机、同一模式、相邻 28–35 秒的已确认健康待机样本。跳过有新事件、触摸、VAD、语音或 SD 升级缓存的区间，按版本、模式汇总，没有合格区间时无输出。若要比较不同版本，可在升级前后分别运行并保留汇总。intervals 是参与统计的区间数。ui_peak_median_ms 表示每段内最长主循环间隔的中位数。poll_hz 是按总时长加权的触摸轮询频率，不能代替真实触摸响应测试。

`--idle-vad` 单独统计 VAD 计数增长的待机区间，除 VAD 外与 `--idle` 使用相同筛选条件。`ui_above_100ms` 统计主循环最长间隔超过 100 ms 的区间数。VAD 只是判断声音中是否有类似人声的片段，不能当成有人喊过“小豆”。同一区间内的峰值和 VAD 没有精确到同一时刻，不能据此推断点按延迟或唤醒耗时。两个检查均不传输音频。

0.4.28 把待机 MultiNet 识别期间的任务优先级从 5 暂调到与 UI 相同的 4。CPU1 在 1 kHz FreeRTOS 时钟下按时间片执行两个就绪任务。处理完唤醒前缓存与当前帧后，先恢复到 5 再上报唤醒。检查 `configUSE_TIME_SLICING` 和 `configUSE_PREEMPTION` 均为 1。使用 `python3 tests/wake_host.py` 验证缓存命中、普通命中、触摸并发启动和无识别器的分支。主机桩只测逻辑，实际调度效果用真机 `--idle-vad` 比较。

从 0.4.27 开始，主任务在 CPU1，触摸采样间隔 10 ms，LVGL 读触摸周期 8 ms、刷新周期 16 ms。使用独立的新构建目录并指定新的 SDKCONFIG，检查生成的配置中 ESP_MAIN_TASK_AFFINITY_CPU1=y、LV_DISP_DEF_REFR_PERIOD=16。旧构建目录的配置可能覆盖默认值。

云端小豆用信号量启动连接任务。单帧 PCM 为 20 ms，积压时先按 12 ms 发送，接近预留限额后按 18 ms 发送，追上后回到 20 ms。直连豆包与板上 ASR 的发送节奏保持原值。限额对应 bridge/voice.mjs 的 100 帧、每 18 ms 恢复一帧，变更网关时同步检查 main/uplink.h。可在仓库根目录执行以下主机回归。

```sh
bash tests/run_dial_host.sh
cc -std=c11 -Wall -Wextra -Werror -Imain tests/uplink_test.c -o build-dial-host/uplink_test
build-dial-host/uplink_test
```

上行测试输出为连接就绪后追到最多积压三帧的模拟耗时，旧版的 -1 表示已超出模拟网关限额。仿真未包含实际网络延迟、识别、模型和合成耗时。

`0.4.22` 起在配对 IP 上报中增加语音统计，`0.4.23` 增加性能统计。部署顺序为先更新临时运维目录中的 `ops.py` 并确认旧版继续上报，再发应用镜像。原域名服务使用既有精简字段。每次重启从头计数，只在同一启动标识内比较。以下字段均为计数或时间，不含录音和转写。

| 字段 | 解读 |
| --- | --- |
| `vad / candidates / wake` | 待机语音活动段、MultiNet 候选、唤醒事件入队次数。环境声音也可能触发 VAD，不能拿 wake 除以 vad 计算唤醒率。 |
| `speech / start_ms / final_ms` | 对话内的语音活动段与最近识别开始、识别定稿的开机毫秒数。后两项来自网关事件，不能还原实际开口时刻。 |
| `joined_ms / text_ms / pcm_ms` | 最近连接就绪、本轮首段文字和首包交给播放任务的时刻。只比较同轮递增的非零时间戳，进度播报也可能占用首包。`pcm_ms` 不等同于喇叭出声时间。 |
| `farewell_ms / exits` | 最近一条退出标记及实际告别退出次数。结合 `timeout`、`error`、`stop` 和 `idle` 事件区分退出原因。插话取消会留下标记而不增加退出次数。 |
| `cpu0 / cpu1` | 通过两个核心的 FreeRTOS 空闲任务累计时间估算区间忙碌百分比。101 表示首样、间隔异常或未启用统计。使用已有 sdkconfig 的工程需核对 `CONFIG_FREERTOS_GENERATE_RUN_TIME_STATS=y` 及 ESP Timer 时钟。|
| `ui_ms / flush_ms` | 上次采样以来最长 UI 循环间隔、最近整屏 DMA 传输耗时。整屏值可跨多轮保持不变。两者都不代表点按到显示的端到端延迟。 |
| `polls / press / touch_errors` | 触摸轮询次数、按住采样次数及读取失败次数。press 含长按的多个采样。用 polls 差值除以 uptime 差值估算每秒轮询数。 |
| `gaps / dac_ms / dac_errors` | 播放中队列空等至少约 80 ms 后又收到音频的次数、最近一轮最长写入间隔和累计写入失败。单纯迟到的结束事件不算断流。0.4.20 的云端模式没有完整统计前两项。 |
| `sd / cached` | 0.4.25 起，启动时 SD 是否挂载成功（1 或 0）、最近处理的升级缓存字节数。重启后首次打开缓存前计数为 0。旧版缺少字段不能判断卡状态。 |
| `backlog / dropped / rssi_loss / internal` | 上行队列历史峰值（每帧 20 ms，含建连）、丢帧数、Wi-Fi RSSI 绝对值（0 未知）和内部内存最大连续可分配字节数。 |

现场建议记录同一距离、音量与时间，静置一分钟后触摸调节三次音量并恢复，间隔唤醒十次，再测连续五轮、单独“再见”和“小豆，再见”。对照安静与播放中两组。待机 CPU 低不能排除双工播放时的抢占。对话中才出现 gaps 且两核有余量时，检查语音包间隔、上行积压和网络重传。开口有 VAD 却没唤醒时先查本地识别，识别已定稿但无退出标记时再查网关。

触摸回归使用 `tests/run_dial_host.sh --compare-422`。需要主机 C 编译器和 IDF 获取的 LVGL 8。测试在同一屏幕状态下连续提交三个完整点击，使用替代字体，在桌面统计 LVGL 提交的像素量，无法代表真机触摸识别率或实际帧率。

### 临时入口到期复核

北京时间 2026-12-25 21:00 截止。到期后不再通过临时端口查设备。通过原有 Workbench OAuth 只读检查上海 ECS，记录 UTC 时间。不得为了验证再次开启服务。

```sh
date -u
systemctl show box-visit-ip.service box-voice-visit.service -p Id,LoadState,ActiveState
systemctl show box-visit-deadline.timer box-voice-cutoff.timer -p Id,LastTriggerUSec,ActiveState
ss -ltn '( sport = :38443 or sport = :38444 )'
```

临时单元可能在结束后被回收。此时结合 systemd 日志和无监听证据，不能仅凭找不到单元判定定时器触发。两套定时器只负责停服。Mac 任务另行撤销安全组，要求登录会话在线、联网且 OAuth 有效。只读查询该实例实际挂载的所有安全组，分别核对 TCP 38443 与 38444 原家庭 /32 放行规则是否消失，并检查是否有覆盖端口的其他放行范围。仅报告数量和是否符合预期。权限失效、规则残留、定时器无证据分别标为待核，不输出来源或设备标识，不自动操作其他规则。

## 常规域名运维

适用于首次 USB 刷入本项目 v0.3.0 或更高版本的单台 ESP32-S3-Touch-LCD-1.85C-BOX V2。当前保持原分区表，两个 5 MiB 应用分区交替使用。升级不需要 SD 卡。仅更新应用，变更分区、引导程序或唤醒模型仍走 USB。原厂固件不能直接走此流程。

## 到货后先在家里操作

1. 完成 [#1–#3](TODO.md) 和 [首次刷机、配网](OPERATIONS.md)。`setup` 一次写入本机 LAN 证书、私钥、管理令牌和网络配置，重启后用 `status` 验证。先在局域网实测一次试运行超时回滚，并保留 USB 救援能力。存量 0.2.0 首次迁移应备份后按 USB 路径处理，避免管理身份丢失。
2. 家庭 Wi-Fi 下探测正式域名。把 YOUR_DSH_HOST 换成小豆语音服务的域名，不带协议或路径。Windows 使用 curl.exe。

```sh
curl -i -X POST -d '{}' https://YOUR_DSH_HOST/speaker/ops/v1/report
```

预期 HTTP 401。若 503，先排查代理、DNS、TLS 证书链和 Nginx 路由，不要关闭证书校验。云端开发环境通过代理曾返回 503，阿里云实例走正式域名成功。探测不使用任何密钥。

3. 在已有阿里云实例的私人交互终端执行下方命令。仅供本人配对时查看，不经聊天、自动化日志或 GitHub 传递。公钥用于验签，单独的运维令牌只允许设备上报和取包。签名私钥留在服务器。

```sh
sudo python3 -I /opt/speaker-ops/ops.py pair
```

4. 在本地关闭串口监视器，替换串口和域名，按提示输入公钥和令牌。重启后等待网络和 SNTP 就绪，再查云端状态。与小豆语音配对、设备工具配对相互独立。首次配对无需改变现有 DSH、米家 MCP 或音箱模拟器。小爱保持停用。

```sh
python tools/speaker.py pair PORT --ops --host YOUR_DSH_HOST
```

解除运维配对使用 `python tools/speaker.py pair PORT --ops --clear`。未配对不启动上报任务。配对后关掉家庭电脑仍可用。不要将局域网管理接口转发到公网。

## 原域名服务的日常操作（不适用于已迁移的设备）

仓库根目录，使用已授权的 Workbench CLI，设置环境变量 BOX_INSTANCE 为对应 ECS 实例 ID（默认 cn-shanghai，可用 BOX_REGION 修改）。先核对目标主机及最近的上报时间。查询不需要把任何设备令牌交给 Codex。

```sh
python tools/cloud_ops.py status
python tools/cloud_ops.py logs -n 10
```

直接在服务器终端还可以持续跟踪。以下命令中的 `-f` 只跟踪新上报，Ctrl+C 可退出。

```sh
sudo python3 -I /opt/speaker-ops/ops.py logs -n 5 -f
```

- 每条记录有 UTC 接收时间、版本、槽位、随机开机标识 boot、试运行 pending、运行秒数、复位原因、音频前端 afe、会话阶段、服务、麦克风和参考信号峰值、可用堆、丢帧及识别开始计数。interrupts 是 ASR 开始次数，包含正常说话。events 数组记录开机以来的毫秒数和固定事件名。lost 是队列满时丢弃的事件数。不会上报音频、转写、提示词、IP、Wi-Fi 名、密钥或原始串口日志。故障详情仍可能需要 USB。
- 日常约 30 秒上报一次，发生事件时最短间隔 8 秒，试运行约 5 秒。未收到成功响应时保留批次重试，可能重复。内存暂存 48 条，另有最多 24 条待发送，重启时未传部分会丢失。服务器每次写入时只保留最近 4096 批且不早于 7 天的记录。长时间离线时最后记录会保留到下次上报。没有新时间戳不代表仍然在线。
- 发布仅通过管理员终端进行，未向模型或公网提供管理命令。服务端见 [部署说明](../server/ops/README.md)。

### 发布一次更新

1. 核对运行槽、待机和供电。使用比设备当前版本更高的三段数字版本，修改 version.txt。示例使用 0.3.1。保持板型、分区和 NVS 兼容。在 ESP-IDF v5.5.2 中构建。0.4.25 起旧工程先按 [README](../README.md#在-mac-或-windows-上开始) 重新生成 sdkconfig，使用项目构建目录下独立的 FatFs 组件，不修改 SDK。测试需要 `tools/init.py` 创建独立测试身份，正式设备凭据不参与编译。
2. 做完下列本地验证，再决定是否发布。最后一行会实际下发更新。只对已授权的设备操作。

```sh
python tools/init.py
idf.py reconfigure
idf.py build
python -m esptool --chip esp32s3 image_info build/ai_speaker.bin
python -m unittest discover -s tests -v
cc -std=c11 -Wall -Wextra -Werror -I main tests/update_test.c main/update_policy.c -o build/update_test
./build/update_test
cc -Wall -Wextra -Werror -Imain tests/ota_cache_test.c main/ota_cache.c -o build/ota_cache_test
./build/ota_cache_test
python tools/cloud_ops.py status
python tools/cloud_ops.py publish 0.3.1
```

3. 返回 SHA-256 表示服务器已发布，等待设备拉取。不要把发布成功当成升级完成。120 秒内无设备记录、同版本、降级、上一轮试运行未完成或与上次尝试相同的镜像都会拒绝发布。设备待机且音频健康时才开始。下载中临时暂停唤醒，升级后会重启。清单有效期 24 小时，下载限时约 180 秒。升级不写入运行槽。
4. 连续查看 `status` 和 `logs`。核对新版本、槽位切换、attempt 与发布摘要相同、pending 为 true、afe 为 true。等开机至少 20 秒，确认网络与音频正常。首次实机升级请现场检查屏幕、触摸、收音和播音。**在新固件启动后 180 秒以内**，用这一轮的 16 位小写十六进制 boot 替换 BOOT_ID，执行确认。

```sh
python tools/cloud_ops.py confirm BOOT_ID
python tools/cloud_ops.py status
```

5. 确认命令只登记本次试运行的确认意图。看到同一 boot、目标版本及 pending 为 false 后才算生效。可再重启复核。若来不及确认，可在家用局域网 `control IP confirm`。不确认时，主循环超时申请回滚。系统卡死可能需要按复位键，由引导程序尝试退回上一有效槽。回滚不恢复 NVS、SD 卡或已执行的操作。
6. 需要停止分发时执行 `python tools/cloud_ops.py withdraw`。撤回会移除清单和待发确认，已经下载的包不能远程撤销。新版本若已确认，恢复旧代码应重新构建更高版本发布。回退后不重复下发同一摘要，修复并发布新构建。下载途中断网不切槽，网络恢复后可重试。

## 到货后的实测清单

- [ ] 供电稳定，先做局域网 OTA 和回滚。检查 Wi-Fi、语音服务和运维配对重启后都保留。
- [ ] 云端实时观察唤醒、对话、打断、结束、Wi-Fi 断连与恢复。核对不会出现对话内容，观察空闲内存、音频丢帧及传输期间卡顿。
- [ ] 播报期间发布，验证等待回到待机。下载中断网，旧版本仍启动，恢复后完成更新。
- [ ] 第一次远程试运行不确认，验收 180 秒回退、原槽可用和无重试循环。换新构建，确认后重启并复核版本。保存脱敏结果到 #5、#8。

## 家庭 Mac 临时远程诊断

板端的运维入口不可达时，可以使用家庭 Mac 轮询局域网 HTTPS，通过已授权的 Workbench 在同一台 ECS 上交换诊断摘要。只适用于机主的独立实例。它不依赖语音服务或 Vercel，也不修改 Nginx、DSH、运维配对或现有服务。不开放公网或局域网监听端口。Mac 需要保持登录、开盖、联网、接电，音箱地址如有变化应先用原身份核对并更新本机地址。OAuth 失效需要本人续权。

在已经布置临时诊断的 ECS 上，以管理员身份执行以下命令。也可以在有 Workbench 授权及 BOX_INSTANCE 的电脑上用 `python -m tools.home_debug status` 等价调用。仅能在管理员终端使用。

```sh
python3 -I /root/.xiaodou-visit/visit.py status
python3 -I /root/.xiaodou-visit/visit.py logs
python3 -I /root/.xiaodou-visit/visit.py probe
python3 -I /root/.xiaodou-visit/visit.py stop
```

- `status` 返回上次采样和接收时间，`logs` 返回最近十次，`age` 单位秒。超过 125 秒标记离线，旧记录不能证明设备仍在线。只记录状态与计数，无 IP、录音、转写或凭据。每次写入时最多保留 720 次、最近 24 小时的数据。停用后最后的记录仍在私有目录。
- `probe` 要求 Mac 再读真机状态并从 Mac 向配对域名的运维接口发空 POST。预期 `dsh_http=401` 仅证明 Mac 到达鉴权层，不能证明微雪直连或已配对的请求成功。该值会保留到下次探测。
- `stop` 请求终止音箱当前对话，不会停止诊断程序。命令会真实生效，仅在确实需要时使用。每次只允许一个请求，110 秒过期。等待下一次轮询后，核对样本中 `ack` 与请求 `id` 相同且 `result=ok`。请求取出即消费，若掉线应先检查设备状态。不能从此入口远程开启麦克风、执行任意命令、下发固件或确认 OTA。
- 仅首次建立临时通道时，在 ECS 创建权限 0700 的独立目录 `/root/.xiaodou-visit`，放入本仓库 `server/ops/visit.py` 并校验 SHA-256。不要覆盖已有实例。Mac 端从仓库根目录运行下方命令，使用本地 `.local/lan-ip`、`device.crt` 和 `token`。到期时间为未来 48 小时以内的 Unix 秒。默认约 60 秒一次，失败退避。不要同时运行两个采集进程。

```sh
python -m tools.home_debug serve --host YOUR_DSH_HOST --until UNIX_SECONDS
```

本次 Mac 使用当前登录会话中的限时进程，不会开机自启。私有运行目录为 `.local/home-visit`。如需提前结束，在仓库根目录读取 `cat .local/home-visit/resident.pid`，用 `ps -p PID -o command` 核对确为本次 `tools.home_debug serve` 后再发送 `kill -TERM PID`。不要提交私有目录。
