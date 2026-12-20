# 音箱调试路线与待办

**设备到手先做 [#1 核对板型与原机备份](https://github.com/polish1020/esp32-ai-speaker/issues/1)。** 首次调试以屏幕、触摸、收音、播放和局域网管理正常为目标。SD 卡、豆包 Key 和云端 Agent 都可以稍后接入。

[全部未完成任务](https://github.com/polish1020/esp32-ai-speaker/issues?q=is%3Aissue+is%3Aopen) · [本地会话交接](HANDOFF.md) · [操作与恢复](OPERATIONS.md) · [设备工具](DEVICE_TOOLS.md) · [详细验收标准](PLAN.md)

## 从哪里开始

| 场景 | 顺序 | 通过后应看到什么 |
|---|---|---|
| 设备还没到 | 本机按交接文档构建，家庭网络做 #4，有余力再做 #8 | 镜像校验通过，明确 WSS 入口是否可达 |
| 第一次接 USB | #1 → #2 → #3 | 有可用的备份，能启动、收音、播放测试音，电脑能管理设备 |
| 无线更新 | #5 | 既能退回旧版，也能确认新版 |
| 豆包直连 | #6 | 单次唤醒至少 5 轮，播放中可打断，留存实测数据 |
| 云端工具 | #3 和 #4 → #7 | 工具返回 `target=device`，音量、背光及停止与实物一致 |
| 补齐应用 | #8–#11 → #12 | 诊断、设备工具、两种对话服务和日常界面完成后做稳定性测试 |
| 微信 | #13 | 只做独立回归，不阻塞上面任何一步 |

**停止条件**　V1、RP2350、AUDIO-Board 或板型不确定时，不写入 V2 镜像。启用安全启动、Flash 加密或备份不完整时，停在只读检查。不要用已编译的其他设备镜像替代本地构建。

## 任务索引

GitHub Issues 记录实时状态和验收结果。P0 优先排除阻碍，P1 逐条验证核心能力，P2 补齐功能和稳定性，P3 为可选项。优先级不代表必须串行执行。

| Issue | 优先级 | 工作 | 开始条件或说明 |
|---|---|---|---|
| [#1](https://github.com/polish1020/esp32-ai-speaker/issues/1) | P0 | 到货第一步 · 确认 V2、备份原厂 Flash 并完成 USB 首刷 | 实物到手，先只读 |
| [#2](https://github.com/polish1020/esp32-ai-speaker/issues/2) | P0 | 验收圆屏、触摸、双麦、扬声器和回声参考 | 首刷后，无卡、无 Key |
| [#3](https://github.com/polish1020/esp32-ai-speaker/issues/3) | P0 | 打通配网、局域网管理和断线重连 | 本地自检通过 |
| [#4](https://github.com/polish1020/esp32-ai-speaker/issues/4) | P0 | 到货前复测家庭网络到设备 WSS 入口的可达性 | 可提前在家庭 Wi-Fi 下做 |
| [#5](https://github.com/polish1020/esp32-ai-speaker/issues/5) | P1 | 验证 OTA、失败回滚和本地恢复 | 供电、局域网稳定 |
| [#6](https://github.com/polish1020/esp32-ai-speaker/issues/6) | P1 | 验收豆包 Seeduplex 连续对话、字幕、远场唤醒和打断 | 配网完成，有语音权限 |
| [#7](https://github.com/polish1020/esp32-ai-speaker/issues/7) | P1 | 将 Harness 的四个 MCP 工具从模拟器切到实体音箱 | 先通过 #3 和 #4 |
| [#8](https://github.com/polish1020/esp32-ai-speaker/issues/8) | P1 | 补齐真机诊断和脱敏日志 | 可提前开发 |
| [#9](https://github.com/polish1020/esp32-ai-speaker/issues/9) | P2 | 统一设备控制入口并验证离线口令 | 核对本地、远程入口 |
| [#10](https://github.com/polish1020/esp32-ai-speaker/issues/10) | P2 | 接通云端 Agent 语音问答与服务切换 | 尚需实现音箱主动问答 |
| [#11](https://github.com/polish1020/esp32-ai-speaker/issues/11) | P2 | 完善圆屏待机、实时字幕、静音和 SD 音乐 | 可按屏幕、媒体拆开 |
| [#12](https://github.com/polish1020/esp32-ai-speaker/issues/12) | P2 | 完成 24 小时稳定性验收并记录可回退版本 | 其余核心路径通过 |
| [#13](https://github.com/polish1020/esp32-ai-speaker/issues/13) | P3 | 可选 · 复核微信与大肥鱼主会话的连续性和权限 | 独立于真机调试 |

暂缓 ESP-Claw、本机 Agent 编排、Lua 扩展和整机代理。当前优先级是设备直连豆包、已有 Harness 和受限设备工具。后续如需本地 Agent，模型推理仍走云端。

## 本次核对的基线

固件源码 `e0bc1dc`，应用版本 `0.1.0`。这一轮仅验证了以下范围。

- 独立工作副本使用 ESP-IDF 5.5.2 重新生成身份并编译。镜像校验有效，应用大小 `0x1fdbc0`，5 MiB 槽位还剩约 60%。8 项 Python 测试、6 项 Node 测试和 C 会话测试均通过。
- 已有云端服务能查询模拟器，四个工具完成过模拟联调。模拟器走服务器回环。无凭据的 HTTP/1.1 升级请求在服务器本机收到 401，外部开发环境收到 503。家庭网络路径仍待验证，见 [#4 的探测步骤](DEVICE_TOOLS.md#从家庭网络检查入口)。
- 未做首次真机刷写、真实语音通话、远场拾音、实体工具回执和 OTA 回滚。进入 `agent` 后显示不可用符合当前代码，轻触返回豆包。开发缺口见 #10。
- 社区微信插件已接替旧适配器，核对时微信映射指向大肥鱼的主会话。尚未验证多轮交互与自动换房。不要重装旧适配器。

## 交给本地会话

> 继续这个仓库的音箱调试。先看 docs/TODO.md、docs/HANDOFF.md 和 docs/OPERATIONS.md，查 Git 状态及相关 Issue，保留本地改动。从 #1 开始，先做环境、板型、串口、安全状态、备份和校验。未确认板型、备份及写入授权前保持只读。通过后分阶段做 #2、#3。只记录实际观察，凭据在本地隐藏输入。不要提前切换云端模拟器，不改微信配置。

## 每次验收记录

将下表复制到对应 Issue 评论。原始资料留在私有位置，提交前检查脱敏。记录通过后再勾选，遇到阻塞写清最后成功的一步。

```text
日期 / Issue / 结果（通过、失败、阻塞、未测）
板型及修订版 / 系统 / IDF / 提交 / 固件版本 / 启动槽
环境（供电、距离、音量、噪声或网络条件）
操作与预期
实测数据（成功次数/总次数、延迟、内存或状态）
最小复现、脱敏错误、回退结果
下一步
```

不要上传设备镜像、原始备份、证书私钥、令牌、扫码材料、个人会话 ID、完整终端记录、录音或对话正文。
