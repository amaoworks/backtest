#!/bin/sh
set -eu

OPEND_DIR="/opt/FutuOpenD"
DATA_DIR="/home/futu/.com.futunn.FutuOpenD"
VER="${FUTU_OPEND_VER:-10.9.6908}"
API_PORT="${FUTU_API_PORT:-11111}"
TELNET_PORT="${FUTU_TELNET_PORT:-22222}"
LANG_CODE="${FUTU_LANG:-chs}"
LOG_LEVEL="${FUTU_LOG_LEVEL:-info}"
AUTO_HOLD="${FUTU_AUTO_HOLD_QUOTE_RIGHT:-1}"

if [ -z "${FUTU_ACCOUNT_ID:-}" ] || [ -z "${FUTU_ACCOUNT_PWD_MD5:-}" ]; then
  echo "ERROR: 请在 .env 中设置 FUTU_ACCOUNT_ID 和 FUTU_ACCOUNT_PWD_MD5 后再启动 opend。" >&2
  exit 1
fi

mkdir -p "$OPEND_DIR" "$DATA_DIR"

installed_ver=""
if [ -f "$OPEND_DIR/.version" ]; then
  installed_ver="$(cat "$OPEND_DIR/.version")"
fi

if [ ! -x "$OPEND_DIR/FutuOpenD" ] || [ "$installed_ver" != "$VER" ]; then
  archive_name="Futu_OpenD_${VER}_Ubuntu18.04"
  url="${FUTU_OPEND_URL:-https://softwaredownload.futunn.com/${archive_name}.tar.gz}"
  tmp_dir="$(mktemp -d)"
  trap 'rm -rf "$tmp_dir"' EXIT

  echo "Downloading FutuOpenD ${VER} from ${url} ..."
  curl -fSL "$url" -o "$tmp_dir/opend.tar.gz"

  echo "Extracting FutuOpenD CLI ${VER} ..."
  rm -rf "${OPEND_DIR:?}"/* "${OPEND_DIR:?}"/.version
  tar -xzf "$tmp_dir/opend.tar.gz" \
    -C "$OPEND_DIR" \
    --strip-components=2 \
    "${archive_name}/${archive_name}"
  chmod +x "$OPEND_DIR/FutuOpenD"
  printf '%s\n' "$VER" > "$OPEND_DIR/.version"

  rm -rf "$tmp_dir"
  trap - EXIT
fi

xml_escape() {
  printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'
}

cfg_file="/tmp/FutuOpenD.xml"
cat > "$cfg_file" <<EOF
<futu_opend>
  <ip>0.0.0.0</ip>
  <api_port>$(xml_escape "$API_PORT")</api_port>
  <login_account>$(xml_escape "$FUTU_ACCOUNT_ID")</login_account>
  <login_pwd_md5>$(xml_escape "$FUTU_ACCOUNT_PWD_MD5")</login_pwd_md5>
  <lang>$(xml_escape "$LANG_CODE")</lang>
  <log_level>$(xml_escape "$LOG_LEVEL")</log_level>
  <push_proto_type>0</push_proto_type>
  <telnet_ip>0.0.0.0</telnet_ip>
  <telnet_port>$(xml_escape "$TELNET_PORT")</telnet_port>
  <price_reminder_push>0</price_reminder_push>
  <auto_hold_quote_right>$(xml_escape "$AUTO_HOLD")</auto_hold_quote_right>
  <future_trade_api_time_zone>UTC+8</future_trade_api_time_zone>
  <pdt_protection>1</pdt_protection>
  <dtcall_confirmation>1</dtcall_confirmation>
</futu_opend>
EOF

chown -R futu:futu "$OPEND_DIR" "$DATA_DIR"
chown futu:futu "$cfg_file"
chmod 600 "$cfg_file"

cd "$OPEND_DIR"

exec runuser -u futu -- env HOME="/home/futu" LD_LIBRARY_PATH="$OPEND_DIR" \
  "$OPEND_DIR/FutuOpenD" -cfg_file="$cfg_file" -console=0 "$@"
