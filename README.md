# openwrt-adguardhome

AdGuard Home 的内核包与 LuCI 面板，供 ImmortalWrt / OpenWrt 构建时以 feed 方式引用。

## 包含

| 包 | 版本 | 说明 |
|---|---|---|
| `adguardhome` | 1.0.0 | 内核。裁剪版：只装二进制与 `/etc/sysctl.d/50-adguardhome.conf`，不装 init/config/conffiles，服务统一由面板的 init 管，避免两套抢 53 端口 |
| `luci-app-adguardhome-tk` | 2.8.0 | 面板。含 init、nft 劫持模板、ucode 后端、前端页面，自带 84 项回归测试 |

两者是一套：只装面板没内核起不来，只装内核没有服务脚本和界面。

## 用法

构建仓 `feeds.conf` 加一行：

```
src-git adguardhome https://github.com/luanmuc/openwrt-adguardhome.git
```

然后 `./scripts/feeds update adguardhome && ./scripts/feeds install -a -p adguardhome`。

注意包名 `adguardhome` 与官方 `packages` feed 的 `net/adguardhome` 同名。本仓这份是裁剪版、路径按 immortalwrt 对齐，两者只能留一个。

## 关键默认值

| 配置项 | 默认值 | 原因 |
|---|---|---|
| `enabled` | `0` | `/etc/AdGuardHome.yaml` 不存在时启用会落到首次启动向导，不如让用户自己点 |
| `redirect` | `dnsmasq-upstream` | dnsmasq 继续听 53，AdGuardHome 用 3053 做上游，`.lan` 与 DHCP 主机名不丢 |
| `workdir` | `/tmp/AdGuardHome` | 统计库写内存盘，不磨损 flash |
| `binpath` | `/usr/bin/AdGuardHome` | 与 `immortalwrt/packages` 的 `net/adguardhome` 对齐（`GoBinPackage` 装单文件） |
| `wan_ifname` | `eth0` | nft 劫持时排除 WAN 入站 |

要开箱即用，还需补 `/etc/AdGuardHome.yaml`（`dns.port` 必须是 3053）、
`uci set AdGuardHome.AdGuardHome.enabled='1'`、`/etc/init.d/AdGuardHome enable`。
不能依赖包 postinst —— 它第一行是 `[ -n "$IPKG_INSTROOT" ] && exit 0`，编进固件时直接跳过。

## 可选功能

两项默认关闭，由 `/etc/crontabs/root` 里带 `luci-app-adguardhome:` 标记的行调度：

- **定时备份**：`backup_enabled=1`、`backup_interval`（天），每 N 天 04:00 备份核心与配置；
  服务本身没启用时不登记该定时（没有运行中的核心可备份）
- **过滤规则订阅刷新**：`filter_sync=1` + `list filter_url`，每天 04:30 重写 yaml 的 `filters:` 段；
  只托管列表里的地址，界面手加的条目原样保留（`filters: []` 空列表、非 2 空格缩进都能正确合并）

接口粒度劫持：`list lan_ifname` 填 `br-lan` 后，只有该接口的 53 被劫持，
guest / IoT 等 zone 走原上游。

## 测试

```
cd luci-app-adguardhome-tk
bash scripts/test.sh unit
```

共 84 项（上游用例 + 本仓新增回归）。依赖 `node` 22+、`python3`、`busybox`、`hexdump`。

## 本地改动

两个包的 `SOURCE` 里 `note:` 段记录了相对上游的改动点。
同步上游后需按 note 重新套用：内核是 Makefile 裁剪，面板是路径对齐、keep.d 回退、
内核缺失返回失败、workdir 兜底、接口粒度劫持、cron 维护、规则合并刷新。
