#!/usr/bin/env python3
"""data-talk: 対話用ページの HTML と、グラフのカード (Artifact の DB に入れる JSON) を作る。

    data_talk.py page --title 問い合わせ件数 --source "2026年の問い合わせ 5,867 件" -o page.html
    data_talk.py card specs/c01.json --filters filters.json -o cards/c01.json

- card は spec の query (run があれば run) を DuckDB で実行し、結果を chart.columns / chart.rows に入れる。
  グラフの値を手で書き写さないため。SQL のファイルパスは、コマンドを実行したディレクトリからの相対
- ページは壊れたカードを「表示できません」と出すだけで Claude には伝わらないので、書き込む前にここで検査する
- 標準ライブラリと duckdb コマンドだけで動く
"""

import argparse
import html
import json
import math
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

TEMPLATE = Path(__file__).resolve().parent.parent / "assets" / "page.html"
RESERVED = {"x", "y", "series", "weight", "name"}
TYPES = {"line", "bar", "scatter", "heatmap"}
AGGS = {"sum", "avg", "none"}
MAX_SERIES = 8
# 散布図は離れた位置の色どうしも見分ける必要があり、検証済みの配色で使えるのは 3 色まで
MAX_SCATTER_SERIES = 3
# DB の上限は 1 文書 256 KiB。題名や印の分の余裕を残す
MAX_BYTES = 240 * 1024


class DataTalkError(Exception):
    pass


def render_page(title: str, source: str) -> str:
    text = TEMPLATE.read_text(encoding="utf-8")
    values = {"TITLE": html.escape(title), "SOURCE": html.escape(source)}
    return re.sub(r"\{\{(TITLE|SOURCE)\}\}", lambda match: values[match[1]], text)


