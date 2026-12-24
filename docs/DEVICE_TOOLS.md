# 云端 Harness 调用音箱工具

2026-12-24 已切至微雪 V2 实机。普通 Harness 与[小豆语音](VOICE.md) 都已调用实体音箱，模拟器停用。操作前先用 `get_status` 核对 `target=device` 和 `ok=true`，离线时不要切回模拟器或假报成功。Seeduplex 独立验收。没有工具配对时，工具连接保持关闭。

## 已验证的路径

```text
Harness → MCP stdio → 本机 Unix socket → speaker-bridge
                                             ↑
                     Nginx /speaker/v1 → 本机桥接端口 3082
                                             ↑
                                模拟器或设备主动连接 WSS
```

同一台云主机运行 Harness 和桥接服务。设备不开放公网端口。桥只接收当前目标的凭据，最多接入一个客户端。模拟器经回环地址走实际 TLS、域名证书和 Nginx，不能用它验证家庭网络、域名备案或实体硬件。断线或超时后先查状态再决定是否重试。

常规域名入口使用 443。当前真机从 0.4.45 起复用上海限时语音入口的 38444 端口，仅增加精确的 `/speaker/v1` 路由。工具和语音分别认证。工具配对的 IPv4 必须与有效签名配置中的地址完全一致，并校验固定证书。临时入口截至北京时间 2026-12-25 21:00，不因工具配对延长。未匹配或到期时不可禁用校验。迁回正式域名前先从板上验证证书、WSS 和认证，按下方 USB 工具配对步骤单独更新目标，不改语音、管理凭据或 DSH 会话。

| MCP 工具 | 输入 | 验收 |
|---|---|---|
| `get_status` | 无 | 检查 target、音量、亮度、状态和对话服务 |
| `set_volume` | `value` 整数 0–100 | 0 为静音 |
| `set_brightness` | `value` 整数 5–100 | 最低保留可见亮度 |
| `stop` | 无 | 停止语音并回到 Idle |

工具全名以 `mcp__speaker__` 开头。模型只能传结构化参数。桥按连接会话、请求编号、有效期与工具清单校验并串行下发，设备再次检查参数和会话。以回执为准，超时不能推断未执行。MCP 工具隐藏仅控制模型可见性，具备同一系统账号命令执行权限的程序仍可能访问本机 socket。

## 本地验证

在仓库根目录运行，建议 Node 24 和 Python 3.10+。

```sh
python3 -m unittest discover -s tests -v
cd bridge
npm ci --ignore-scripts
npm test
```

集成测试在本机启动临时进程和模拟器，无需微信、模型密钥或云主机。系统服务上的验收可在普通 Harness 会话发送「先查音箱状态，把音量设置成 27、亮度设置成 48，停止对话，再核对结果」。检查工具轨迹中的目标和读回值。

## 已有服务器的操作

本项目的安装脚本针对已有的 Linux 部署。要求 systemd、Nginx、OpenSSL、Python 3 和 PyYAML，已有 `dsh-speaker` 用户、Web 及 headless 两个配置，Node 在 `/opt/dsh-speaker/node/bin`，DSH 在 `/opt/dsh-speaker/stable`。Nginx 站点文件 `/etc/nginx/sites-available/dsh-speaker` 应包含对应 server_name 和独立的 listen 443 ssl 行。安装前备份该文件和两个 profile 的 cordis.patch.yml。已有服务调试无需重新安装。

将 bridge 目录内容复制到 root 管理的 /opt/speaker-bridge，不复制 node_modules。在服务器用管理员身份执行，域名换成实际 HTTPS 主机名。

```sh
cd /opt/speaker-bridge
export PATH=/opt/dsh-speaker/node/bin:$PATH
npm ci --omit=dev --ignore-scripts
sh deploy/install.sh speaker.example.org
runuser -u dsh-speaker -- python3 -I deploy/register.py
systemctl is-active speaker-bridge speaker-simulator
```

首次安装默认使用模拟器。配置变更后检查新的 DSH 会话是否加载工具，未加载时在空闲期重启 dsh-speaker。可独立检查设备链路。

```sh
curl --unix-socket /run/speaker-bridge/tools.sock -d '{"name":"get_status","arguments":{}}' http://localhost/
```

## 从家庭网络检查入口

在将来连接音箱的同一 Wi-Fi 下运行下面的命令。替换示例主机名。Windows PowerShell 请把 `curl` 写成 `curl.exe`。示例中的 WebSocket 握手字段取自 RFC 6455，不含设备身份。不要附加登录 Cookie 或 Authorization。

```sh
curl --http1.1 --max-time 8 -i "https://speaker.example.org/speaker/v1" -H "Connection: Upgrade" -H "Upgrade: websocket" -H "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==" -H "Sec-WebSocket-Version: 13"
```

- 预期收到 HTTP 401。桥拒绝无凭据连接。仅凭 401 无法确认合法设备能连接，仍需在 #7 验证实际回执。
- 404 时检查精确路径、HTTP/1.1、升级头和 Nginx 站点。普通浏览器地址栏访问无法测试 WebSocket 升级。
- 503、连接超时或 TLS 错误时先比较不同网络、DNS、证书和代理。记录状态码，勿贴出 Cookie 或完整请求头。不要禁用 TLS 校验或公开内部端口。
- 本次服务器回环经 Nginx 返回 401，外部开发环境返回 503。家庭网络结果见 [#4](https://github.com/polish1020/esp32-ai-speaker/issues/4)。

## 真机切换

1. 按 [操作手册](OPERATIONS.md) 完成 V2 验机、备份、刷机、配网和校时。确认家庭网络能访问服务域名并通过 TLS 校验。
2. 关闭串口监视器，在电脑执行 `python tools/speaker.py pair PORT --host speaker.example.org`。按隐藏提示输入服务器 `/etc/speaker-bridge/device.key` 的 64 位十六进制内容。仅通过自己的安全管理通道取得，不放在聊天、命令行参数或 Git 中。模拟器用独立密钥。
3. 在服务器以管理员身份切换目标。切换前设备可能被拒绝，会自动重连。

```sh
systemctl disable --now speaker-simulator
echo SPEAKER_TARGET=device > /etc/speaker-bridge/target
systemctl restart speaker-bridge
```

4. 读回 `target=device` 后先低音量测试。断网应报告离线。重连验证音量、亮度、停止和重启持久化。设备端以 `python tools/speaker.py pair PORT --clear` 解除配对。若需恢复模拟器，改回 `SPEAKER_TARGET=simulator`，重启 speaker-bridge 并执行 `systemctl enable --now speaker-simulator`。

## 微信与音箱调试分开

已使用 [@xmanrui/dsh-im](https://github.com/xmanrui/dsh-im) 接入个人微信。当前微信绑定到[大肥鱼](https://github.com/mochi-fish/dsh-fish)主会话，待验证项见 [#13](https://github.com/polish1020/esp32-ai-speaker/issues/13)。请使用普通、已授权的 Harness 会话调试音箱。

仓库内的 `weixin.py`、`wx_agent.py`、`workspace.mjs` 以及配套的微信部署文件仅保留作历史参考。自建服务、绑定和专属会话已经从服务器清理。日常部署不要运行 `install-weixin.sh`、`pair.sh` 或 `register.py --workspace`。不要让两个客户端轮询同一微信账号。新插件的权限和工具可见性需单独核对。
