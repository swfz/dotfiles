# CLAUDE.md

swfz の dotfiles。シェル・エディタ・ターミナルの設定と、それらを各マシンへ配る ansible、自作の CLI・スクリプトを置いている。

## ディレクトリ構成

| パス | 役割 |
|---|---|
| `ansible/` | 環境構築の playbook(`mac.yml` / `ubuntu.yml` / `codespace.yml`)と roles。dotfiles の symlink 配置(`--tags deploy`)もここで行う。ansible / ansible-lint / yamllint は `pyproject.toml` + `uv.lock` で固定 |
| `bin/` | 自作スクリプト。PATH に通して使う。個別の説明は `bin/README.md` |
| `claude/` | Claude Code / Codex に配布するアセット(skills, rules, statusline など)。このリポジトリ用の指示ではない。`bin/ccsync.sh link` で `~/.claude`(skills は `~/.agents/skills` にも)へ symlink される |
| `codex/` | Codex 固有のアセット(`codex/agents/*.toml`)。`bin/ccsync.sh` で配布される |
| `config/` | `~/.config` 配下に置く設定(mise, nvim, starship, bat, ssh, apm) |
| `src/rdpick/` | Raindrop.io の検索結果を整形出力する Go 製 CLI。詳細は `src/rdpick/README.md` |
| `tests/` | シェルスクリプト・Python・スキルのページのテスト(`tests/ccsync_test.sh`, `tests/tmux_layout_test.sh`) |
| `vimrc/` | `.vimrc` から読み込む設定とプラグイン設定 |
| `zsh/` | `.zshrc` から読み込む alias / 関数 / hooks / 環境変数 |
| `hooks/` | git hooks。`post-merge` で `ccsync.sh link` を自動実行する |
| `.github/workflows/` | CI(下記) |

ルート直下の `.zshrc` / `.vimrc` / `.tmux.conf` などは ansible の deploy タグでホームディレクトリへ symlink される。

## コマンド

### テスト

```sh
bash tests/ccsync_test.sh
bash tests/ansi_hexlist_test.sh
bash tests/check_version_test.sh
bash tests/statusline_test.sh
bash tests/claude_session_test.sh
bash tests/tmux_layout_test.sh  # bin/tm, bin/tms。yq と jq が必要
bash tests/tmux_window_name_test.sh  # bin/tmux-window-name, bin/tmux-git-root-name。一時 git リポジトリで検証
bash tests/tmux_conf_quote_test.sh  # .tmux.conf の run-shell に渡すパスのクォート。専用ソケットの tmux で実行するので tmux が必要
bash tests/notify_test.sh  # bin/notify。通知コマンドはスタブ
bash tests/nrun_test.sh  # bin/nrun。notify・tmux・tmux-window-name はスタブ
bash tests/claude_hook_notify_test.sh  # bin/claude-hook-notify。notify・tmux・tmux-window-name はスタブ
bash tests/latest_version_test.sh  # .github/workflows/bin/latest-version-*.sh。jq が必要(curl はスタブ)
bash tests/gh_open_prs_test.sh  # bin/gh-open-prs。jq が必要(gh はスタブ)
node tests/data_talk_page_check.cjs  # data-talk スキルのページの動作。Playwright が必要(環境変数 PLAYWRIGHT で場所を指定)。CI では動かさない
(cd src/rdpick && go vet ./... && go test ./...)
python3 -m unittest discover -s tests -p 'test_*.py'
# カバレッジ付き(CI と同じ。対象と閾値は pyproject.toml の [tool.coverage.*]。fail_under を下回ると失敗)
uv sync --locked && uv run coverage run -m unittest discover -s tests -p 'test_*.py' && uv run coverage report
```

Python のバージョンはルートの `.python-version`(3.12)で固定している。CI の `claude-session` は setup-python で、`python-unittest` / `python-typecheck` は uv がこのファイルを読んで同じバージョンを使う。`ansible/.python-version` は ansible 用で別管理。

### lint / フォーマット

