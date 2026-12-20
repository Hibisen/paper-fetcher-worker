import argparse
import csv
import hashlib
import json
import re
from pathlib import Path


def find_csv() -> Path:
    for candidate in (Path("manifests/papers.csv"), Path("papers.csv")):
        if candidate.exists():
            return candidate
    raise FileNotFoundError("manifests/papers.csv (or papers.csv) not found")


def detect_mojibake(text: str) -> str | None:
    if "\ufffd" in text:
        return "replacement_char"
    jp_chars = len(re.findall(r"[\u3040-\u30ff\u4e00-\u9fff]", text))
    if len(text) >= 200 and jp_chars < 20:
        return "low_japanese_ratio"
    return None


def load_entries(target: Path) -> list[dict]:
    data = json.loads(target.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict) and isinstance(data.get("results"), list):
        return data["results"]
    if isinstance(data, dict) and data.get("paper_id"):
        return [
            {
                "paper_id": data["paper_id"],
                "cluster_id": data.get("cluster_id") or target.parent.name or "UNASSIGNED",
                "status": "ok",
                "payload": data,
            }
        ]
    return []


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("target", help="Report JSON or incoming paper JSON (or papers/incoming)")
    parser.add_argument("--min-chars", type=int, default=200)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    target = Path(args.target)
    if target.is_dir():
        entries = []
        for f in sorted(target.rglob("*.json")):
            entries.extend(load_entries(f))
    else:
        entries = load_entries(target)

    csv_path = find_csv()
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        rows = list(reader)

    row_by_id = {(r.get("paper_id") or "").strip(): r for r in rows}
    summary = {"promoted": 0, "quarantined": 0, "missing_incoming": 0}

    for entry in entries:
        pid = (entry.get("paper_id") or "").strip()
        cluster = (entry.get("cluster_id") or "UNASSIGNED").strip() or "UNASSIGNED"
        rep_status = (entry.get("status") or "").strip()
        if not pid:
            continue

        row = row_by_id.get(pid)
        expected_sha = ((row.get("expected_sha256") if row else "") or "").strip().lower()

        payload = entry.get("payload")
        if payload is None:
            incoming_path = Path("papers/incoming") / cluster / f"{pid}.json"
            if rep_status != "ok" or not incoming_path.exists():
                reason = rep_status if rep_status != "ok" else "missing_incoming_json"
                summary["missing_incoming" if not incoming_path.exists() else "quarantined"] += 1
                if row is not None:
                    row["status"] = f"quarantined:{reason}"
                print(f"[SKIP/Q] {pid} ({cluster}): {reason}")
                continue
            payload = json.loads(incoming_path.read_text(encoding="utf-8-sig"))

        text = payload.get("text") or ""
        actual_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        reported_sha = (payload.get("sha256") or "").strip().lower()

        reasons = []
        if len(text.strip()) < args.min_chars:
            reasons.append(f"short_text({len(text.strip())})")
        if reported_sha and reported_sha != actual_sha:
            reasons.append("payload_sha_mismatch")
        if expected_sha and expected_sha != actual_sha:
            reasons.append("expected_sha_mismatch")
        mojibake = detect_mojibake(text)
        if mojibake:
            reasons.append(mojibake)

        if reasons:
            reason_str = ",".join(reasons)
            summary["quarantined"] += 1
            quarantine_path = Path("papers/quarantine") / cluster / f"{pid}.json"
            if not args.dry_run:
                quarantine_path.parent.mkdir(parents=True, exist_ok=True)
                quarantine_path.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                if row is not None:
                    row["status"] = f"quarantined:{reason_str}"
            print(f"[QUARANTINE] {pid} ({cluster}): {reason_str}")
            continue

        promoted_path = Path("papers") / cluster / f"{pid}.json"
        summary["promoted"] += 1
        if not args.dry_run:
            promoted_path.parent.mkdir(parents=True, exist_ok=True)
            promoted_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            if row is not None:
                row["status"] = "fetched"
                row["expected_sha256"] = actual_sha
        print(f"[PROMOTE] {pid} ({cluster}) sha256={actual_sha[:12]}...")

    if not args.dry_run:
        with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    print(
        f"Done (dry_run={args.dry_run}): "
        f"promoted={summary['promoted']}, quarantined={summary['quarantined']}, "
        f"missing_incoming={summary['missing_incoming']}"
    )


if __name__ == "__main__":
    main()
