#!/usr/bin/env python3
"""他 routine(deps-handler)に委譲した bot PR の「その後」を GitHub API で確かめる。

alert-triage は bot PR の CI 失敗を自分では直さず deps-handler に任せるが、任せっぱなしだと
Artifact の一覧に「委譲」と並ぶだけで結果が分からない。そこで実行のたびに委譲先の PR を見に行き、
マージされたか・CI が直ったか・誰かが手を入れたかを result として返す。

入力(--input)は委譲対象の配列:
    [{"repo": "swfz/foo", "number": 12, "untouched_days": 0}]
  untouched_days は前回までに「未着手」が続いた日数(前回の delegate.untouched_days。初回は 0)。

出力は入力と同じ順の配列:
    [{"repo", "number", "url", "result", "note", "untouched_days", "escalate"}]

result:
    merged      マージ済み
    closed      マージされずにクローズ
    ci_green    open のまま CI が通っている(マージ待ち)
    running     CI 実行中
    in_progress CI は落ちているが bot 以外のコミットがある(委譲先が手を入れている)
    untouched   CI が落ちたまま bot のコミットしかない
    unknown     API が読めない(cloud routine で sources 外のリポジトリなど)

untouched が ESCALATE_DAYS 日続いたら escalate=true にする。deps-handler(9:00)は alert-triage(10:00)より
先に走るので、2 日続けて未着手なら委譲先が拾えていない(対象リポジトリ外など)とみなし、人に回す。
"""
import argparse
import json
import subprocess
import sys

FAIL_CONCLUSIONS = {"failure", "timed_out", "startup_failure", "action_required", "cancelled"}
BOT_LOGINS = {"renovate", "dependabot", "github-actions"}
ESCALATE_DAYS = 2


def run(cmd: list[str]) -> str | None:
    """コマンドを実行して stdout を返す。失敗時は警告を出して None。"""
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"[warn] command failed: {' '.join(cmd)}\n{r.stderr.strip()}", file=sys.stderr)
        return None
    return r.stdout


def api(path: str) -> object:
    out = run(["gh", "api", path])
    if out is None:
        return None
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return None


def is_bot(login: object) -> bool:
    if not isinstance(login, str) or not login:
        return True  # 作者不明のコミットは「人が手を入れた」証拠にしない
    return login.endswith("[bot]") or login in BOT_LOGINS


def ci_state(repo: str, sha: str) -> str | None:
    """head コミットの check-runs から failing / running / green を返す。読めなければ None。"""
    data = api(f"repos/{repo}/commits/{sha}/check-runs?per_page=100")
    if not isinstance(data, dict):
        return None
    runs = [r for r in data.get("check_runs") or [] if isinstance(r, dict)]
    if any(r.get("conclusion") in FAIL_CONCLUSIONS for r in runs):
        return "failing"
    if any(r.get("status") != "completed" for r in runs):
        return "running"
    return "green"


def has_human_commit(repo: str, number: int) -> bool | None:
    data = api(f"repos/{repo}/pulls/{number}/commits?per_page=100")
    if not isinstance(data, list):
        return None
    for c in data:
        if not isinstance(c, dict):
            continue
        author = c.get("author")
        if not is_bot(author.get("login") if isinstance(author, dict) else None):
            return True
    return False


def check(repo: str, number: int, untouched_days: int) -> dict[str, object]:
    url = f"https://github.com/{repo}/pull/{number}"
    res: dict[str, object] = {"repo": repo, "number": number, "url": url}

    def done(result: str, note: str, days: int = 0) -> dict[str, object]:
        res.update(result=result, note=note, untouched_days=days, escalate=days >= ESCALATE_DAYS)
        return res

    pr = api(f"repos/{repo}/pulls/{number}")
    if not isinstance(pr, dict):
        # 読めないときは日数を据え置く(読めないことを未着手と数えない)
        return done("unknown", "PR を取得できない(リポジトリへのアクセス権を確認)", untouched_days)
    if pr.get("merged_at"):
        return done("merged", f"{str(pr['merged_at'])[:10]} にマージ済み")
    if pr.get("state") == "closed":
        return done("closed", "マージされずにクローズ")

    head = pr.get("head")
    sha = head.get("sha") if isinstance(head, dict) else None
    state = ci_state(repo, sha) if isinstance(sha, str) else None
    if state is None:
        return done("unknown", "CI の状態を取得できない", untouched_days)
    if state == "green":
        return done("ci_green", "CI は通過。マージ待ち")
    if state == "running":
        return done("running", "CI 実行中")

    human = has_human_commit(repo, number)
    if human is None:
        return done("unknown", "CI 失敗中。コミット履歴を取得できない", untouched_days)
    if human:
        return done("in_progress", "CI 失敗中。bot 以外のコミットあり(対応中)")
    days = untouched_days + 1
    return done("untouched", f"CI 失敗のまま bot のコミットのみ({days} 日目)", days)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--input", required=True, help="委譲対象の JSON 配列")
    p.add_argument("--output", help="出力先(省略時は標準出力)")
    args = p.parse_args(argv)

    with open(args.input, encoding="utf-8") as f:
        targets = json.load(f)
    results = []
    for t in targets:
        days = t.get("untouched_days") or 0
        results.append(check(str(t["repo"]), int(t["number"]), int(days)))

    text = json.dumps(results, ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
