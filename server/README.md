# 小豆服务端交接

从仓库根目录操作。新会话先看本文和 [微雪配对](../docs/VOICE.md)。更换开发电脑时可以直接克隆仓库跑离线测试。继续使用现有服务器时，不要重复安装、生成新令牌或创建新会话。

## 组件与入口

[BOX V2 远程 OTA 与诊断](ops/README.md) 使用独立的 speaker-ops 服务。[配对与云端命令](../docs/REMOTE.md) 不依赖 DSH 插件。

| 仓库目录 | 当前服务器 | 用途 |
|---|---|---|
| [dsh-session-bridge](dsh-session-bridge) | DSH Web profile 的同名私有包 | 在原有 DSH 进程内提交问题并接收增量。设置 → 会话桥接展示信息。插件市场的本机目录仅供本实例使用 |
| [会话中继](lx06/model.py) | /opt/lx06-service/model.py，box-voice.socket | 转发微雪和实验室请求。旧 lx06.service 和 lx06-ai.socket 已停止且禁用自启 |
| [米家 MCP](mijia-mcp/README.md) | /opt/mijia-mcp，mijia-mcp.socket | 小豆工作区独立挂载。使用已扫码的原生授权，无需小爱监听 |
| [语音实验室](../docs/VOICE_LAB.md) | /speaker/lab/，/speaker/lab/live | DSH 主站用户使用真实语音和工具，和微雪共用连接名额 |
| [bridge](../bridge) | /opt/speaker-bridge，speaker-voice.service | 微雪 WSS 音频、流式 ASR、会话对接、PCM 下发。MCP 设备工具使用独立服务 |
| [main](../main) | BOX V2 固件 | 唤醒、回声消除、采集、字幕、播放与打断 |

已验证的主机环境为 Ubuntu、systemd、Nginx、Node 24、Python 3.14、DSH 0.3.0-rc.4 和 dshmarket 1.88.6。服务器的 DSH 服务名为 dsh-speaker。调整域名、路径、用户或版本时先核对单元配置与插件接口。原 lx06-voice 的命令行补丁已由安装包接替。不要同时加载旧 --patch 与新包。

### 离线验证

本地验证使用 Node 24 和 Python 3.12。依赖清单也覆盖服务器的 Python 3.14。首次安装依赖需要联网，测试本身不会向音箱下发声音。

```sh
(cd bridge && npm ci && npm test)
node --test server/dsh-session-bridge/*.test.mjs
node --test server/mijia-mcp/workspace.test.mjs
python3 -m unittest discover -s server/mijia-mcp -v
# 以下 Python 环境只用于回归旧适配器
python3 -m venv .local/lx-check
.local/lx-check/bin/python -m pip install --require-hashes -r server/lx06/requirements.lock
(cd server/lx06 && ../../.local/lx-check/bin/python -m unittest discover)
python3 server/prepare-catalog.py .local/catalog --url https://dsh.example.com
```

Python 库需与锁文件匹配。Linux 服务上运行守护程序用 -EsB，模拟测试不要设置 LX06_MEDIA_BASE，不需要小米登录。长故事打断测试可在 server/lx06 目录给测试命令加 LX06_STORY_SECONDS=65。

### 本机接口

默认连接 DSH 服务用户的 ~/.lx06-host/voice.sock，权限 0600。保留旧路径以兼容现有绑定。外部适配程序通过受限的 systemd Socket 单元和 [model.py](lx06/model.py) 中继。每个连接一次请求，UTF-8 JSON 行，保持读端和写端打开直至终态。

```json
{"question":"请用两句话解释彩虹。","stream":true,"voice":false}
```

- stream 控制可见正文增量。voice 为 false 时走文字模式，不启用语音追问处理。voice 为 true 时按短句缓冲并报告进度。用户输入、思维片段、工具参数和工具结果不会作为正文增量转发。
- delta 是可追加的正文。遇到 reset 丢弃本次尝试尚未播放的内容。最终 answer 是完整答案，核对前缀后只播剩余部分。error 结束本轮。progress 是短暂提示。收到 ask 和 id 时在同一连接发送匹配的 id 和 speech。断开后取消本轮转发，已经产生的外部操作不保证回滚。
- 当前只绑定一个 standard 会话，沿用其工作区权限、工具和记忆。并发请求可能得到忙提示。新服务如果需要独立权限或记忆，先另设服务身份和绑定。不要开放 TCP 直通或让客户端随意指定工作区。迁移时 DSH_BRIDGE_HOME 要在插件与中继中保持一致，另可设置 DSH_BRIDGE_WORKSPACE 和 DSH_BRIDGE_TITLE。
- 实时文字来自 agent/assistant-stream，仅处理当前 Agent、请求和尝试的 text-delta。小豆以外的会话保留网页行为。语音模式首句在第 10 字后遇标点或约 34 字时发出，后续片段较长。微雪和实验室可在同一段合成期间播放 PCM。短答可能直接走最终答案。

### 仅为小豆关闭 Thinking

私有桥接插件 v1.0.1 支持按绑定会话选择模型。实验室和微雪的 DSH 通道共用这一会话，在网页打开同一个小豆会话也沿用此选择。豆包直连、普通网页会话、微信和其他工作区不参与切换。