def run_query(sql: str) -> list[dict[str, Any]]:
    result = subprocess.run(["duckdb", "-json", "-c", sql], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise DataTalkError(f"DuckDB のエラー: {result.stderr.strip()}")
    out = result.stdout.strip()
    # 0 行のとき、DuckDB のバージョンによって空文字や [{] になる
    rows: list[dict[str, Any]] = [] if out in ("", "[{]") else json.loads(out)
    return rows


def to_number(value: Any) -> int | float | None:
    """DuckDB の JSON 出力は sum() の HUGEINT や DECIMAL を文字列にするので、数値に直す。直せなければ None"""
    if isinstance(value, str):
        try:
            value = int(value) if value.lstrip("-").isdigit() else float(value)
        except ValueError:
            return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def build_chart(chart: dict[str, Any], rows: list[dict[str, Any]], filters: list[dict[str, Any]]) -> dict[str, Any]:
    kind, agg = chart.get("type"), chart.get("agg")
    if kind not in TYPES:
        raise DataTalkError(f"chart.type は {sorted(TYPES)} のどれか: {kind}")
    if agg not in AGGS:
        raise DataTalkError(f"chart.agg は {sorted(AGGS)} のどれか: {agg}")
    if kind == "scatter" and agg != "none":
        raise DataTalkError("scatter は行をそのまま点にするので、agg は none にする")
    if not rows:
        raise DataTalkError("クエリの結果が 0 行。条件を見直す")

    columns = list(rows[0])
    required = {"x", "y"} | ({"weight"} if agg == "avg" else set()) | ({"series"} if kind == "heatmap" else set())
    if missing := required - set(columns):
        raise DataTalkError(f"クエリの結果に列が足りない: {sorted(missing)}")
    if "weight" in columns and agg != "avg":
        raise DataTalkError("weight は agg が avg のときだけ使う")
    by_key = {f["key"]: set(f["values"]) for f in filters}
    if unknown := set(columns) - RESERVED - set(by_key):
        raise DataTalkError(f"使い道のない列がある (絞り込みの key でもない): {sorted(unknown)}")
    dims = set(columns) & set(by_key)

    numeric = ["y"] + (["weight"] if agg == "avg" else []) + (["x"] if kind == "scatter" else [])
    for row in rows:
        for column in numeric:
            value = row[column]
            if column == "y" and value is None:
                continue
            row[column] = to_number(value)
            if row[column] is None:
                raise DataTalkError(f"{column} が数値でない: {value!r}")
        if agg == "avg" and row["y"] is None and row["weight"]:
            raise DataTalkError("分子が NULL なのに分母がある行がある。率が高く出るので、分子は coalesce(..., 0) にする。平均なら weight を count(値の列) にする")
        # 小数や真偽値は、文字列への直し方が Python とページの JavaScript で違い、絞り込みが一致しなくなる
        for column in dims:
            if isinstance(row[column], bool) or not isinstance(row[column], (str, int)):
                raise DataTalkError(f"絞り込みの列 {column} は文字列にする (NULL は coalesce で名前を付ける): {row[column]!r}")
            row[column] = str(row[column])
            if row[column] not in by_key[column]:
                raise DataTalkError(f"{column} の値が絞り込みの選択肢にない: {row[column]!r}")
        for column in {"x", "series", "name"} & set(columns):
            value = row[column]
            if not isinstance(value, (str, int, float)) or value == "" or (isinstance(value, float) and not math.isfinite(value)):
                raise DataTalkError(f"{column} に使えない値がある (NULL や空文字は名前を付ける): {value!r}")

    if agg == "none" and kind != "scatter":
        if dims:
            raise DataTalkError(f"agg が none のグラフは足し直せないので、絞り込みの列を持てない: {sorted(dims)}")
        if len({(str(r["x"]), str(r.get("series"))) for r in rows}) != len(rows):
            raise DataTalkError("agg が none なのに、同じ x (と series) の行が複数ある")

    series = {str(r["series"]) for r in rows} if "series" in columns else set()
    limit = MAX_SCATTER_SERIES if kind == "scatter" else MAX_SERIES
    if kind != "heatmap" and len(series) > limit:
        raise DataTalkError(f"系列が {len(series)} 個ある。{limit} 個までに絞り、残りは「その他」にまとめる")
    if kind == "bar" and len(series) > 1:
        if agg != "sum":
            raise DataTalkError("積み上げ棒は合計 (agg: sum) だけ。平均や集計済みの値は line か heatmap にする")
        if any(r["y"] is not None and r["y"] < 0 for r in rows):
            raise DataTalkError("積み上げ棒に負の値は使えない")

    scope = chart.get("scope", {})
    if not isinstance(scope, dict) or any(not isinstance(v, str) or not v for v in scope.values()):
        raise DataTalkError(f'chart.scope は {{"company": "A社"}} の形にする: {scope!r}')
    if both := set(scope) & set(columns):
        raise DataTalkError(f"scope で固定した軸は、絞り込みの列にしない: {sorted(both)}")

    if "hi" in chart:
        if kind not in ("line", "bar") or len(series) > 1:
            raise DataTalkError("chart.hi は、系列が 1 つの line か bar だけで使える")
        items = {str(r["x"]) for r in rows}
        if not isinstance(chart["hi"], list) or not {str(v) for v in chart["hi"]} <= items:
            raise DataTalkError(f"chart.hi は x にある値の配列にする: {chart['hi']!r}")

    return {**chart, "columns": columns, "rows": [[row[c] for c in columns] for row in rows]}


def summarize(chart: dict[str, Any]) -> list[list[Any]]:
    """絞り込んでいないときの x と series ごとの数字。所見の数字を確かめるために表示する"""
    if chart["type"] == "scatter":
        return [list(row) for row in chart["rows"]]
    totals: dict[tuple[Any, ...], list[float] | None] = {}
    for values in chart["rows"]:
        row = dict(zip(chart["columns"], values, strict=True))
        key = (row["x"], row["series"]) if "series" in row else (row["x"],)
        total = totals.setdefault(key, None)
        if row["y"] is not None:
            y, weight = total or [0, 0]
            totals[key] = [y + row["y"], weight + row.get("weight", 0)]
    out: list[list[Any]] = []
    for key, total in totals.items():
        if total is None:
            value = None
        elif chart["agg"] == "avg":
            value = total[0] / total[1] if total[1] else None
        else:
            value = total[0]
        out.append([*key, value])
    return out


def build_card(spec: dict[str, Any], filters: list[dict[str, Any]]) -> dict[str, Any]:
    for key in ("order", "question", "title", "finding", "query", "chart"):
        if spec.get(key) in (None, ""):
            raise DataTalkError(f"spec に {key} がない")
    if "parent" in spec and not (isinstance(spec["parent"], str) and re.fullmatch(r"[\w-]+", spec["parent"])):
        raise DataTalkError(f'parent は "c01" のようにカードの番号だけを書く: {spec["parent"]!r}')
    chart = build_chart(spec["chart"], run_query(spec.get("run") or spec["query"]), filters)
    # run は手元のファイルのパスを含むことがあるので、ページには載せない
    card = {**{k: v for k, v in spec.items() if k != "run"}, "chart": chart}
    size = len(json.dumps(card, ensure_ascii=False).encode())
    if size > MAX_BYTES:
        raise DataTalkError(f"カードが大きすぎる ({size // 1024} KB)。絞り込みの列を減らすか、日を月にまとめる")
    return card


def load_filters(path: Path | None) -> list[dict[str, Any]]:
    if path is None:
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    filters: list[dict[str, Any]] = data.get("filters", []) if isinstance(data, dict) else []
    if not filters or any(not isinstance(f, dict) or not f.get("key") or not isinstance(f.get("values"), list) for f in filters):
        raise DataTalkError('filters.json の形が違う: {"filters": [{"key": "company", "label": "会社", "values": ["A社"]}]}')
    if len(filters) > 3:
        raise DataTalkError("絞り込みは 3 つまで")
    if any(not isinstance(v, str) or not v for f in filters for v in f["values"]):
        raise DataTalkError("絞り込みの values は空でない文字列にする (空文字は「すべて」の意味になる)")
    if clash := {f["key"] for f in filters} & RESERVED:
        raise DataTalkError(f"絞り込みの key に使えない名前: {sorted(clash)}")
    return filters


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="data-talk のページとカードを作る")
    sub = parser.add_subparsers(dest="command", required=True)
    page = sub.add_parser("page", help="ページの HTML を作る")
    page.add_argument("--title", required=True)
    page.add_argument("--source", required=True, help="何のデータか (期間・件数・欠損)")
    page.add_argument("-o", "--output", type=Path, required=True)
    card = sub.add_parser("card", help="spec のクエリを実行してカードを作る")
    card.add_argument("spec", type=Path)
    card.add_argument("--filters", type=Path, help='{"filters": [{"key", "label", "values"}]}')
    card.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args(argv)

    try:
        if args.command == "page":
            text = render_page(args.title, args.source)
        else:
            built = build_card(json.loads(args.spec.read_text(encoding="utf-8")), load_filters(args.filters))
            text = json.dumps(built, ensure_ascii=False)
            lines = summarize(built["chart"])
            for line in lines[:60]:
                print("\t".join(str(v) for v in line))
            print(f"({len(lines)} 項目中 {min(len(lines), 60)} 項目を表示。元は {len(built['chart']['rows'])} 行)")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    except (DataTalkError, OSError, ValueError) as error:
        print(f"data-talk: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
