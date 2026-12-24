# 微雪小豆语音调试

## 待机唤醒诊断

0.4.37 起通过已配对的局域网 `status` 查看 `wake_counts`，三个累计值依次为检测到声音活动的片段数、MultiNet 候选次数、成功投递唤醒事件次数。环境声音也会触发活动检测。请记录单次测试前后的差值，不用活动数当呼叫次数。

- `wake_phrase` 和 `wake_score` 记录最近一次已注册候选。0 表示尚无候选，1 是“小豆”，2 是“你好小豆”。分数为模型返回值乘 1000 后取整。0.4.49 中，最近 1 秒内没有扬声器参考峰值超过 50 时短词门槛为 0.20，否则仍为 0.35。完整称呼仍为 0.10。候选被拒时也更新分数，完全没有候选时保留上一次的值。判断是否唤醒要看 `wake_counts` 第三项增量。
- `wake_audio_ms` 和 `wake_compute_ms` 分别累计送入模型的音频时长和推理调用耗时，后者包含调度等待。用同次开机内的差值比较，计时不包含 VAD、网络和问候。测量期间复用同一个校验过设备证书的 HTTPS 连接，避免频繁新建 TLS 影响负载。
- 若唤醒已成功但没有回答，再检查 `joined_ms`、`speech`、`start_ms` 和 `final_ms`。不要把已进入 Listening 计为问题识别成功。语音内容只在获准的测试时间窗内对照，不写入运维上报。

## 0.4.53 麦克风到网关的时序

在同次启动、同一段持续播放内读两次已配对的 `status.flow`，建议相隔 10 秒以上。数组按顺序包含开机毫秒、麦克风采集样本数、AFE 输出样本数、上行入队帧数、发送成功帧数、读取错误数、单帧最大发送毫秒、发送错误数和 I2S 接收队列溢出次数。均为 32 位无符号数，除最大发送时长外按差值分析，注意回绕。前两项样本计数除以 16 得毫秒，两项帧数乘 20 得毫秒。只对比同一语音会话内的稳定段，待机时上行不发送，建连会先积压后追赶。

ESP-IDF 5.5.2 的 `i2s_channel_read` 在接收队列接近满时可以切换到新 DMA 块，跳过当前块的未读部分。溢出计数只统计队列真正溢出。16 kHz 下把每块从 240 帧调到 256 帧，两个块正好覆盖 32 ms，四块覆盖 64 ms。两路原始麦克风采样保留，测量峰值后取平均值，与回声参考一起送入单路高性能 AEC。核对采集时长是否跟得上实际时间，再查 AFE、入队与网关到达间隔。各计数只反映时长或数量，无法证明识别内容正确。

## 0.4.49 播放与拾音

- `status.mix` 依次为麦克风触顶帧数、参考放大后越界帧数、两次状态采样之间的 AFE 输出峰值、会话内语音活动累计起始次数、最近一次 DSH 起播等待毫秒。第三项是即时峰值，不能与原始通道瞬时峰值逐帧相除来计算消回声量。第四项含扬声器引起的活动，不能代替 ASR 定稿或真人说话次数。
- DSH 首次播放以 24 kHz 解码后的样本数计量。目标 400 ms，最多等待 280 ms，结束标记、取消或队列接近满时提前结束等待。`audio_timing[0]` 表示起播预装量（毫秒），与等待耗时不同。对照 `tts[2]` 的增量与 `audio_timing[1]` 的本段最大写入间隔。短回答和长故事分别测。
- 网关仅对时间范围与问候重叠、且内容完整匹配问候片段的延迟识别额外过滤。问题带有新内容时继续处理。会话结束的 `BOX stream` 记录固定结束类别、上行帧数、相邻帧最大到达间隔（毫秒）、发送前积压字节峰值、过滤前识别定稿数，不含对话或凭据。

## 0.4.42 云端小豆上行

只在已唤醒的云端小豆会话中，每帧 20 ms PCM 附带布尔值 `reference`。它表示采集时最近一次原始参考通道峰值超过 50。网关用它在识别音频时间轴上修正播放时段。排队时不能只按服务器发出语音的时间判断回声。旧版没有这个字段，仍按原方式处理。实验室和 Seeduplex 不使用这条处理路径。

