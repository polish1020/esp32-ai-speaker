# 单设备运维服务

现有 ECS 已安装 speaker-ops，日常使用读[配对与发布](../../docs/REMOTE.md)。无需重复安装。服务器使用 Python 3.10+ 标准库、OpenSSL 3、systemd、Nginx。服务只监听 127.0.0.1:18743。与语音、工具和 DSH 进程独立。

迁移到新服务器时，先在安全通道备份并恢复 /etc/speaker-ops 下的签名密钥和令牌。保留权限，签名私钥 root 0600，设备令牌 root:speaker-ops 0640，目录 root:speaker-ops 2750。身份改变时需要在家中重新 USB 配对。日志数据库位于 /var/lib/speaker-ops，不需要迁移。服务用户无权读取签名私钥。

1. 将本目录的四个部署文件放到受信任主机。审阅后以 root 运行 `sh install.sh`。仅在缺失时生成密钥。检查 `systemctl is-active speaker-ops`。
2. 在现有 TLS 域名 443 的 server 块内加入 `include /etc/nginx/snippets/speaker-ops.conf;`，执行 `nginx -t` 后再 `systemctl reload nginx`。不开放 18743。需要停用时先撤回发布，去掉 include 并检查、重载，再停止本服务。保留凭据以便恢复。
3. HTTPS 只允许设备上报 POST /speaker/ops/v1/report 和取包 GET /speaker/ops/v1/image/摘要。两者都验证运维令牌。设备令牌无法查看日志、发布、确认或得到签名私钥。终端 `python3 -I /opt/speaker-ops/ops.py` 支持 status、logs、publish APP_BIN、confirm BOOT_ID、withdraw、pair。管理员只能发布本人信任的构建，服务端的镜像结构检查不能证明源代码可信。

发布以 P-256 和 SHA-256 签署 ASCII 消息 `box-v2-16m-v1 VERSION SIZE SHA256 EXPIRES`，字段以单个空格分隔，无尾换行。签名和 SPKI 公钥按 DER 十六进制传递。设备先验证清单，流式校验下载摘要及应用描述，最后设置启动分区。NVS 只额外保存配对信息和最近一次写入的版本与摘要。此机制限于远程更新通道，未启用硬件 Secure Boot、Flash/NVS 加密，已授权的 USB 和局域网通道仍是独立的管理入口。固件签名私钥不应复制到代码仓库、服务用户或设备。
