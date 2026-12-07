# 鸡蛋进销台账

单用户中文进销台账，使用 SQLite 和 Python 3.9+ 标准库。Python 必须包含 OpenSSL 的 `hashlib.scrypt` 支持；可运行 `python3 -c 'from hashlib import scrypt'` 检查。一些 macOS 自带的 Python 缺少该功能，请改用带 scrypt 的解释器启动和建号。

## 启动

首次使用先在项目目录运行 `python3 app.py init-user --username admin`，按两次提示输入至少 8 个字符的密码（输入不会回显）。之后可双击 `启动台账.command`，或在使用同一解释器的终端运行：

```sh
python3 app.py
```

用浏览器打开 [本机台账](http://127.0.0.1:8765/)。按 Ctrl+C 停止服务。默认数据库在 `data/ledger.sqlite3`，重启后继续使用同一账本。使用其他数据库或端口，可查看 `python3 app.py --help`。没有网页注册或免密重置入口；再次运行 `init-user` 会重置唯一账号并撤销所有会话。非交互部署可通过机密环境变量 `EGG_ADMIN_PASSWORD` 提供密码，不要在命令行参数、脚本或版本库中写明文密码。

登录默认有效 7 天。工作台可修改密码、下载安全备份或退出登录；改密会登出其他设备。相同 IP 与用户名在 15 分钟内连续输错 5 次，将暂时锁定 15 分钟。

## 上传到 Ubuntu 并启动台账

准备一个能通过 SSH 登录并使用 sudo 的普通账号。以下步骤使用 Ubuntu 的 Python 3.9 或以上版本和 rsync，可在服务器运行 `python3 --version` 和 `rsync --version` 确认。账本保存在 Ubuntu 上，Windows 用户通过浏览器使用。若此前已按旧版说明上传过，请重新上传程序并安装本版服务文件。

**先保护旧库。** 从旧版升级时，在运行新版或 `init-user` 前停掉旧服务，备存整个数据目录（包括可能存在的 SQLite 伴生文件）、旧程序及旧 Caddy 配置。新版首次打开会逐步迁移旧账本，不会重建历史单据。

**在 Mac 上上传。** 将第一行改为自己的 SSH 账号和服务器地址。新服务器若需带入现有数据，执行最后三行传输已校验快照；空库部署和以后更新程序都跳过这三行。迁移切换后不要再往旧账本记账。

```sh
LEDGER_SERVER='用户名@服务器IP'
ssh "$LEDGER_SERVER" 'umask 077 && mkdir -p ~/egg-ledger/data'
rsync -a app.py auth.py db.py ledger.py periods.py reports.py static deploy/egg-ledger.service deploy/egg-ledger.caddy "$LEDGER_SERVER:egg-ledger/"
EXPORT_DIR=$(mktemp -d)
SNAPSHOT=$(python3 app.py backup --db data/ledger.sqlite3 --dir "$EXPORT_DIR" --keep 1) &&
  rsync -av --ignore-existing "$SNAPSHOT" "$LEDGER_SERVER:egg-ledger/data/ledger.sqlite3"
```

**在服务器上启动。** 在 Mac 上运行 `ssh "$LEDGER_SERVER"` 登录，然后执行下面的命令。用户服务会在服务器重启后自动运行。健康检查应返回 `200`。

```sh
cd ~/egg-ledger
/usr/bin/python3 -c 'from hashlib import scrypt'
# 首次部署或需要重置账号时执行；普通程序更新不要重复执行。
/usr/bin/python3 app.py init-user --db data/ledger.sqlite3 --username admin
mkdir -p ~/.config/systemd/user
install -m 644 ~/egg-ledger/egg-ledger.service ~/.config/systemd/user/
sudo loginctl enable-linger "$(id -un)"
systemctl --user daemon-reload
systemctl --user enable egg-ledger.service
systemctl --user restart egg-ledger.service
systemctl --user status egg-ledger.service --no-pager
curl -fsS http://127.0.0.1:18765/api/health  # 200，{"status":"ok"}
```

## 用公网域名给 Windows 用户记账

**1. 配置域名和端口。** 为台账分配一个子域名，例如 `ledger.example.com`，将它的 DNS A 记录指向 Ubuntu 公网 IPv4。若配有 AAAA 记录，也要指向这台服务器可访问的 IPv6。在云安全组和服务器防火墙允许入站 TCP 80、443，台账的 18765 保持仅本机访问。以下步骤使用 Caddy 管理 HTTPS。若服务器的 80、443 已由 Nginx、Apache 或宝塔占用，应在现有网关接入这个子域名，保留原站点。

**2. 在 Ubuntu 配置台账网址。** 以下命令在同一个 Ubuntu 终端执行。把第一行换成实际子域名。

```sh
LEDGER_HOST='ledger.example.com'
printf 'EGG_PUBLIC_ORIGIN=https://%s\n' "$LEDGER_HOST" > ~/egg-ledger/public.env
systemctl --user restart egg-ledger.service
```

**3. 确认应用认证已生效。** 先从服务器本机确认未登录访问 `/api/state` 返回 `401`，再替换旧网关配置；如果仍返回 `200`，先检查运行的程序版本。账号由应用的 `init-user` 命令管理，不再需要 Caddy 用户文件。

**4. 启用 HTTPS。** 按 [Ubuntu 安装步骤](https://caddyserver.com/docs/install#debian-ubuntu-raspbian) 安装 Caddy。模板只做整站反向代理，Caddy 负责证书的签发与续期，应用负责会话。将站点导入现有 Caddy 配置，保留已有站点。[Caddy 自动 HTTPS](https://caddyserver.com/docs/automatic-https)

```sh
sed "s/ledger[.]example[.]com/$LEDGER_HOST/" ~/egg-ledger/egg-ledger.caddy | sudo tee /etc/caddy/egg-ledger.caddy >/dev/null
sudo grep -qxF 'import /etc/caddy/egg-ledger.caddy' /etc/caddy/Caddyfile || printf '\nimport /etc/caddy/egg-ledger.caddy\n' | sudo tee -a /etc/caddy/Caddyfile >/dev/null
sudo -u caddy -H caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy
```

**5. 验证并交给记账人员。** 证书签发后，以下两条命令应分别返回 `401` 和健康状态 `{"status":"ok"}`。Windows 用户用 Edge 或 Chrome 打开 HTTPS 台账网址，在网页登录。迁移后先核对当前库存、一家门店欠款和最近一张单据，再下载一份安全备份。若需回滚，停服后保留新版数据目录，用独立目录恢复升级前的整套冷备、旧程序与旧网关配置；不要混用不同账本的 WAL 文件。

```sh
curl -sS -o /dev/null -w '%{http_code}\n' "https://$LEDGER_HOST/api/state"
curl -fsS "https://$LEDGER_HOST/api/health"
```

## 仅供自己在 Mac 通过 SSH 访问

回到之前设置了 `LEDGER_SERVER` 的 Mac 终端，运行下面的命令并保留此窗口。浏览器访问 [服务器台账](http://127.0.0.1:18765/)。

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18765:127.0.0.1:18765 "$LEDGER_SERVER"
```

服务器账本保存在 `~/egg-ledger/data/ledger.sqlite3`。更新程序后在服务器运行 `systemctl --user restart egg-ledger.service`。查询启动错误可运行 `journalctl --user -u egg-ledger.service -n 50 --no-pager`。

## 在线备份与定时备份

运行中的账本使用 WAL。不要直接复制单个 `ledger.sqlite3`，否则会漏掉已确认但仍在 WAL 中的单据。登录后点击「下载安全备份」，或在服务器运行：

```sh
cd ~/egg-ledger
python3 app.py backup --db data/ledger.sqlite3 --dir ~/ledger-backups --keep 7
```

每次生成一份带 UTC 时间戳的 SQLite 快照，完整性校验成功后才发布，并清理同目录中本账本超出保留数的旧快照。快照未加密，含全部账目、密码验证信息和会话记录；请限制目录访问，不要放在公开下载目录，并另存一份到受保护的异地位置。

要每日备份，可用运行台账的用户执行 `crontab -e`，加入以下一行（服务器本地时间 03:17）：

```cron
17 3 * * * umask 077; /usr/bin/python3 "$HOME/egg-ledger/app.py" backup --db "$HOME/egg-ledger/data/ledger.sqlite3" --dir "$HOME/ledger-backups" --keep 7
```

恢复时先停服并保留原目录，将快照放入新的空数据目录，不要覆盖带旧 `-wal` 或 `-shm` 文件的运行库。恢复的快照可能包含当时有效的会话，重新开放访问前，用 `init-user --db <恢复库路径>` 重置密码并撤销这些会话。

## 第一次使用

1. 在开账页填写启用日、手头鸡蛋的枚数，以及含采购运费的库存总成本或每枚均价。用「新增超市」录入各店结算周期与期初欠款，核对后确认开账。
2. 在「基础资料」维护包装名称、每包枚数和默认包价。包装删除后不再可选，但不会影响历史送货单或退货折算。超市可改名，不改变欠款和结算规则。无业务单据且无期初欠款的超市可删除；已有记录的超市可停用，历史仍可查询，需要补单时先重新启用。月结可填 31，半月结可填 15,31，也可设置从某日开始每隔若干天结算。
3. 采购按每箱 360 枚入库。送货时选门店与包装、填包数和整单运费。每行自动带出默认包价，可改为本单成交包价，不改变目录或其他单据。退货按枚销毁，在「退货退款」登记已退给超市的金额。有原送货单时按该行实际成交包价和退货枚数折算，也可改填实退金额。开账前的退货手填实退金额。实际收到款项时登记收款。
4. 在「经营概览」按门店与期间查看配送后利润，在「门店对账」核对每期欠款、收款和实际退款。退款按实际退款日扣减利润，门店货款仍按原单结算。旧版销毁单可在「退货退款」页面打开原单补录退款日期和金额。库存按入账日查询，销售和收款按业务日查询。已确认单据可在「单据明细」中查看。

## 验证

```sh
python3 -m unittest discover -s tests
node --test tests/test_forms.cjs
```

浏览器验收使用临时数据库和独立的 Chrome 配置目录。需安装 Chrome 和支持 WebSocket 的 Node，Chrome 位于自定义位置时可设置 `CHROME_BIN`。公网配置验收使用 Caddy，可通过 `CADDY_BIN` 指定其位置。