会话建立前的队列由 200 帧增加到 600 帧，覆盖 12 秒建连等待，额外占用约 253 KiB PSRAM。队列仅包含本次激活后的声音。慢连接仍会增加识别延迟。测漏听时同步记录 `max_queue`、`dropped`、`asr_starts`、`tts`、DSH 实际收到的轮数及插话时机，区分未采到、识别缺字和被错当成回声。

0.4.44 对应网关在有参考信号及其后 260 ms 内将每帧峰值限制到 1024，较轻的帧原样通过。其余时段增益上限 16 倍，按每帧峰值限制到 16 位范围。整帧只有一个增益，不能单独分离同时讲话和外放。文本回采匹配仍保留。硬件 ES7210 的通道编号与 RMNM 数组下标不同，本板调低 ADC 0 影响的是第一路麦克风。换板时先用固定短音比较原始四路峰值。

## 0.4.30 云端小豆待机预连接

1. 先部署兼容旧固件的 `bridge/voice.mjs`。仅已配对的 BOX 在云端模式、网络和时间就绪、待机且无试运行或刷写时预连。握手后发 `standby.open`，收到 `standby.ready` 后上报一次握手和往返耗时，随后每 8 秒用 `standby.check` 保活。只保留一个待机连接，服务端只记录首次的毫秒数。
2. 待机期间麦克风只供板端唤醒检测，连接不发送音频、不调用 ASR、DSH 或 TTS。网页实验室仍可正常使用。活跃对话共享一个名额，网页在对话时设备唤醒不能抢占。唤醒或点按才发送 `session.create`，网关回复 `session.created` 后开始上传该轮的缓冲音频。
3. 上次确认超过 2 秒，唤醒时先做一次往返检查。待机应答超时 1.5 秒，握手等待上限 5 秒。建立会话前若预连接已失效，会重新走普通连接。断线后待机重试退避至最多 60 秒，用户唤醒可提前打断等待。切换模式、开始刷写或临时配置到期会放弃旧预连接。会话建立后遇到异常不会自动重发对话。
4. 跑 `python3 tests/standby_host.py` 及 `cd bridge && node --test *.test.mjs`，实机看 `journalctl -u speaker-voice -o cat | grep '^BOX standby '`。connect_ms 是已提前完成的握手时间，rtt_ms 含调度时间，不能直接换算为开口加速。按[回家清单](HOME_TEST.md)核对实际响声、识别和插话。

## 临时语音 IP 配置（0.4.19 起）

