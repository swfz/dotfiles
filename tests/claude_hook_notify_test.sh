#!/bin/bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
TARGET="${REPO_DIR}/bin/claude-hook-notify"
TMP_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMP_ROOT"' EXIT

# 実際の通知・tmux 操作をしないよう、notify と tmux をスタブにする。
# notify は引数と stdin を、tmux は引数を、呼び出しの区切り(---)付きでログに書く
STUB_BIN="${TMP_ROOT}/bin"
mkdir -p "$STUB_BIN"
cat >"${STUB_BIN}/notify" <<'STUB'
#!/bin/bash
{
  printf '%s\n' "$@"
  echo "stdin: $(cat)"
  echo ---
} >>"$NOTIFY_LOG"
STUB
# display-message -p '#{pane_id}' にはテストごとに決めたアクティブペイン ID(ACTIVE_PANE)を返す
cat >"${STUB_BIN}/tmux" <<'STUB'
#!/bin/bash
{
  printf '%s\n' "$@"
  echo ---
} >>"$TMUX_LOG"
if [ "$1" = "display-message" ]; then
  echo "$ACTIVE_PANE"
fi
STUB
chmod +x "${STUB_BIN}/notify" "${STUB_BIN}/tmux"

# ~/dotfiles/bin/tmux-window-name を呼ぶので、HOME を一時ディレクトリにして固定文字列を返すスタブを置く
FAKE_HOME="${TMP_ROOT}/home"
mkdir -p "${FAKE_HOME}/dotfiles/bin"
cat >"${FAKE_HOME}/dotfiles/bin/tmux-window-name" <<'STUB'
#!/bin/bash
echo "stub-window $2"
STUB
chmod +x "${FAKE_HOME}/dotfiles/bin/tmux-window-name"

export NOTIFY_LOG="${TMP_ROOT}/notify.log"
export TMUX_LOG="${TMP_ROOT}/tmux.log"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

INPUT='{"message":"Claude is waiting for your input"}'

# TMUX の有無は呼び出し側で決める(実行環境が tmux の中でも結果が変わらないよう既定では外す)。
# printf '\a' >/dev/tty は端末が無い環境でエラーを出すので stderr は捨てる
run_hook() {
  rm -f "$NOTIFY_LOG" "$TMUX_LOG"
  printf '%s' "$INPUT" | env -u TMUX -u TMUX_PANE HOME="$FAKE_HOME" PATH="${STUB_BIN}:${PATH}" "$@" 2>/dev/null
}

# --- TMUX なし: notify にタイトルと .message の本文が渡り、tmux は呼ばない ---
run_hook bash "$TARGET" '🔔' 'ClaudeCode' 'fg=colour226,bold' '#393d45'
[ "$(cat "$NOTIFY_LOG")" = $'ClaudeCode\nstdin: Claude is waiting for your input\n---' ] || fail "TMUX なしの notify の引数が違う: $(cat "$NOTIFY_LOG")"
[ ! -e "$TMUX_LOG" ] || fail "TMUX 未設定なのに tmux が呼ばれた: $(cat "$TMUX_LOG")"

# --- TMUX はあるが TMUX_PANE が無い: tmux は呼ばない ---
run_hook TMUX=/tmp/tmux-stub,1,0 bash "$TARGET" '🔔' 'ClaudeCode' 'fg=colour226,bold' '#393d45'
[ -e "$NOTIFY_LOG" ] || fail "TMUX_PANE なしで notify が呼ばれない"
[ ! -e "$TMUX_LOG" ] || fail "TMUX_PANE 未設定なのに tmux が呼ばれた: $(cat "$TMUX_LOG")"

# --- tmux の中・アクティブペインが別: window 名・枠線・背景を設定し、run-shell は呼ばない ---
expected_inactive=$'rename-window\n-t\n%7\nstub-window 🔔\n---\nset-option\n-p\n-t\n%7\npane-border-style\nfg=colour226,bold\n---\nset-option\n-p\n-t\n%7\nwindow-style\nbg=#393d45\n---\ndisplay-message\n-p\n#{pane_id}\n---'
ACTIVE_PANE=%1 run_hook TMUX=/tmp/tmux-stub,1,0 TMUX_PANE=%7 bash "$TARGET" '🔔' 'ClaudeCode' 'fg=colour226,bold' '#393d45'
[ "$(cat "$TMUX_LOG")" = "$expected_inactive" ] || fail "非アクティブペインの tmux の引数が違う: $(cat "$TMUX_LOG")"
[ "$(cat "$NOTIFY_LOG")" = $'ClaudeCode\nstdin: Claude is waiting for your input\n---' ] || fail "tmux の中の notify の引数が違う: $(cat "$NOTIFY_LOG")"

# --- 第4引数を省略: window-style は bg=#060a23 ---
expected_default_bg=$'rename-window\n-t\n%7\nstub-window ✅\n---\nset-option\n-p\n-t\n%7\npane-border-style\nfg=colour46,bold\n---\nset-option\n-p\n-t\n%7\nwindow-style\nbg=#060a23\n---\ndisplay-message\n-p\n#{pane_id}\n---'
ACTIVE_PANE=%1 run_hook TMUX=/tmp/tmux-stub,1,0 TMUX_PANE=%7 bash "$TARGET" '✅' 'ClaudeCode Done' 'fg=colour46,bold'
[ "$(cat "$TMUX_LOG")" = "$expected_default_bg" ] || fail "背景色省略時の tmux の引数が違う: $(cat "$TMUX_LOG")"
[ "$(head -n1 "$NOTIFY_LOG")" = "ClaudeCode Done" ] || fail "背景色省略時の notify のタイトルが違う: $(cat "$NOTIFY_LOG")"

# --- アクティブペインが TMUX_PANE と同じ: 上に加えて run-shell -b で tmux-delayed-bg-reset を仕込む ---
expected_active="${expected_inactive}"$'\nrun-shell\n-b\n~/dotfiles/bin/tmux-delayed-bg-reset %7\n---'
ACTIVE_PANE=%7 run_hook TMUX=/tmp/tmux-stub,1,0 TMUX_PANE=%7 bash "$TARGET" '🔔' 'ClaudeCode' 'fg=colour226,bold' '#393d45'
[ "$(cat "$TMUX_LOG")" = "$expected_active" ] || fail "アクティブペインの tmux の引数が違う: $(cat "$TMUX_LOG")"

echo "claude-hook-notify tests passed"
