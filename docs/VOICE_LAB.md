# 小豆语音实验室

在已经登录 DSH 的浏览器里访问同一站点的 `/speaker/lab/`。推荐用新版 Chrome 或 Safari。只需要 HTTPS、麦克风和扬声器。先不连接微雪设备，模拟页和硬件共用一个语音连接名额。LiveShare 访客无法使用这个入口。

## 体验顺序

1. 点「开启麦克风」并允许录音，等页面显示「等待唤醒」。单独喊「小豆」会将这声招呼送进 DSH，语音播报小豆的回答，可以直接插话。连着说「小豆，讲一个太空探险的故事」时，只提交问题，不额外问候。点击光球或在设置里选择直接对话会静默进入聆听。
2. 播报中直接说「等一下，主角换成一只小猫」。浏览器收到 ASR 开始事件后立即停止所有已排队的音频，保留同一小豆会话并继续听。对照字幕和运行日志检查旧回答是否混入下一轮。已经显示的文字可能多于实际播出的部分。
3. 说「停一下」或点击「打断」只停止当前回复。说「小豆再见」「结束对话」或点结束会关闭麦克风和网络连接。切到后台也会停止采音。只切断语音和转发不能撤回 DSH 已执行的操作。
4. 试一次超过 45 秒的故事。播放完成后才开始计 45 秒等待，独立的服务连接上限为 30 分钟。等待唤醒也有 45 秒超时。
5. 「设置」可调整音量。团子、Vivi、玲玲姐姐三种音色在连接前选择。仅测试 DSH 模式，不模拟 Seeduplex 切换、屏幕亮度或实体按键。

## 数据和延迟

- 点击前不采集。开启后，包括等待唤醒期间，音频通过同源 WSS 发送到服务器，由豆包 ASR 识别，消耗语音套餐。网页识别文字前缀来模拟唤醒，只有唤醒后的问题才进入 DSH。真机的 ESP-SR 离线唤醒需要另外验收。
- **使用真实小豆会话**，会保留 DSH 对话历史、记忆和工具权限。不要和家里的小爱同时向小豆提问。清空页面只影响当前标签页，模拟器不另外存录音。日志只展示状态和耗时。
- 采集为 Web Audio 单声道，通过 AudioWorklet 变采样到 16 kHz、PCM16、20 ms 一帧。播报按 24 kHz PCM 排到 AudioContext 时钟，等最后一个缓冲的 ended 才进入空闲。首音延迟从识别定稿到浏览器首次排定播放，包括进度语音，不含收音断句和硬件输出延迟。运行日志额外记录识别、回复文本、首包和播放结束。
- 先用耳机排除回声，再测试外放。浏览器的回声消除、网络和扬声器延迟只反映当前手机或电脑，不能代替真机的双麦、AEC 和远场测试。不要靠文字相似度过滤插话。

## 部署和验收

1. 先按 [语音网关说明](VOICE.md) 安装原服务。将 bridge 下的 voice*.mjs、lab/ 和 deploy/ 同步至 /opt/speaker-bridge，保持原有密钥不变。安装脚本要求 Nginx HTTPS 站点为 dsh-speaker，DSH 仅监听本机 3080，且未登录 GET / 返回 401、已登录返回 200。先核对这个条件并备份站点和语音网关。
2. 在服务器执行 `cd /opt/speaker-bridge && sh deploy/install-lab.sh YOUR_DSH_HOST`，参数仅为主机名。脚本重启 speaker-voice 并 reload Nginx。访问页面静态文件不需要凭据，启动时校验登录。WebSocket /speaker/lab/live 校验 Host、Origin 和通过 DSH 验证的 Cookie，不接受查询参数、设备令牌或直接提交文本。正式设备继续走 /speaker/voice/v1。
3. 本地运行 `cd bridge && npm ci && npm test`。上线后先确认未登录的 WebSocket 握手返回 401，再测试正常登录。可以在受信服务器上用 Node 24 运行 `node voice-lab-probe.mjs https://YOUR_DSH_HOST /path/to/private-cookie-map.json /etc/speaker-bridge/voice-speech.key`。第二个参数是受保护的 Cookie 名值 JSON 文件，禁止提交。该脚本实际消耗套餐并向小豆发送两条语音，先让它讲故事，再中途问三加五。只输出状态、时长和字节数。
4. 停用时移除 dsh-speaker 站点中的 speaker-lab.conf 引用和 speaker-voice.service.d/browser.conf，检查 nginx -t，执行 systemctl daemon-reload、重启 speaker-voice 并 reload nginx。保留 voice-lab.mjs 供网关导入，未设 SPEAKER_LAB_ORIGIN 时网页语音入口默认关闭。
