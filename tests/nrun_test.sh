#!/bin/bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
TARGET="${REPO_DIR}/bin/nrun"
TMP_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMP_ROOT"' EXIT

# 実際の通知・tmux 操作をしないよう、notify と tmux をスタブにする。
# どちらも受け取った引数を 1 行ずつ、呼び出しの区切り(---)付きでログに書く
STUB_BIN="${TMP_ROOT}/bin"
mkdir -p "$STUB_BIN"
cat >"${STUB_BIN}/notify" <<'STUB'
#!/bin/bash
{
  printf '%s\n' "$@"
  echo ---
} >>"$NOTIFY_LOG"
STUB
cat >"${STUB_BIN}/tmux" <<'STUB'
#!/bin/bash
{
  printf '%s\n' "$@"
  echo ---
} >>"$TMUX_LOG"
STUB
chmod +x "${STUB_BIN}/notify" "${STUB_BIN}/tmux"

# bin/nrun は ~/dotfiles/bin/tmux-window-name を呼ぶので、HOME を一時ディレクトリにして固定文字列を返すスタブを置く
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

# TMUX の有無は呼び出し側で決める(実行環境が tmux の中でも結果が変わらないよう既定では外す)
run_nrun() {
  rm -f "$NOTIFY_LOG" "$TMUX_LOG"
  env -u TMUX -u TMUX_PANE HOME="$FAKE_HOME" PATH="${STUB_BIN}:${PATH}" "$@"
}

# --- 引数なし: usage を出して終了コード 1、notify / tmux は呼ばない ---
set +e
out="$(run_nrun bash "$TARGET" </dev/null 2>&1)"
status=$?
set -e
[ "$status" -eq 1 ] || fail "引数なしで終了コードが 1 でない: ${status}"
[[ "$out" == *"usage:"* ]] || fail "引数なしで usage が出ない: ${out}"
[ ! -e "$NOTIFY_LOG" ] || fail "引数なしなのに notify が呼ばれた"
[ ! -e "$TMUX_LOG" ] || fail "引数なしなのに tmux が呼ばれた"

# --- 成功: notify にコマンドと Success が渡る。TMUX 未設定なら tmux は呼ばない ---
run_nrun bash "$TARGET" true </dev/null >/dev/null
[ "$(cat "$NOTIFY_LOG")" = $'true\nSuccess\n---' ] || fail "成功時の notify の引数が違う: $(cat "$NOTIFY_LOG")"
[ ! -e "$TMUX_LOG" ] || fail "TMUX 未設定なのに tmux が呼ばれた: $(cat "$TMUX_LOG")"

# --- 失敗: notify に Failed が渡る ---
run_nrun bash "$TARGET" false </dev/null >/dev/null
[ "$(cat "$NOTIFY_LOG")" = $'false\nFailed\n---' ] || fail "失敗時の notify の引数が違う: $(cat "$NOTIFY_LOG")"
[ ! -e "$TMUX_LOG" ] || fail "TMUX 未設定なのに tmux が呼ばれた: $(cat "$TMUX_LOG")"

# --- 引数付きのコマンド: notify の 1 つ目の引数は "$*"(空白区切りで連結) ---
run_nrun bash "$TARGET" test 1 -eq 1 </dev/null >/dev/null
[ "$(cat "$NOTIFY_LOG")" = $'test 1 -eq 1\nSuccess\n---' ] || fail "引数付きコマンドの notify の引数が違う: $(cat "$NOTIFY_LOG")"

# --- tmux の中で成功: @nrun_emoji に ✅、window 名、pane-border-style に緑 ---
run_nrun TMUX=/tmp/tmux-stub,1,0 TMUX_PANE=%7 bash "$TARGET" true </dev/null >/dev/null
expected_success=$'set-option\n-w\n-t\n%7\n@nrun_emoji\n✅\n---\nrename-window\n-t\n%7\nstub-window ✅\n---\nset-option\n-p\npane-border-style\nfg=colour46,bold\n---'
[ "$(cat "$TMUX_LOG")" = "$expected_success" ] || fail "tmux の中で成功時の tmux の引数が違う: $(cat "$TMUX_LOG")"
[ "$(cat "$NOTIFY_LOG")" = $'true\nSuccess\n---' ] || fail "tmux の中で成功時の notify の引数が違う: $(cat "$NOTIFY_LOG")"

# --- tmux の中で失敗: @nrun_emoji に ❌、pane-border-style に赤 ---
run_nrun TMUX=/tmp/tmux-stub,1,0 TMUX_PANE=%7 bash "$TARGET" false </dev/null >/dev/null
expected_failure=$'set-option\n-w\n-t\n%7\n@nrun_emoji\n❌\n---\nrename-window\n-t\n%7\nstub-window ❌\n---\nset-option\n-p\npane-border-style\nfg=colour196,bold\n---'
[ "$(cat "$TMUX_LOG")" = "$expected_failure" ] || fail "tmux の中で失敗時の tmux の引数が違う: $(cat "$TMUX_LOG")"
[ "$(cat "$NOTIFY_LOG")" = $'false\nFailed\n---' ] || fail "tmux の中で失敗時の notify の引数が違う: $(cat "$NOTIFY_LOG")"

echo "nrun tests passed"
