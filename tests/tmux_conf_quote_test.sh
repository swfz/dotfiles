#!/bin/bash
# .tmux.conf の run-shell に渡すペインのパスがシェル用にクォートされていることを、
# 専用ソケットの tmux サーバーで実際に .tmux.conf の行を動かして確かめる。
# ディレクトリ名に $(...) を含むペインで、コマンドが実行されず、パスがそのまま渡ることを見る。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
TMUX_CONF="${REPO_DIR}/.tmux.conf"
TMUX_BIN="$(command -v tmux)"
TMP_ROOT="$(cd "$(mktemp -d)" && pwd -P)"
SOCKET="quote-test-$$"

function cleanup() {
  env -i HOME="$TMP_ROOT" PATH="$PATH" TMUX_TMPDIR="$TMP_ROOT" "$TMUX_BIN" -L "$SOCKET" kill-server 2>/dev/null || true
  rm -rf "$TMP_ROOT"
}
trap cleanup EXIT

function fail() {
  echo "FAIL: $*" >&2
  exit 1
}

# 実環境の tmux サーバーや ~/dotfiles に触れないよう、HOME と TMUX_TMPDIR を一時ディレクトリにする
function t() {
  env -i HOME="$TMP_ROOT" PATH="$PATH" TMUX_TMPDIR="$TMP_ROOT" "$TMUX_BIN" -L "$SOCKET" "$@"
}

# .tmux.conf が呼ぶ ~/dotfiles/bin のスクリプトを、受け取った第 1 引数を記録するスタブにする
mkdir -p "${TMP_ROOT}/dotfiles/bin"
for name in tmux-window-name tmux-open-selection; do
  cat >"${TMP_ROOT}/dotfiles/bin/${name}" <<EOF
#!/bin/sh
printf '%s' "\$1" > "${TMP_ROOT}/${name}.arg"
EOF
  chmod +x "${TMP_ROOT}/dotfiles/bin/${name}"
done
printf '#!/bin/sh\n' >"${TMP_ROOT}/dotfiles/bin/tmux-delayed-bg-reset"
chmod +x "${TMP_ROOT}/dotfiles/bin/tmux-delayed-bg-reset"

# 名前にコマンド置換を含むディレクトリ。実行されれば PWNED が作られる
EVIL_DIR="${TMP_ROOT}/a\$(touch ${TMP_ROOT}/PWNED)b c"
mkdir -p "$EVIL_DIR"

t -f /dev/null new-session -d -s q -c "$EVIL_DIR"
# pane_current_path はシェルの cwd から取るので、起動を待つ
for _ in $(seq 1 50); do
  [[ "$(t display-message -p -t q '#{pane_current_path}')" = "$EVIL_DIR" ]] && break
  sleep 0.1
done

# --- pane-focus-in フック ---
hook_line="$(grep "^set-hook -g pane-focus-in " "$TMUX_CONF")" || fail "pane-focus-in フックが見つからない"
printf '%s\n' "$hook_line" >"${TMP_ROOT}/hook.conf"
t source-file "${TMP_ROOT}/hook.conf"
t set-hook -R -t q pane-focus-in

for _ in $(seq 1 50); do
  [[ -f "${TMP_ROOT}/tmux-window-name.arg" ]] && break
  sleep 0.1
done
[[ ! -e "${TMP_ROOT}/PWNED" ]] || fail "pane-focus-in: ディレクトリ名のコマンドが実行された"
[[ "$(cat "${TMP_ROOT}/tmux-window-name.arg")" = "$EVIL_DIR" ]] \
  || fail "pane-focus-in: パスがそのまま渡っていない: '$(cat "${TMP_ROOT}/tmux-window-name.arg")'"

# --- copy-mode-vi の o(command-prompt が実行する run-shell の部分) ---
open_line="$(grep "^bind-key -T copy-mode-vi o " "$TMUX_CONF")" || fail "copy-mode-vi o が見つからない"
run_cmd="$(printf '%s' "$open_line" | sed -n "s/.*\"run-shell '\(.*\)'\"\$/\1/p")"
[[ -n "$run_cmd" ]] || fail "copy-mode-vi o の run-shell を取り出せない"
# %% は command-prompt で入力したペイン番号に置き換わる
t run-shell -t q "${run_cmd//%%/1}"

[[ ! -e "${TMP_ROOT}/PWNED" ]] || fail "copy-mode-vi o: ディレクトリ名のコマンドが実行された"
[[ "$(cat "${TMP_ROOT}/tmux-open-selection.arg")" = "$EVIL_DIR" ]] \
  || fail "copy-mode-vi o: パスがそのまま渡っていない: '$(cat "${TMP_ROOT}/tmux-open-selection.arg")'"

echo "OK: tmux_conf_quote_test"
