#!/bin/sh

PATH="/usr/sbin:/usr/bin:/sbin:/bin"
configpath=$(uci get AdGuardHome.AdGuardHome.configpath) || configpath=
if [ -z "$configpath" ]; then
	# 开机早期 uci 配置可能还没就绪，最多等 20 秒；不要用空路径
	# 进入下面的 [ -f "" ] 死循环。
	i=0
	while [ "$i" -lt 10 ]; do
		sleep 2
		configpath=$(uci get AdGuardHome.AdGuardHome.configpath) || configpath=
		[ -n "$configpath" ] && break
		i=$((i + 1))
	done
fi
[ -n "$configpath" ] || exit 1

# 只允许一个 watchconfig 循环。用 mkdir 做原子锁（BusyBox 环境不一定有
# flock），带 PID 检查避免进程被 kill -9 后留下永久锁。
LOCK="/var/lock/adguardhome-watchconfig.lock"
if ! mkdir -p /var/lock 2>/dev/null; then
	LOCK="/tmp/adguardhome-watchconfig.lock"
fi
if ! mkdir "$LOCK" 2>/dev/null; then
	if [ -f "$LOCK/pid" ] && kill -0 "$(cat "$LOCK/pid" 2>/dev/null)" 2>/dev/null; then
		exit 0
	fi
	rm -rf "$LOCK"
	mkdir "$LOCK" 2>/dev/null || exit 0
fi
echo $$ > "$LOCK/pid"
trap 'rm -rf "$LOCK"' EXIT INT TERM

while :
do
	sleep 10
	if [ -f "$configpath" ]; then
		/etc/init.d/AdGuardHome do_redirect 1
		break
	fi
done
exit 0