"""Compare recent llama.cpp requests, without reopening chat data."""
import argparse
import json
from collections import deque
from pathlib import Path


def recent(lines, source, ids):
    rows = {}
    order = deque()
    for line in lines:
        for kind in ("request", "result"):
            _, marker, raw = line.partition(f"llama.{kind} ")
            if not marker:
                continue
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(data, dict) or not isinstance(data.get("request"), str):
                continue
            key = data["request"]
            if kind == "result":
                if key in rows:
                    rows[key].update(data)
            elif key in ids or (not ids and data.get("source") == source):
                if len(order) == 2:
                    rows.pop(order.popleft(), None)
                order.append(key)
                rows[key] = data
    return [rows[key] for key in (ids or order) if key in rows]


def compare(a, b):
    yield f'{a["request"]} -> {b["request"]}'
    if a["load"] != b["load"]:
        yield "Carregamentos diferentes. As assinaturas de entrada só são comparáveis na mesma sessão do backend."
    yield "Entrada: " + ("idêntica" if a["input_hash"] == b["input_hash"] else "assinaturas diferentes")
    for group, default in (("sent", "padrão do runtime"), (None, "indisponível")):
        left, right = (row[group] if group else row for row in (a, b))
        for k in sorted((left.keys() | right.keys()) - {"input_hash", "request", "load", "sent"}):
            old, new = left.get(k, default), right.get(k, default)
            if old != new:
                yield f"{k}: {old} -> {new}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compara as duas últimas chamadas ao llama.cpp ou dois IDs.")
    parser.add_argument("ids", nargs="*")
    parser.add_argument("--source", default="chat", choices=["chat", "coding", "classifier", "compaction"])
    parser.add_argument("--log", type=Path, default=Path(__file__).resolve().parents[1] / "logs/backend.log")
    args = parser.parse_args()
    if len(args.ids) not in (0, 2):
        parser.error("Informe dois IDs ou nenhum.")
    try:
        with args.log.open(encoding="utf-8", errors="replace") as file:
            entries = recent(file, args.source, args.ids)
    except OSError as exc:
        parser.error(str(exc))
    if len(entries) != 2:
        parser.error("Não encontrei as duas chamadas no log.")
    print(*compare(*entries), sep="\n")
