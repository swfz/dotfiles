dotfiles

![](https://github.com/swfz/dotfiles/actions/workflows/ci-ansible.yml/badge.svg)


## install

```
ansible-playbook -i localhost, -c local ubuntu.yml --extra-vars "user='$(whoami)'" --ask-become-pass
```

see [ansible](/ansible/README.md) for more information.

## local customization

use custom configuration to `~/.localrc`

## Rex theme

`config/rex/iterm-default.itermcolors` contains the colors from the local iTerm2
Default profile, including its dark blue terminal background. To use them in Rex,
open Settings → Themes → Import Theme and select that file. Rex selects the
imported theme when the import finishes.

## Claude Code / Codex asset sync

複数PC間でClaude CodeとCodexのskills・agentsなどをdotfiles経由で共有する仕組み。

- `claude/skills/<name>` は `~/.claude/skills/<name>` と `~/.agents/skills/<name>` の両方へ個別にsymlinkする
- Claude Code固有のassetは `claude/`、Codex固有のagent TOMLなどは `codex/` で管理する
- Codex用ディレクトリ全体は置き換えず、既存のインストール済みskillと共存させる

### setup

```
ln -sf "$(pwd)/hooks/post-merge" .git/hooks/post-merge
```

### usage

```sh
# skillをdotfiles管理に追加（コピー+symlink化）
bin/ccsync.sh add skills/<name>

# dotfiles管理下のClaude/Codex assetをsymlink作成
bin/ccsync.sh link

# ~/.claude の全assetを出どころ(dotfiles / apm / external / unmanaged)とリンク状態つきで表示
bin/ccsync.sh list

# どこにも管理されていないassetだけ表示
bin/ccsync.sh unmanaged

# dotfiles管理から外し元の場所に復元
bin/ccsync.sh remove skills/<name>
```

`git pull` 時に `post-merge` hookで `ccsync.sh link` が自動実行される

`codex/agents/swfz.toml` はClaude Code版の本文を複製せず、実行時に
`~/.claude/agents/swfz.md` を読む薄いラッパーとして管理している。

## git hooks

コミット前に lefthook(`lefthook.yml`)が、ステージしたファイルに shfmt / gofmt / golangci-lint(`src/rdpick`)をかける。lefthook と Go が必要。shfmt と golangci-lint は mise があれば CI と同じバージョンを `mise x` で使い、無ければ PATH のものを使う。

```sh
lefthook install
```

グローバルに `core.hooksPath` を設定している場合、`lefthook install` は拒否される。その場合はグローバル側のフックから `lefthook run pre-commit` を呼ぶ。

## environment

| env | available values | description |
|:-|:-|:-|
| KB_TYPE | US | vimキーバインドに影響 |