1. 在 Web profile 的 cordis.patch.yml 中，将 [专用 provider](dsh-session-bridge/ark-xiaodou.example.yml) 整段缩进到 llm-pi-ai 的 config.providers 下，与 ark-plan 并列。继续用原来的 ARK_MODEL_API_KEY 和 deepseek-v4.1-flash。保留 agent-default-model 的 ark-plan。这里的 deepseek 兼容格式会显式发送 `thinking.type=disabled`，只省略推理参数会沿用上游默认值。
2. 只在已有的 `~/.lx06-host/workspace-session.json` 增加 `"xiaodouThinking": "off"`，保留原 sessionId 和私有文件权限。更新插件或 provider 后重启 DSH，等 Web 与本机 socket 都就绪。桥接读取绑定时验证空闲会话和目标路由，调用 agent.model.select 并持久化。不要调用会更新全局默认值的 sessionController.selectModel。已绑定会话换成其他模型时不会强制切回。
3. 本机发 `{"op":"status"}` 加换行可应用选择并检查 provider、model、reasoningEffort 和 preset。不要公开响应里的会话 ID。若要恢复，先将字段设为 `"default"`，查询一次 status 验证 ark-plan，再移除该字段。仅删字段不会撤销已持久化的选择。切回后才能安全移除专用 provider。

### 新服务器部署

1. 先安装 DSH Web 服务并确认 standard 模式可用。用 DSH 运行用户配置模型，不把模型凭据拷入包内。在安全位置备份 profile、原有启动参数和工作区。要沿用旧会话，需私下迁移工作区、DSH 会话存储及 ~/.lx06-host/workspace-session.json 并保持路径相符。新安装无绑定时插件会在首次请求创建会话。不要复制运行时 socket。
2. 用管理员在仓库根目录执行下列第一条命令，替换示例域名。第二条用实际运行 DSH 的账号执行，dsh 和 pnpm 须在该账号 PATH 内。检查 Web profile 的 package.json 依赖和 dsh.profile.bundles 均包含 dsh-session-bridge。已有其他 bundle 时保留它们。

```sh
python3 server/prepare-catalog.py /opt/dsh-session-bridge --url https://dsh.example.com
dsh plugin --profile web add file:/opt/dsh-session-bridge/tarballs/dsh-session-bridge-1.0.1.tgz --ignore-scripts
```

3. 要让本机市场也可发现，给 dsh-speaker 的 systemd 单元配置 Environment=DSH_MARKET_POLICY=/opt/dsh-session-bridge/policy.json。合并既有策略时只增加 catalogs 条目。当前服务器的私有包和 lockfile 可能引用 /opt/dsh-session-bridge 根目录下的同名 tgz，迁移时保留原包和校验值。升级应提升版本再重新打包。重启 DSH 后检查插件页和设置页，验证本地文件源有一个有效条目。无需上传到 npm 或社区市场。
4. 安装共享的 [model.py](lx06/model.py) 到 `/opt/lx06-service/model.py`，将 [模板](lx06/lx06-ai@.service) 放进 `/etc/systemd/system/`。模板使用系统 Python 标准库，以 dsh-speaker 身份运行。保留 `/var/lib/lx06` 目录（新机建空目录即可）和 `/etc/speaker-bridge`，因为 `InaccessiblePaths` 引用这两处。不要启用 `lx06.service`、`lx06-ai.socket` 或旧 MP3 入口。
5. 配置 `/etc/speaker-bridge/voice-speech.key` 为 root 专用 0600 的 Agent Plan 凭据。按[语音网关](../docs/VOICE.md)安装。脚本读取步骤 4 的模板生成 `box-voice@.service`，启用 `box-voice.socket`。接着按[实验室说明](../docs/VOICE_LAB.md)安装同源入口，检查登录和语音。
6. 按[米家接手说明](mijia-mcp/README.md)恢复独立工具，合并 Web profile 和小豆工作区提示词，做只读检查。不要用部署文件替换整份生产配置。
7. 日常检查 `systemctl is-active dsh-speaker speaker-voice box-voice.socket mijia-mcp.socket speaker-bridge speaker-simulator speaker-ops` 和 `nginx -t`。模拟器状态以 #7 的切换记录为准。回退时恢复匹配的代码、profile、依赖和服务设置，仅重启涉及的单元。备份、登录链接、完整配置和密钥均不入库。

### 历史延迟对照

旧小爱端仅保留历史数据。日常开发只运行微雪侧基准，无需恢复旧服务。

把 bridge/voice-benchmark.mjs 与 server/lx06/benchmark.py 分别放在相应服务目录。使用有权访问该端 socket 的服务用户，在受控环境通过 systemd LoadCredential 提供名为 speech 的凭据，设置 DSH_LIVE_TEST=1 再运行。脚本会写入三个真实问题并消耗两组语音额度，不会让家里音箱出声。历史测试按两端依次进行。

基准从文字交给 DSH 开始。对每个问题，等待完整答案后发旧 HTTP 请求，同时让新链路用先到的短句合成。微雪取首个 PCM 包，小爱取可供下载的首个完整 MP3。两条路径复用同一次模型生成，首段长度可能不同。结果包括分段和协议的共同影响。单位为毫秒。

| 问题 | 微雪旧 | 微雪新 | 小爱旧 | 小爱新 |
|---|---:|---:|---:|---:|
| 雨后彩虹 | 3084 | 2603 | 3529 | 3378 |
| 弯月 | 3167 | 2777 | 3454 | 3090 |
| 小兔找星星 | 4649 | 4375 | 4355 | 3565 |

不含前置语音识别、米家轮询、终端下载和实际扬声器延迟。两端各自三次合成使用一条 TTS WebSocket。连接可由服务端关闭，客户端会重新建立。WebSocket 在出音前失败时可退到同一套餐的 HTTP 接口。小爱通过临时地址的取音请求确认下发。微雪硬件仍需到货测量。
