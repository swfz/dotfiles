# カードの spec

1 つの質問に答えるカード 1 枚を、1 つの JSON で書く。値は書かず、クエリだけを書く。`data_talk.py card` が実行して値を入れる。

```json
{
  "order": 1,
  "question": "全体の規模と流れは？",
  "title": "8月だけ、普段の約2倍の939件",
  "finding": "2026年の5,867件。8月以外は月403〜484件に収まっている。解決時間が空の行は178件（3.0%）。",
  "query": "select month(created_at) || '月' as x, company, count(*) as y from 'data.csv' group by all order by min(month(created_at)), company",
  "chart": {"type": "line", "agg": "sum", "unit": "件", "hi": ["8月"]}
}
```

手元の表が明細なら `count(*)`、すでに集計した表なら `sum(件数の列)` にする。

| 項目 | 書くこと |
|---|---|
| `question` | 利用者の質問。最初のグラフでは、そのグラフが答える問い |
| `order` | 表示順。続きの番号にする (途中に入れると、開き直したときに順番が変わる) |
| `parent` | どのグラフから掘ったか (`c01` のような番号)。そのグラフの右に並び、同じグラフから 2 つ目を出すと縦に並ぶ。別の話題なら書かない (下の新しい行になる) |
| `title` | グラフの名前ではなく、分かったことを書く |
| `query` | ページに出るクエリ。手元の絶対パスを書かない |
| `run` | 任意。実際に実行するクエリが `query` と違うとき (BigQuery の SQL を見せ、手元の CSV を集計するときなど)。ページには載らない |
| `chart.unit` | 任意。値の後ろに付ける単位 |
| `chart.hi` | 任意。目立たせる x の値。x にある値の配列。系列が 1 つの line / bar だけ |
| `chart.scope` | `where` で条件を固定したときに必ず書く。`{"company": "A社"}` の形で、key は `filters.json` に合わせる (無い軸なら「月」などの名前)。書かないと、絞り込み中にページが「全体」の数字として扱う |
| `chart.xlabel` `chart.ylabel` | scatter の軸の名前 |

## クエリが返す列

| 列 | 意味 |
|---|---|
| `x` | 横軸の項目 (bar は縦に並ぶ項目)。scatter では数値 |
| `y` | 値 |
| `series` | 任意。色分けの系列。heatmap では縦の項目で、必須 |
| `weight` | `agg` が `avg` のときだけ使う分母 |
| `name` | 任意。scatter の点の名前 |
| 絞り込みの key | `filters.json` の key と同じ名前の文字列の列。入れた軸だけが絞り込みに反応する |

x や series に使った軸も、絞り込みに反応させるなら別の列としてもう一度出す (`company as x, company`)。`order by` で window 関数を使うときは、`group by all` だとエラーになるので `group by company` のように列を書く。

項目は行が出てきた順に並ぶ。`order by` を必ず書く (`'10月'` は文字の順だと `'2月'` より前に来る)。日付はそのまま使えるが、`strftime(d, '%m/%d')` のように短くすると目盛りが多く出る。時刻は `'%H時'` のように短くする (長いと途中で切れて、どれも同じに見える)。

足せる値は、なるべく `where` で固定せず、絞り込みの列を入れて全体を出す。利用者がほかの会社に切り替えて比べられる。

日を `%m/%d` にするのは 1 年以内のデータだけにする (別の年の同じ日が足される)。0 件の日は行が無いと軸から抜けるので、日付と絞り込みの軸を先に掛け合わせてから、データを結合する。

```sql
with src as (select created_at::date as day, coalesce(company, '(なし)') as company from 'data.csv')
select strftime(d, '%m/%d') as x, c.company, count(src.day) as y
from range(date '2026-08-01', date '2026-09-01', interval 1 day) t(d)
cross join (select distinct company from src) c
left join src on src.day = d and src.company = c.company
group by d, c.company order by d, c.company
```

## agg

| 値 | 使う場面 | 絞り込み |
|---|---|---|
| `sum` | 件数・金額など、足せる値 | 反応する |
| `avg` | 平均・率。平均した値ではなく、分子の合計を `y`、分母の合計を `weight` にする。率の分子は `count(*) filter (...)` で数える (`sum(case ...)` は該当なしが NULL になる)。平均の分母は `count(値の列)` | 反応する |
| `none` | 中央値・ユニーク数など、足し直すと誤りになる値 (会社ごとの人数を足すと、重複した人を 2 回数える) | 反応しない (列を入れるとエラー)。ページにその旨が出る |

scatter は 1 行が 1 点で足し直さないので、`none` にする。絞り込みの列も入れられる。

## グラフの選び方

| 見たいこと | type |
|---|---|
| 時間の流れ | `line` (系列は 8 つまで) |
| 項目の大小、内訳 | `bar` (`series` を付けると積み上げ。足せる値だけ) |
| 2 つの軸の組み合わせで濃い所 | `heatmap` |
| 2 つの量の関係 | `scatter` (系列は 3 つまで) |

単位の違う 2 つの量を 1 つのグラフに重ねない。カードを 2 枚に分ける。
