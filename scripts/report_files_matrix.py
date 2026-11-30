"""Read-only report for the end-to-end Files audit. Never infer success from a retry."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path


def report(directory, save=False):
    cases = json.loads((directory / "scenarios.json").read_text(encoding="utf-8"))
    attempts = defaultdict(list)
    for line in (directory / "attempts.jsonl").read_text(encoding="utf-8").splitlines():
        result = json.loads(line)
        attempts[result["id"]].append(result)
    totals = Counter()
    format_stats = []
    print("format total passed failed untested passed_after_failure")
    for fmt in dict.fromkeys(case["fmt"] for case in cases):
        counts = Counter()
        for case in (case for case in cases if case["fmt"] == fmt):
            rows = attempts.get(case["id"], ())
            counts["total"] += 1
            if not rows:
                counts["untested"] += 1
            elif rows[-1]["status"] != "pass":
                counts["failed"] += 1
            else:
                counts["passed"] += 1
                if any(row["status"] != "pass" for row in rows[:-1]):
                    counts["passed_after_failure"] += 1
        totals.update(counts)
        format_stats.append((fmt, counts))
        print(fmt, *(counts[key] for key in ("total", "passed", "failed", "untested", "passed_after_failure")))
    print("ALL", *(totals[key] for key in ("total", "passed", "failed", "untested", "passed_after_failure")))
    if save:
        lines = ["# Arquivos: auditoria de ponta a ponta", "",
                 "Cada cenário usa um anexo sintético em um chat descartável. Aprovação é do caso observado; "
                 "não é garantia para outros documentos. Famílias de operações se repetem com dados diferentes.",
                 "", "| Formato | Planejados | Aprovados | Reprovados | Não executados | Passaram após falha |",
                 "|---|---:|---:|---:|---:|---:|"]
        for fmt, counts in [*format_stats, ("Total", totals)]:
            lines.append("| " + " | ".join([fmt.upper(), *(str(counts[key]) for key in
                         ("total", "passed", "failed", "untested", "passed_after_failure"))]) + " |")
        issues = Counter(samples[-1].get("error") or samples[-1]["status"]
                         for samples in attempts.values() if samples and samples[-1]["status"] != "pass")
        if issues:
            lines.extend(["", "## Motivos de reprovação"])
            lines.extend(f"- {n}: {reason}" for reason, n in issues.most_common())
        lines.extend(["", "Pedidos e resultados esperados: [scenarios.json](scenarios.json). "
                      "Tentativas, respostas, arquivos entregues e tempos: [attempts.jsonl](attempts.jsonl).", ""])
        (directory/"resultado.md").write_text("\n".join(lines), encoding="utf-8")
    return int(bool(totals["failed"] or totals["untested"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    raise SystemExit(report(args.directory, args.save))
