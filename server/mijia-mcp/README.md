# 小豆工作区的米家 MCP

现有服务器已接入 [mijiaAPI 5.0.0](https://pypi.org/project/mijiaAPI/5.0.0/) 并完成原生扫码授权。沿用服务器时只做检查。小米账号、凭据和家庭资料均留在原机，换开发电脑无需再登录。微雪固件只配小豆语音令牌。

## 调用路径与范围

1. [workspace.mjs](workspace.mjs) 枚举已有 Agent 并监听 `agent/created`。仅当会话 cwd 与解析后的 `DSH_BRIDGE_WORKSPACE` 完全相等才加载，默认 `$HOME/xiaodou`。同目录其他会话也能用，子目录不匹配。工具由 DSH 的 `@deepseek-ai/dsh-mcp-client` 注册到 Agent。这个范围与只绑定到一个会话的 Thinking 选项不同。
2. [stdio.mjs](stdio.mjs) 把标准输入输出接入 `/run/mijia-mcp.sock`。systemd 通过 [socket](mijia-mcp.socket) 按连接启动[独立进程](mijia-mcp@.service)。接口只在主机本地，权限为 `root:dsh-speaker 0660`。工作区筛选仅控制工具挂载，同一系统用户仍可访问 socket。
3. [server.py](server.py) 以 `mijia-mcp` 用户调用上游，家庭、设备与场景列表仅返回选定字段。其他结果仍可能含私有信息。不要将原始输出贴进 Issue。授权文件不下发给音箱，回答中可能包含用户询问的房间名和状态。
4. [workspace-guide.md](workspace-guide.md) 是工作区提示词中的米家段落。仅合并到小豆工作区 `AGENTS.md`，保留现有其他段落，不覆盖记忆或全局设置。

| DSH 工具前缀 `mcp__mijia__` | 用途 |
|---|---|
| `list_homes`、`list_devices`、`list_scenes` | 查家庭、房间、设备、场景 |
| `get_device_spec`、`get_device_properties`、`get_statistics` | 按设备返回的 `spec_type` 查规格、读状态或统计 |
| `set_device_property`、`run_device_action`、`run_scene` | 控制真实家电或执行场景。目标不明确先问，超时后先查状态，避免重复执行 |

## 接手先做只读检查

在服务器检查以下单元和权限。没有活跃连接时没有 `mijia-mcp@…` 实例是正常现象。

```sh
systemctl is-active dsh-speaker mijia-mcp.socket
stat -c '%U:%G %a %n' /run/mijia-mcp.sock /var/lib/mijia-mcp/native.json
runuser -u mijia-mcp -- test -r /var/lib/mijia-mcp/native.json
```

- 在小豆工作区问“只查询，不要操作，家里有哪些灯在线？”核对工具轨迹，再选一盏问开关状态。若名称不明，补充房间。按实际规格选属性，不能假设每台都叫 `on`。再从[语音实验室](../../docs/VOICE_LAB.md)复测，最后验证微雪 DSH。直连 Seeduplex 没有这组工具。
- 没工具先检查会话 cwd、Web profile、Node 模块路径和插件加载。连接失败检查 socket、组和 systemd 实例。认证异常先核对服务器时间、网络、文件权限，再判断是否需要扫码。工具启动超时 20 秒，调用超时 30 秒。日志只记录脱敏错误、阶段和时间。
- 上次授权核验可读到 1 个家庭、9 台设备，在线数会变化。另一次语音回归完成了实际属性读取。真实控制需明确目标和授权后，才用可恢复的低风险设备测试并读回。音箱自身的[工具模拟器](../../docs/DEVICE_TOOLS.md)不拦截米家调用。

## 仅迁移或重建服务器时

在现有 [DSH 服务](../README.md) 的 Linux 主机上，核对 `workspace.mjs` 中的绝对路径和 DSH 版本。以下命令用于**全新目录**，以 root 从仓库根用 Bash 运行。先确认 Python 3.14 可用。`requirements.lock` 是已部署环境的版本快照，未锁定包哈希，迁移时从可信源安装并核对依赖。

```sh
id mijia-mcp >/dev/null 2>&1 || useradd --system --home-dir /var/lib/mijia-mcp --no-create-home --shell /usr/sbin/nologin mijia-mcp
install -d -m700 -o mijia-mcp -g mijia-mcp /var/lib/mijia-mcp
python3.14 -m venv /opt/mijia-mcp
/opt/mijia-mcp/bin/python -m pip install -r server/mijia-mcp/requirements.lock
/opt/mijia-mcp/bin/python -m pip check
install -m644 server/mijia-mcp/{server.py,authorize.py,stdio.mjs,workspace.mjs} /opt/mijia-mcp/
install -m644 server/mijia-mcp/{mijia-mcp.socket,mijia-mcp@.service} /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now mijia-mcp.socket
```

1. 私下恢复原生授权文件，所有者 `mijia-mcp:mijia-mcp`，权限 0600。无现有凭据时才在受保护终端执行 `runuser -u mijia-mcp -- sh -c 'umask 077 && cd /var/lib/mijia-mcp && exec /opt/mijia-mcp/bin/mijiaAPI login -p /var/lib/mijia-mcp/native.json'` 并由本人扫码。不要把授权链接或截图传入 Git。
2. 备份 `/var/lib/dsh-speaker/.dsh/profiles/web/cordis.patch.yml`，将 [Cordis 片段](cordis.patch.yml) 合并一次，保留其他插件和模型设置。按上方说明合并工作区提示词。无在途对话时重启 `dsh-speaker`，复查网页、语音及米家工具。
3. 如需回退，仅移除对应 `xiaodou-mijia` 条目及提示词段落，空闲时重启 DSH，确认无客户端后停用 `mijia-mcp.socket`。保留私有授权文件，不影响微雪的 `box-voice.socket`。

### 授权生命周期

- 优先使用 `/var/lib/mijia-mcp/native.json`。原生扫码保存可续期材料，由上游负责刷新。登录时写入的约 30 天过期时间不保证长期免扫码，实际跨期自动续期尚待观察。失效或被撤销可能需要重新授权。不要按 24 小时定时登录。
- `auth.json` 仅兼容旧 XiaomiIO 授权。已有原生文件验证失败时不会自动切回旧账号。[authorize.py](authorize.py) 专用于**已有旧文件且无原生文件**的一次性迁移。由专用用户执行，私下扫描临时 `pair.png`，查看 `pair.status` 是否为 success。脚本检查同一账号、可续期字段、家庭和设备后才原子写入。二维码和配对地址用完即清除。
- 已运行的实例缓存 API 对象。手工更换原生凭据后，在空闲时重新建立 MCP 连接并只读复核。不要为刷新米家授权启用 LX06。

## 离线回归

```sh
python3 -m unittest discover -s server/mijia-mcp -v
node --test server/mijia-mcp/workspace.test.mjs
node --check server/mijia-mcp/stdio.mjs
```

测试使用 Node 24 和 Python 标准库，覆盖工作区挂载与卸载、工具范围、列表字段、规格校验、旧授权切换、登录失败和写入超时。它们不会登录米家或操作设备。
