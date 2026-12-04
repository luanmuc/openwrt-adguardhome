#!/bin/sh
# 按 uci 里的 list filter_url 刷新 AdGuardHome.yaml 的 filters 段。
# 语义是“合并”而不是“覆盖”：
#   - uci 列表里的地址归本脚本托管，按列表顺序重建，id 从 1 开始
#   - yaml 里不在列表中的条目（界面手加的）原样保留，enabled 状态不动，id 顺延
# 默认关闭：uci set AdGuardHome.AdGuardHome.filter_sync=1 之后由 cron 每天执行。

[ "$(uci -q get AdGuardHome.AdGuardHome.filter_sync)" = "1" ] || exit 0

workdir="$(uci -q get AdGuardHome.AdGuardHome.workdir)"
workdir="${workdir:-/tmp/AdGuardHome}"
configpath="$(uci -q get AdGuardHome.AdGuardHome.configpath)"
configpath="${configpath:-/etc/AdGuardHome.yaml}"
case "$configpath" in
    /*) ;;
    *) configpath="$workdir/$configpath" ;;
esac

[ -s "$configpath" ] || { logger -t AdGuardHome "filter sync: no config at $configpath"; exit 1; }
grep -q '^filters:' "$configpath" || { logger -t AdGuardHome "filter sync: no filters block in $configpath"; exit 1; }

tmpf="$(mktemp /tmp/agh_filters.XXXXXX)" || exit 1
uchf="$(mktemp /tmp/agh_uci.XXXXXX)" || { rm -f "$tmpf"; exit 1; }
managed="$(mktemp /tmp/agh_managed.XXXXXX)" || { rm -f "$tmpf" "$uchf"; exit 1; }
murls="$(mktemp /tmp/agh_murls.XXXXXX)" || { rm -f "$tmpf" "$uchf" "$managed"; exit 1; }
existing="$(mktemp /tmp/agh_existing.XXXXXX)" || { rm -f "$tmpf" "$uchf" "$managed" "$murls"; exit 1; }
newf="$(mktemp "$(dirname "$configpath")/.AdGuardHome.XXXXXX")" || {
    rm -f "$tmpf" "$uchf" "$managed" "$murls" "$existing"; exit 1
}

cleanup() {
    rm -f "$tmpf" "$uchf" "$managed" "$murls" "$existing"
}
trap cleanup EXIT

TAB="$(printf '\t')"

count=0
managed_count=0

esc() {
    printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'
}

strip_quotes() {
    local v="$1"
    v="${v#\"}"; v="${v%\"}"
    v="${v#\'}"; v="${v%\'}"
    printf '%s' "$v"
}

append_entry() {
    local en="$1" url="$2" name="$3"
    [ -n "$en" ] || en=true
    count=$((count + 1))
    printf '  - enabled: %s\n    url: "%s"\n' "$en" "$url" >> "$tmpf"
    [ -n "$name" ] && printf '    name: "%s"\n' "$name" >> "$tmpf"
    printf '    id: %s\n' "$count" >> "$tmpf"
}

# 1. 收集托管列表（地址|显示名，省略显示名时取域名）
uci -q show AdGuardHome.AdGuardHome.filter_url > "$uchf" 2>/dev/null
while IFS= read -r line; do
    case "$line" in
        *=*)
            v="${line#*=}"
            v="${v#\'}"
            v="${v%\'}"
            [ -n "$v" ] || continue
            url="${v%%|*}"
            name="${v#*|}"
            [ "$name" = "$v" ] && name="$(printf '%s' "$url" | awk -F/ '{print $3}')"
            printf '%s%s%s\n' "$url" "$TAB" "$name" >> "$managed"
            printf '%s\n' "$url" >> "$murls"
            ;;
    esac
done < "$uchf"

if [ ! -s "$managed" ]; then
    logger -t AdGuardHome "filter sync: filter_url is empty, keeping current filters"
    exit 1
fi

while IFS="$TAB" read -r url name; do
    [ -n "$url" ] || continue
    append_entry true "$(esc "$url")" "$(esc "$name")"
    managed_count=$((managed_count + 1))
done < "$managed"

# 2. 取出 yaml 里现有的过滤器条目
awk '
/^filters:[[:space:]]*$/ { inf = 1; next }
inf && /^[a-zA-Z_]/ { inf = 0 }
inf {
    if ($0 ~ /^[[:space:]]*-[[:space:]]*enabled:/) {
        if (u != "") { print e "\t" u "\t" n; u = ""; n = "" }
        e = $0
        sub(/^[[:space:]]*-[[:space:]]*enabled:[[:space:]]*/, "", e)
        next
    }
    if ($0 ~ /^[[:space:]]*url:/) { u = $0; sub(/^[[:space:]]*url:[[:space:]]*/, "", u); next }
    if ($0 ~ /^[[:space:]]*name:/) { n = $0; sub(/^[[:space:]]*name:[[:space:]]*/, "", n); next }
}
END { if (u != "") print e "\t" u "\t" n }
' "$configpath" > "$existing"

# 3. 只保留不属于托管列表的条目，避免定时任务把界面手加的规则删掉
kept=0
while IFS="$TAB" read -r en url name; do
    url="$(strip_quotes "$url")"
    name="$(strip_quotes "$name")"
    [ -n "$url" ] || continue
    grep -qxF "$url" "$murls" && continue
    append_entry "$en" "$(esc "$url")" "$(esc "$name")"
    kept=$((kept + 1))
done < "$existing"

if [ "$count" -eq 0 ]; then
    logger -t AdGuardHome "filter sync: nothing to write, keeping current filters"
    rm -f "$newf"
    exit 1
fi

# 4. 只替换顶层 filters: 段，其余内容（用户规则、白名单、上游设置）原样保留
awk -v urls="$tmpf" '
BEGIN { skip = 0; done = 0 }
skip {
    if ($0 ~ /^[a-zA-Z_]/) { skip = 0 } else { next }
}
!skip && !done && $0 ~ /^filters:[[:space:]]*(\[[[:space:]]*\])?[[:space:]]*$/ {
    print "filters:"
    while ((getline line < urls) > 0) print line
    close(urls)
    skip = 1; done = 1
    next
}
{ print }
' "$configpath" > "$newf" || { rm -f "$newf"; exit 1; }

if [ ! -s "$newf" ]; then
    logger -t AdGuardHome "filter sync: generated config is empty, aborted"
    rm -f "$newf"
    exit 1
fi

bak="${configpath}.bak.$(date +%Y%m%d-%H%M%S)"
cp -p "$configpath" "$bak" || { rm -f "$newf"; exit 1; }
mv -f "$newf" "$configpath" || { rm -f "$newf" "$bak"; exit 1; }
chmod 600 "$configpath"

# 只保留最近 5 份轮换备份
ls -1t "${configpath}".bak.* 2>/dev/null | tail -n +6 | while IFS= read -r old; do
    rm -f "$old"
done

/etc/init.d/AdGuardHome restart >/dev/null 2>&1
logger -t AdGuardHome "filter sync: $managed_count managed, $kept kept from config"
