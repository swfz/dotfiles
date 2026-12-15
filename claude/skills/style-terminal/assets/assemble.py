#!/usr/bin/env python3
"""style-terminal: テンプレートに base.css を差し込み、単一 HTML として書き出す。

Artifact は外部ファイルを読めないので、slide.html / document.html の <style>
先頭にある目印の行を base.css の中身に置き換えて 1 ファイルにする。
proposal.html (提案・報告) は base.css を使わない単体のテンプレートなので、そのまま書き出す。

    python3 ~/.claude/skills/style-terminal/assets/assemble.py slide.html deck.html
    python3 ~/.claude/skills/style-terminal/assets/assemble.py document.html report.html --force
    python3 ~/.claude/skills/style-terminal/assets/assemble.py proposal.html plan.html

- 第 1 引数がファイル名だけ (区切りなし) なら、このスクリプトと同じ assets/ のテンプレートを使う。
  パスを含むなら、そのパスだけを見る
- base.css はこのスクリプトと同じディレクトリから読む
- 出力先が既にあればエラー (上書きは --force のときだけ)。入力と同じパスもエラー
- 組み立てが成功してから一時ファイル → rename で書き込む
- 標準ライブラリだけで動く
"""

import argparse
import os
import sys
import tempfile
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parent
BASE_CSS = ASSETS_DIR / "base.css"
MARKER = "/* @base.css */"
# base.css を差し込まず、そのまま書き出すテンプレート (assets/ にあるものだけ)。
# 変数名・クラス名が base.css と別体系なので混ぜない。base.css を共有させるときはここから外し、目印を入れる
STANDALONE_TEMPLATES = {"proposal.html"}


class AssembleError(Exception):
    pass


def resolve_template(arg: str) -> Path:
    # ファイル名だけならスキルの assets/ から、パスを含むならそのパスだけを見る
    path = ASSETS_DIR / arg if Path(arg).name == arg else Path(arg)
    if not path.is_file():
        raise AssembleError(f"テンプレートが見つからない: {path}")
    return path


def assemble(template: str, base_css: str) -> str:
    lines = template.splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if line.strip() == MARKER]
    if not hits:
        raise AssembleError(
            f"目印 {MARKER} の行が見つからない。組み立て済みのファイルを渡していないか確認する"
            " (テンプレートは slide.html / document.html / proposal.html を名前だけで渡す)"
        )
    if len(hits) > 1:
        raise AssembleError(f"目印 {MARKER} の行が {len(hits)} 個ある。ちょうど 1 個にする")

    index = hits[0]
    marker_line = lines[index]
    # 目印の行と同じ深さに字下げして差し込む (空行は字下げしない)
    indent = marker_line[: len(marker_line) - len(marker_line.lstrip())]
    newline = "\n" if marker_line.endswith("\n") else ""
    css_lines = base_css.rstrip("\n").splitlines(keepends=True)
    body = "".join(f"{indent}{line}" if line.strip() else line for line in css_lines)
    lines[index] = body + newline
    return "".join(lines)


def is_standalone(template_path: Path) -> bool:
    return template_path.name in STANDALONE_TEMPLATES and template_path.resolve().parent == ASSETS_DIR


def build(template_path: Path) -> str:
    template = template_path.read_text(encoding="utf-8")
    if not is_standalone(template_path):
        return assemble(template, BASE_CSS.read_text(encoding="utf-8"))
    if any(line.strip() == MARKER for line in template.splitlines()):
        raise AssembleError(
            f"{template_path.name} に目印 {MARKER} がある。base.css を差し込むなら STANDALONE_TEMPLATES から外す"
        )
    return template


def write_atomically(path: Path, text: str) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as tmp:
            tmp.write(text)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def run(template_arg: str, output_arg: str, force: bool) -> Path:
    template_path = resolve_template(template_arg)
    output_path = Path(output_arg)
    if output_path.resolve() == template_path.resolve():
        raise AssembleError(f"出力先が入力と同じ: {output_path}")
    if output_path.exists() and not force:
        raise AssembleError(f"出力先が既にある: {output_path} (上書きするなら --force)")
    if not output_path.parent.is_dir():
        raise AssembleError(f"出力先のディレクトリが無い: {output_path.parent}")

    html = build(template_path)
    write_atomically(output_path, html)
    return output_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="style-terminal のテンプレートに base.css を差し込んで 1 ファイルにする (proposal.html はそのまま書き出す)")
    parser.add_argument("template", help="slide.html / document.html / proposal.html (名前だけなら assets/ から読む)")
    parser.add_argument("output", help="書き出す HTML のパス")
    parser.add_argument("--force", action="store_true", help="出力先が既にあっても上書きする")
    args = parser.parse_args(argv)
    try:
        output_path = run(args.template, args.output, args.force)
    except (OSError, AssembleError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(f"組み立てた: {output_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
