#!/usr/bin/env python3
"""style-terminal: テンプレートに base.css を差し込み、単一 HTML として書き出す。

Artifact は外部ファイルを読めないので、slide.html / document.html / report.html の <style>
先頭にある目印の行を base.css の中身に置き換えて 1 ファイルにする。
report.html (データのレポート) はさらに 2 つ目の目印の行を、document.html の <style> のうち
base.css の目印より後ろ (ドキュメントの CSS) に置き換える。document.html の CSS を複製せずに共有するため。
proposal.html (提案・報告) は base.css を使わない単体のテンプレートなので、そのまま書き出す。

    python3 ~/.claude/skills/style-terminal/assets/assemble.py slide.html deck.html
    python3 ~/.claude/skills/style-terminal/assets/assemble.py document.html doc.html --force
    python3 ~/.claude/skills/style-terminal/assets/assemble.py report.html weekly.html
    python3 ~/.claude/skills/style-terminal/assets/assemble.py proposal.html plan.html

- 第 1 引数がファイル名だけ (区切りなし) なら、このスクリプトと同じ assets/ のテンプレートを使う。
  パスを含むなら、そのパスだけを見る
- base.css と document.html (2 つ目の目印の差し込み元) はこのスクリプトと同じディレクトリから読む
- 出力先が既にあればエラー (上書きは --force のときだけ)。入力と同じパスもエラー
- 組み立てが成功してから一時ファイル → rename で書き込む
- 標準ライブラリだけで動く
"""

import argparse
import os
import re
import sys
import tempfile
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parent
BASE_CSS = ASSETS_DIR / "base.css"
MARKER = "/* @base.css */"
# document.html の CSS を差し込む目印 (任意。report.html だけが持つ)
DOCUMENT_MARKER = "/* @document.css */"
DOCUMENT_HTML = ASSETS_DIR / "document.html"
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


def _marker_indexes(lines: list[str], marker: str) -> list[int]:
    return [i for i, line in enumerate(lines) if line.strip() == marker]


def _splice(lines: list[str], index: int, css: str) -> None:
    marker_line = lines[index]
    # 目印の行と同じ深さに字下げして差し込む (空行は字下げしない)
    indent = marker_line[: len(marker_line) - len(marker_line.lstrip())]
    newline = "\n" if marker_line.endswith("\n") else ""
    css_lines = css.rstrip("\n").splitlines(keepends=True)
    body = "".join(f"{indent}{line}" if line.strip() else line for line in css_lines)
    lines[index] = body + newline


def assemble(template: str, base_css: str, document_css: str | None = None) -> str:
    lines = template.splitlines(keepends=True)
    hits = _marker_indexes(lines, MARKER)
    if not hits:
        raise AssembleError(
            f"目印 {MARKER} の行が見つからない。組み立て済みのファイルを渡していないか確認する"
            " (テンプレートは slide.html / document.html / report.html / proposal.html を名前だけで渡す)"
        )
    if len(hits) > 1:
        raise AssembleError(f"目印 {MARKER} の行が {len(hits)} 個ある。ちょうど 1 個にする")
    doc_hits = _marker_indexes(lines, DOCUMENT_MARKER)
    if len(doc_hits) > 1:
        raise AssembleError(f"目印 {DOCUMENT_MARKER} の行が {len(doc_hits)} 個ある。使うなら 1 個にする")
    if doc_hits and doc_hits[0] < hits[0]:
        raise AssembleError(f"目印 {DOCUMENT_MARKER} が {MARKER} より前にある。base.css の後に差し込む順にする")
    if doc_hits and document_css is None:
        raise AssembleError(f"目印 {DOCUMENT_MARKER} があるのに、差し込むドキュメントの CSS が渡されていない")

    _splice(lines, hits[0], base_css)
    if doc_hits:
        assert document_css is not None
        _splice(lines, doc_hits[0], document_css)
    return "".join(lines)


def extract_document_css(document_html: str) -> str:
    """document.html の <style> のうち、base.css の目印の次の行から </style> の前の行までを字下げを外して返す。"""
    lines = document_html.splitlines(keepends=True)
    hits = _marker_indexes(lines, MARKER)
    if len(hits) != 1:
        raise AssembleError(f"document.html に目印 {MARKER} の行がちょうど 1 個ない (差し込み元にできない)")
    if len(re.findall(r"<style\b", document_html)) != 1:
        raise AssembleError("document.html の <style> 開始タグがちょうど 1 個ない (どこまでが CSS か決められない)")
    # <style> から目印までに CSS の規則があると、切り出しから漏れるので止める (コメントと空行だけを許す)
    head = "".join(lines[: hits[0]])
    style_open = re.search(r"<style\b[^>]*>", head)
    if style_open is None:
        raise AssembleError(f"document.html の目印 {MARKER} より前に <style> 開始タグが無い")
    if re.sub(r"/\*.*?\*/", "", head[style_open.end():], flags=re.S).strip():
        raise AssembleError(f"document.html の <style> から目印 {MARKER} までに、コメントと空行以外がある (差し込みから漏れる)")
    start = hits[0] + 1
    end = next((i for i in range(start, len(lines)) if lines[i].strip() == "</style>"), None)
    if end is None:
        raise AssembleError("document.html の目印より後ろに </style> の行が見つからない")
    if _marker_indexes(lines[start:end], DOCUMENT_MARKER):
        raise AssembleError(f"document.html に目印 {DOCUMENT_MARKER} がある (自分自身を差し込めない)")
    marker_line = lines[hits[0]]
    indent = marker_line[: len(marker_line) - len(marker_line.lstrip())]
    # 目印と同じ深さの字下げを外す (後で差し込み先の目印の深さに付け直す)
    return "".join(line[len(indent):] if line.startswith(indent) else line for line in lines[start:end])


def is_standalone(template_path: Path) -> bool:
    return template_path.name in STANDALONE_TEMPLATES and template_path.resolve().parent == ASSETS_DIR


def build(template_path: Path) -> str:
    template = template_path.read_text(encoding="utf-8")
    if not is_standalone(template_path):
        document_css = None
        if any(line.strip() == DOCUMENT_MARKER for line in template.splitlines()):
            document_css = extract_document_css(DOCUMENT_HTML.read_text(encoding="utf-8"))
        return assemble(template, BASE_CSS.read_text(encoding="utf-8"), document_css)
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
    parser = argparse.ArgumentParser(description="style-terminal のテンプレートに base.css (report.html はドキュメントの CSS も) を差し込んで 1 ファイルにする (proposal.html はそのまま書き出す)")
    parser.add_argument("template", help="slide.html / document.html / report.html / proposal.html (名前だけなら assets/ から読む)")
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
