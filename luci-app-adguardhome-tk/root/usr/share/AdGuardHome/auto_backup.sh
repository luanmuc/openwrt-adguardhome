#!/bin/sh
# 定时备份：内容与 LuCI 里“备份核心和配置”一致，走 update_core.sh 的快照体系。
# 由 /etc/crontabs/root 中带 luci-app-adguardhome:auto-backup 标记的行触发。

[ "$(uci -q get AdGuardHome.AdGuardHome.backup_enabled)" = "1" ] || exit 0
# 服务关着时没有可备份的运行核心，跳过以免每天刷一条失败日志
[ "$(uci -q get AdGuardHome.AdGuardHome.enabled)" = "1" ] || exit 0
[ -x /usr/share/AdGuardHome/update_core.sh ] || exit 1

/usr/share/AdGuardHome/update_core.sh backup