0.4.20 支持[待机远程切换](REMOTE.md#微雪独立-ip-运维窗口)。切换到云端前由真机验证已配对的 WSS 握手。HTTP 101 只表示连接鉴权通过，语音会话需要现场唤醒。

本地小豆和 Seeduplex 的连接方式保持不变。只有云端小豆模式在存在有效的专用签名配置时才改用 `wss://<IPv4>:38444/speaker/voice/v1`。仍需原语音配对，校验证书和目标 IP，不允许明文。运维端口 38443 与语音端口独立。没有语音配置或配置到期时，新会话使用原域名。

当前临时配置截止时间为北京时间 2026-12-25 21:00。独立实例 `box-voice-visit.service` 使用 [独立配置模板](../bridge/deploy/voice-visit.nginx.in)，HOME_SOURCE 仅替换为已批准的单一家庭出口 /32。配置、证书和私钥与原站点分离。服务使用受限账户和 systemd 凭据，`box-voice-cutoff.timer` 独立停服，并有运行时限。访问记录仅含状态、耗时及字节数。到期核对服务停止和规则撤销，新时间窗需要有效的签名配置。

专用语音入口只应转发设备 WebSocket 路径，限制家庭公网来源并设置硬截止时间。准备带 IPv4 SAN 的独立服务证书。局域网实测使用命名曲线 prime256v1 通过。将签名工具放在独立语音目录，由管理员在该目录使用 `python3 -I private_ops.py voice-profile <IPv4>`，读取该目录的 server.crt 与 until（Unix 秒，最长 48 小时）。仅通过 USB 向待机且已确认的板子写入生成的配置。原运维配置不能替代语音签名。不要传输签名私钥。

### IP 入口真实服务回放

仅在已授权时间窗内、设备待机且实验室无人使用时运行。会占用唯一语音连接、消耗豆包和模型额度，在现有小豆会话留下测试问答。问句由豆包 2.0 合成，在内存中转成 16 kHz，按 20 ms 发送。语音走 ECS 回环的临时 WSS 入口，校验证书指纹和配置证书中的 IP，固定 TLS 1.2。此回放覆盖网关、ASR、DSH 和团子 TTS，不经过家庭公网、真实唤醒、双麦、屏幕或扬声器。未部署的候选代码也不会随测试加载。

`standby=1` 先预连接 12.5 秒再模拟唤醒，`standby=0` 测普通连接。脚本主动避开已有连接，包括真机待机预连接。需要重跑时，可在设备空闲时暂时切到本地小豆，结束后恢复云端小豆。

在有 Workbench OAuth 的终端，从仓库根目录执行。`mode=0` 做问候、五轮和告别。改成 `mode=1` 测短插话，`mode=long` 测故事首包后第 50 秒插话。改成 `mode=bye` 在连接就绪后立即提问，第一次告别时插话，答完后再次告别。每次只跑一种。发现正在使用或即将过期就停止，不重启服务、不续期。测试脚本从标准输入运行，服务端不写文件。

```sh
mode=0
standby=1
case "$mode" in 0|1|long|bye) ;; *) exit 1 ;; esac
workbench exec --instance-id "$BOX_INSTANCE" -r cn-shanghai --timeout 165 --command "$(
  echo "export BOX_INTERRUPT=$mode BOX_STANDBY=$standby"
  cat <<'REMOTE'
set -eu
cd /opt/speaker-bridge
test "$(ss -Hnt state established '( sport = :3083 or sport = :38444 )' | wc -l)" = 0
runuser -u speaker-voice -- env BOX_LIVE_IP=1 BOX_STANDBY="$BOX_STANDBY" BOX_INTERRUPT="$BOX_INTERRUPT" BOX_VISIT_UNTIL="$(cat /opt/box-voice-visit/until)" /opt/dsh-speaker/node/bin/node --input-type=module - <<'JS'
REMOTE
  cat bridge/voice-ip-check.mjs
  echo JS
)"
```

- 以 `PASS` 及完整轮次数为准。`asr` 从输入音频发完到识别定稿，合成语音自带尾部静音，可能影响这个值。`model` 到首段下发文字，包含 DSH 处理与分句。`tts` 到首个音频包。`total` 是以上三段合计。第 0 轮是唤醒后主动问候，含等待时间，不计入普通提问均值。
- `interruptMs` 从输入插话到收到识别开始事件。旧响应随后不得再输出。`maxGap` 根据 24 kHz 单声道 16 位音频和收包时间估算，不代表扬声器测量。`correct` 仅检查预期关键词，不能代替语义或听感验收。
- b8659c6 起仅给微雪启用 640 ms 的服务端待发送音频队列。按原先 160 ms 提前量和至多 80 ms 单包节奏发往设备。后续字幕与对应音频排队，打断会取消整轮。`audio.done` 等到排队音频发完。浏览器不启用此预取。实机关注断流计数、字幕先后、插话后残音与连续五轮，不拿服务器回环代替实机结论。

## 先验证现有服务

在阿里云用模拟音箱经正式域名、TLS、Nginx 和 `/speaker/voice/v1` 发过连续两轮合成提问。豆包 ASR、已有小豆会话和 TTS 均返回了有效结果。开发网络曾收到 503。到家后在家庭 Wi-Fi 先执行无密钥探测，替换 YOUR_DSH_HOST 为域名。

```sh
curl --http1.1 -i -H "Connection: Upgrade" -H "Upgrade: websocket" https://YOUR_DSH_HOST/speaker/voice/v1
```

预期 401。遇到 503 先对照 DNS、代理、TLS 和反代日志。不要加 -k。这个入口与 [MCP 设备工具](DEVICE_TOOLS.md) 的 /speaker/v1 分开，测试语音无需停用工具模拟器。

### 原域名 443 分层检查

先核实既有域名备案及接入状态。此前 Mac 曾走 utun7，另一次转发测试由 Mac 重新建立 TLS 1.3，均不能当作与微雪直连完全相同的对照。用 Mac 的 route -n get 加目标 IPv4 核对实际路由接口，检查有无系统隧道。仅关闭浏览器代理不能排除隧道。保持原 DNS、健康检查、证书校验和端口。在现场同一家庭 Wi-Fi 使用正式域名和下列无凭据请求，与板端同一时段的脱敏连接阶段、TLS 错误码和 HTTP 状态对照。curl 需要支持对应 TLS 版本，失败先检查 `curl -V`。不传 Cookie、设备令牌或录音。

```sh
host=YOUR_DSH_HOST
for v in 1.2 1.3; do
  curl -sS --http1.1 --max-time 8 --tlsv"$v" --tls-max "$v" -o /dev/null \
    -w "voice TLS $v status=%{http_code} handshake=%{time_appconnect}\n" \
    -H 'Connection: Upgrade' -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' \
    -H "Sec-WebSocket-Key: $(openssl rand -base64 16)" "https://$host/speaker/voice/v1"
  curl -sS --http1.1 --max-time 8 --tlsv"$v" --tls-max "$v" -o /dev/null \
    -w "ops TLS $v status=%{http_code} handshake=%{time_appconnect}\n" \
    -H 'Content-Type: application/json' -d '{}' "https://$host/speaker/ops/v1/report"
done
```

- 两条路径均期望 401。网页 200 无法证明 WSS 可用。经代理时 TLS 建连时间可能只反映首段。不要把代理返回的 503 直接归为备案拦截。
- 比较板端 SNTP、DNS、IPv4/IPv6、Mac 的 VPN 或代理状态和出口是否一致，不公开实际地址。核对同一时段源站是否收到握手。只有 HTTP 访问日志为空时，还不能判定请求没到。若能见到 ClientHello，继续核对 SNI、TLS 告警和重置方向。若源站未见握手，先查域名接入、线路和上游策略。默认虚拟主机拒绝不匹配的 TLS 握手，纯 IP 致命告警不能用作正式域名失败的证据。不要关闭 SNI 或校验。
- 优先恢复合规的原域名 HTTPS/WSS。备案和接入确认后，先要求真机两条无密钥路径稳定返回 401，再验证配对 WSS 101、正常遥测、长连接和断线重连。限时入口不能长期使用。保留 Vercel 已有健康检查，主站可达不代表具体项目可用。

## 告别与回采离线复现

从仓库根目录运行。只使用模拟识别事件和全零数据计算包时长，无需麦克风、联网合成或 DSH。Node 依赖应已安装。

```sh
mkdir -p build
cc -std=c11 -Wall -Wextra -Werror -Imain tests/session_test.c main/session.c -o build/session_test
./build/session_test
node --test --test-name-pattern='BOX|farewell' bridge/voice.test.mjs
```

1. 以告别首包为零点。交接回放在 121 ms 开始插话，802 ms 后才见识别开始，即 923 ms。没有对应 DAC 时间，因此把最后写入时刻作为变量。若在 500 ms 写完，旧版最早在 850 ms 排队退出，早于 923 ms。若在 800 ms 写完则旧窗口已够用。此例为时序模型，不代表那次真机一定退出。
2. 0.4.21 候选在处理 DSH 告别队尾时等待最多约 1200 ms。新 ASR 开始会切换流，旧会话或流失效时取消等待。主循环仍核验退出事件。普通播报、45 秒空闲、本地小豆、Seeduplex 与网页逻辑未变。无人插话时 DSH 告别多等约 850 ms，期间仍会上传音频，超出窗口的识别通知仍可能来不及。
3. 网关候选保持 450 ms 原始窗口。窗口外仅延续已命中且文字未变，或确实包含在播报文本中的同句结果。窗口内不把“不、别、没、勿”的替换当作同音误差。回归覆盖 557/558 ms 延迟、否定词修订、同前缀新请求、重复定稿和下一轮再次告别。与外放完全同词的输入仍可能被过滤，收紧规则也可能放过转写错误的回声。需有人在场时成对复测，先测无人插话的误触发，再测主动插话的漏接。

## 首次配对

完成 [V2 备份和首刷](OPERATIONS.md) 后，关闭串口监视器。把 PORT 和 DEVICE_IP 换成真机值。每次 USB 配置后等设备重启，再执行下一条。

```sh
python tools/speaker.py setup PORT
python tools/speaker.py pair PORT --voice --host YOUR_DSH_HOST
python tools/speaker.py status DEVICE_IP
python tools/speaker.py panel DEVICE_IP
```

1. setup 的 Key 仅用于直连 Seeduplex。只用小豆可以留空，重新 setup 会覆盖之前的直连 Key。
2. pair --voice 使用服务器 /etc/speaker-bridge/voice.key 的 64 位十六进制令牌。在自己的安全终端读取后通过隐藏提示粘贴，避免屏幕共享、日志和聊天记录。无需将套餐密钥或 DSH 登录信息写入音箱。当前 NVS 未加密，遗失时请轮换令牌并重启 speaker-voice。
3. 看到 agent_configured 为 true 后，在本机面板选“小豆 DSH”或在齿轮设置中切换到云端小豆，回到时钟页说“小豆”或轻触中央，等“我在听”再说。会话中轻触中央结束。待机时长按中央可播放测试音。
4. 正常说话即可插话。单独说“再见”或“小豆再见”会等模型告别语音播放结束后退回待机，插话则继续对话。“结束对话”按普通问题处理。切换口令有“切换到小豆”“切换到豆包”。切换已配置的服务后重新建立连接。目标未配对会停止并提示。断线后需重新唤醒。
5. 面板改音色后重新开始会话。也可通过 control 子命令发送 voice=1（Vivi）、voice=8（默认团子 2.0）、voice=7（玲玲姐姐）。设置写在本机，直连模式有独立的声音。解除绑定用 `python tools/speaker.py pair PORT --voice --clear`。

## 到货验收

- 核对 channels 的四路电平和真实 ES7210 接线。静音环境、说话、仅外放分别测。确认参考声道跟随扬声器后再评价 AEC。对照测试播报中的插话和播完后的同词追问，单凭文字相似不能认定回声。
- 屏幕和语音各启动一次。检查紧跟唤醒词的首字是否丢失。激活后建连期间最多缓存 200 帧（4 秒），记录 dropped 和 max_queue。待机不上传。未覆盖唤醒判定前的语音。
- 连续问答至少五轮。无人说话时播放十分钟，期望新增转写和自答均为零。asr_starts 是识别开始次数，含正常说话。记录每次测试的前后差值。
- 讲两分钟故事，第 50、90 秒插话，重复十次。确认停声、旧片段被丢弃、继续使用同一服务。无插话时在播放队列末尾标记后开始算 45 秒空闲。末尾标记不测量 DAC 尾音。对比实际录到的结束时刻。等待任务和播放有独立的 330 秒无活动保护。
- 在两个服务之间切换，检查旧字幕、声音和工具结果不会串入。检查 Agent 进度、语音追问及回答、云端任务取消与超时。网关中止转发不能保证已经执行的外部操作撤销。保持 LX06 监听停用。
- 记录说完到识别结束、识别结束到 DSH 回答、TTS 首包、设备开始播放四段延迟。服务端合成支持边收边播。TTS 首包不代表整轮端到端延迟。
- 按[告别回归表](HANDOFF.md#语音回归顺序)测等待、播报中、尾音三种打断，再完整告别一次。记录播放末尾、退回待机和下次唤醒的时刻。不要把 TTS 最后一包当作扬声器播完。
- 在 DSH 模式用自然语言询问一盏灯是否开启，核对[米家工具](../server/mijia-mcp/README.md)的只读调用和回答。若实验室可用而板端不可用，先查服务选择、配对、ASR 定稿和连接占用。

## 服务维护

当前部署使用独立的 box-voice.socket 和正在运行的 DSH，通过同一小豆工作区、会话、权限和记忆处理请求。测试前先释放实验室连接。持有语音令牌的人可以使用这个会话的能力。仅在可信设备上配对。需要隔离时先在服务端拆分会话。切换到豆包直连后上下文不共享。

本仓库包含 [DSH 会话桥接、LX06 和迁移说明](../server/README.md)。复用现有服务器时无需重新安装。再部署要求 Linux、Node 24、systemd、已有 Nginx 站点和 LX06 的 model.py、lx06-ai@.service 及其上游。安装适配器时使用 server/lx06 下的 model.py 和 systemd 模板。协议见 [voice.mjs](../bridge/voice.mjs)，每行一个 JSON 对象，发送 question、voice 和 stream，接收 delta、reset、progress、ask 和 id、answer 或 error，追问回复发送 id 与 speech。

1. 在服务器备份原站点和服务文件，检查 [安装脚本](../bridge/deploy/install-voice.sh) 中的路径。将 bridge 内容同步到 /opt/speaker-bridge，保留已有服务配置。在部署目录用 npm ci --omit=dev 安装依赖。用安全方式将 Agent Plan Key 写入 /etc/speaker-bridge/voice-speech.key，root 所有，权限 0600。
2. 以管理员执行 sh deploy/install-voice.sh。已有 voice.key 会保留。检查 nginx -t 和 systemctl is-active box-voice.socket speaker-voice。只对外发布 WSS，内部 3083 监听回环。网关一次接入一台设备，连接上限 30 分钟。ASR 和 TTS 使用 /api/v3/plan/ 路径，无自动付费端点回退。
3. 离线执行 cd bridge 后运行 npm ci 和 npm test。真实探测可用 voice-probe.mjs，需提供 CREDENTIALS_DIRECTORY 下的 box 和 speech 两个私有文件及参数 wss://YOUR_DSH_HOST。此探测消耗套餐并在共享会话留下数学问题。
4. 回退时先将设备切回已配好的直连模式，停用 speaker-voice.service 和 box-voice.socket，恢复原 Nginx 站点并检查语法后 reload。保留已有 DSH 和 MCP。小爱保持停用。

## 本地小豆的对照测试

本地小豆和 DSH 使用相同的 Agent Plan 双向流式识别及团子合成地址。语音输入为 16 kHz 单声道，识别窗口 700 毫秒。板端本地模式通过方舟 Chat Completions 完成工具调用，拿到整段回答后才发起合成。DSH 使用原有桥接进程，可提前发送模型增量。两者的模型上下文、请求时序与工具范围不同。

- 同一轮本地回答使用一个双向合成会话。输入按最多 48 个字符传输，不结束合成。按播放样本数和字级时间戳更新字幕，最初的时间戳尚未到达时先显示开头。起播前按 24 kHz 单声道 PCM 样本数缓冲约两秒。短回答收到合成结束事件后即可播出。等待中可插话，过期语音不播放。
- 从时钟页单喊“小豆”，再测试连问和点按。单喊会触发一次问候，计入模型与播报计数，不计入用户识别次数。点按只打开识别。旧版 DSH 网关需升级后才识别语音唤醒标记。
- 记录音量、原始参考峰值、麦克风是否触顶和播放队列断流数。本地版按播放时钟保留近期字幕，并在上传的 100 ms 音频包上记录外放参考是否活跃。根据识别结束时间查对应包和前三包的标记。与参考重叠的一两个字可能被当作回采，需复测短促插话、同词追问和告别。切换服务和退出时应丢弃迟到的字幕、音频和告别标记。
- 云端 BOX 网关按每包 20 ms 的上行时钟、已发送的 24 kHz PCM 字节数估算播报区间。将豆包的识别结束时间与该区间对齐，在播报期间和结束后 450 ms 内比对最近的播报文字。若中间结果已匹配，允许同一句的最终结果迟到，内容变为新请求时立即放行。新句不延长窗口。实验室不走此判断。
- 连接关闭时，若有命中，网关只记汇总数 `BOX echo candidates filtered`。计数无法证明实际回声或排除误拦。用音量 36 对照无人外放、重复同词、追加问题、短促插话和告别，分别核对额外轮次及漏答。
