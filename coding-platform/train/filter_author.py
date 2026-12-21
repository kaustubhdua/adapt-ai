"""Keep only examples whose commit was authored by YOU (drops teammates, dependabot, bots).
  filter_author.py --in train/data/mine2 --out train/data/own --repos-root D:\\kd ai\\ai\\tmp\\repos --email you@example.com [--repo-map name=path ...]
Reads <in>.train.jsonl / <in>.valid.jsonl (mkdata.py output), writes <out>.train.jsonl / <out>.valid.jsonl.
Matches author email, case-insensitive. Repos not found under --repos-root need --repo-map name=path.
"""
import argparse, json, os, subprocess


def author_email(repo, sha):
    p = subprocess.run(["git", "-C", repo, "show", "-s", "--format=%ae", sha], capture_output=True, text=True)
    return p.stdout.strip().lower()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--repos-root", required=True)
    ap.add_argument("--email", action="append", required=True)
    ap.add_argument("--repo-map", action="append", default=[])
    a = ap.parse_args()
    emails = {e.lower() for e in a.email}
    paths = dict(m.split("=", 1) for m in a.repo_map)
    for split in ("train", "valid"):
        kept = dropped = 0
        with open(f"{a.out}.{split}.jsonl", "w", encoding="utf-8") as out:
            for line in open(f"{a.src}.{split}.jsonl", encoding="utf-8"):
                r = json.loads(line)
                name = r["meta"]["repo"]
                repo = paths.get(name) or os.path.join(a.repos_root, name)
                if author_email(repo, r["meta"]["commit"]) in emails:
                    out.write(line)
                    kept += 1
                else:
                    dropped += 1
        print(f"{split}: kept {kept}, dropped {dropped} (not authored by {sorted(emails)})")


if __name__ == "__main__":
    main()