```sh
# ansible(uv で固定したバージョンを使う)
cd ansible
uv sync --locked
uv run yamllint .
uv run ansible-lint mac.yml ubuntu.yml codespace.yml

# Python の型チェック(リポジトリルートで実行。対象は pyproject.toml の [tool.mypy] files)
uv sync --locked
uv run mypy

# Go(バージョンは CI と同じ v2.16.0)
cd src/rdpick
mise x golangci-lint@2.16.0 -- golangci-lint run ./...

# シェルスクリプト(設定は .editorconfig。CI と同じ v3.14.1)
git ls-files -z | xargs -0 mise x shfmt@3.14.1 -- shfmt -f | xargs mise x shfmt@3.14.1 -- shfmt --apply-ignore -d
```

### 第三者スキルの検査

```sh
bin/apm-skill-scan                    # apm.yml の SHA で取得して検査(CI と同じ)
bin/apm-skill-scan --source deployed  # ~/.claude/skills の実体を検査(post-merge と同じ)
bin/apm-skill-scan --update-baseline  # 指摘を確認して誤検出と判断したら、ベースラインに記録する
```

### git hooks

コミット時は lefthook(`lefthook.yml`)が、ステージしたファイルに上の shfmt / gofmt / golangci-lint をかける。セットアップは `lefthook install`(README.md の「git hooks」)。

### rdpick のビルド

```sh
cd src/rdpick
go build -o ../../bin/rdpick .
```

実行には環境変数 `RAINDROP_TOKEN`(Raindrop の Test token)が必要。

### セットアップ(環境を変更するので確認なしに実行しない)

```sh
cd ansible
ansible-playbook -i hosts -c local mac.yml --extra-vars "user='$(whoami)'"                        # mac
ansible-playbook -i localhost, -c local ubuntu.yml --extra-vars "user='$(whoami)'" --ask-become-pass  # ubuntu
ansible-playbook -i localhost, -c local ubuntu.yml --extra-vars "user='$(whoami)'" --ask-become-pass --tags deploy  # symlink だけ
```

- `setup.sh` は GitHub Codespaces 用。apt で ansible を入れて `codespace.yml` を流し、既存の `~/.zshrc` を `~/.zshrc.bak` に退避する
- Claude Code / Codex のアセット配布は `bin/ccsync.sh link`(README の「Claude Code / Codex asset sync」参照)

## 環境変数

マシン固有の値は `~/.localrc` に書く(`.zshrc` から読み込まれる)。項目と用途は `.localrc.sample` を参照。

## CI

| workflow | トリガー | 検証内容 |
|---|---|---|
| `test.yml` | master への push / PR | `ccsync`(tests/ccsync_test.sh)、`ansi-hexlist`(tests/ansi_hexlist_test.sh)、`check-version`(tests/check_version_test.sh)、`statusline`(tests/statusline_test.sh)、`claude-session`(tests/claude_session_test.sh)、`tmux-layout`(tests/tmux_layout_test.sh)、`tmux-window-name`(tests/tmux_window_name_test.sh)、`tmux-conf-quote`(tests/tmux_conf_quote_test.sh)、`notify`(tests/notify_test.sh)、`nrun`(tests/nrun_test.sh)、`claude-hook-notify`(tests/claude_hook_notify_test.sh)、`latest-version`(tests/latest_version_test.sh)、`gh-open-prs`(tests/gh_open_prs_test.sh)、`shfmt`(全シェルスクリプトの差分)、`python-unittest`(tests/test_*.py をカバレッジ付きで実行し、`fail_under` 未満なら失敗)、`rdpick`(go vet / go test / golangci-lint)、`python-typecheck`(mypy) |
| `apm-skill-scan.yml` | `config/apm/**` `bin/apm-skill-scan` `config/mise/config.toml` 変更時の PR | apm で入れる第三者スキルを固定 SHA で取得して skill-scanner で検査し、`config/apm/skill-scan-baseline.json` に無い CRITICAL / HIGH の指摘があれば失敗(MEDIUM 以下は表示のみ) |
| `ci-ansible.yml` | `ansible/**` `config/mise/**` 変更時の push / PR、週次 | yamllint / ansible-lint、ubuntu で tag ごと(deploy / init / tool / mise)と mac で playbook を実際に実行 |
| `update-versions.yml` | 週次 | jo / zsh の新バージョンを検知して `ansible/versions_vars.yml` 更新の PR を作る |
