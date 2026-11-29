"""Live opt-in: test a disposable XLSB conversation or --read-txt for a read-only TXT follow-up."""

import argparse
import json
import re
import tempfile
import threading
from pathlib import Path
from uuid import uuid4

if __package__:
    from . import e2e_macro_use as use
    from .test_tools_engines_live import Smoke, check, check_scope_clarification, visible_reply
else:
    import e2e_macro_use as use
    from test_tools_engines_live import Smoke, check, check_scope_clarification, visible_reply


class DialogueSmoke(Smoke):
    def __init__(self):
        self.model_turns = set()
        super().__init__()

    def receive(self, packet):
        event = packet.get("data") or {}
        data = event.get("data") or {}
        aid = packet.get("message_id")
        state = self.chats.get(packet.get("chat_id"))
        if state and aid == state["answer"] and event.get("type") == "chat:completion":
            if has_output_tokens(data) or any(
                (choice.get("delta") or {}).get("content") for choice in data.get("choices") or []
            ):
                self.model_turns.add(aid)
        super().receive(packet)


def has_output_tokens(message):
    usage = message.get("usage") or {}
    return any(isinstance(usage.get(key), (int, float)) and usage[key] > 0
               for key in ("output_tokens", "completion_tokens", "predicted_n"))


def chat_only(s, reply, known_files):
    check(not reply.get("files") and s.files == known_files, "Conversation unexpectedly produced a file")
    check(has_output_tokens(reply) or reply["id"] in s.model_turns,
          "No assistant-token usage or model text delta for this turn; cannot confirm LLM conversation")
    text = visible_reply(reply)
    check(text, "Empty conversational answer")
    return text


def run(s, fixture):
    before = fixture.read_bytes()
    f = s.upload("estoque-use-qa.xlsb", before, use.MIME)
    s.originals[f["id"]] = before
    known_files, previous_chats = set(s.files), set(s.chats)
    first = s.turn("macro conversation", use.FIRST, f)
    check_scope_clarification(first)
    check(s.files == known_files, "Clarification published a generated file event")
    chat, = set(s.chats) - previous_chats
    branch_point = first["id"]

    unsure = use.follow_up(s, chat, "Ainda n\u00e3o sei...")
    explanation = chat_only(s, unsure, known_files)
    check(re.sub(r"\W+", " ", explanation).strip() != re.sub(r"\W+", " ", visible_reply(first)).strip(),
          "Uncertainty just repeated the clarification")
    check(not re.search(r"\b(?:cole|colar|reenvie|envie de novo|paste|reupload)\b.{0,55}\b(?:codigo|arquivo|code|workbook)\b", explanation),
          "Uncertainty requested the source again: " + explanation[:300])

    geography = use.follow_up(s, chat, "Qual \u00e9 a capital do Canad\u00e1?")
    text = chat_only(s, geography, known_files)
    check(re.search(r"\b(?:ottawa|otawa|otava)\b", text) and
          not re.search(r"\b(?:macro[s]?|vba|sap|xlsb|planilha[s]?)\b", text),
          "Topic switch did not yield an independent geography answer: " + text[:300])

    marker = "Observatorio Boreal " + uuid4().hex[:10]
    document = use.follow_up(s, chat, f'Crie um novo documento TXT contendo apenas esta linha: "{marker}".')
    cards = document.get("files") or []
    check(len(cards) == 1 and cards[0].get("generated") is True, "Expected one fresh document")
    card = cards[0]
    check(card["id"] != f["id"] and Path(card["name"]).suffix.lower() == ".txt", "Not a new TXT")
    provenance = json.dumps([card.get("meta"), document.get("sources")], ensure_ascii=False)
    check(not (card.get("meta", {}).get("data") or {}).get("document_edit") and
          f["id"] not in provenance and f["name"] not in provenance, "New document inherited the XLSB")
    check(s.content(card["id"]).decode("utf-8-sig").strip() == marker, "Unexpected content in independent TXT")

    # A sibling of the uncertainty turn: no TXT or geography messages on this path, no new attachment.
    repair = use.follow_up(s, chat, use.SECOND, branch_at=branch_point)
    with tempfile.TemporaryDirectory(prefix="neve-sap-dialogue-") as tmp:
        use.verify_sap_answer(s, repair, f, before, fixture, Path(tmp) / "output.xlsb")
    check(fixture.read_bytes() == before, "Local fixture was modified")


def read_txt(s):
    marker = "LACRE-" + uuid4().hex[:16].upper()
    data = f"Inventario do deposito norte.\nCodigo do lacre: {marker}\n".encode("utf-8")
    upload = s.upload("inventario-qa.txt", data, "text/plain", process=True)
    fid = upload["id"]
    s.originals[fid] = data
    extracted = s.api("GET", f"/api/v1/files/{fid}/data/content").json()["content"]
    check(marker in extracted, "TXT was not processed; cannot test retrieval")

    # Seed a persisted first turn without running RAG there: no earlier answer or citation can leak the marker.
    root_prompt = "Guarde a referencia a este TXT para uma pergunta posterior. Somente leitura."
    uid, aid = uuid4().hex, uuid4().hex
    card = {key: upload[key] for key in ("type", "id", "name", "content_type")}
    first = dict(id=uid, role="user", parentId=None, childrenIds=[aid], content=root_prompt, files=[card], done=True)
    ack = dict(id=aid, role="assistant", parentId=uid, childrenIds=[], content="Recebido.", model=s.model, done=True)
    chat = s.api("POST", "/api/v1/chats/new", json={"chat": {
        "title": "Disposable read-only TXT follow-up", "models": [s.model], "messages": [first, ack],
        "history": {"currentId": aid, "messages": {uid: first, aid: ack}},
    }}).json()["id"]
    s.chats[chat] = {"answer": aid, "done": threading.Event(), "error": None}
    history = s.api("GET", "/api/v1/chats/" + chat).json()["chat"]["history"]
    question = "Qual e o codigo do lacre informado no TXT anterior? Responda no chat, sem criar nem alterar arquivos."
    check(marker.casefold() not in (json.dumps(history) + question).casefold(), "Marker already present in chat")
    known_files = set(s.files)
    answer = use.follow_up(s, chat, question, root_prompt=root_prompt)
    text = chat_only(s, answer, known_files)
    check(marker.casefold() in text, "Answer did not recover the marker from the TXT")
    check(any(src.get("source", {}).get("id") == fid and
              any(marker in passage for passage in src.get("document") or [])
              for src in answer.get("sources") or []), "Missing citation with original file ID and source passage")
    check(s.content(fid) == data, "Read-only follow-up changed the original TXT")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xlsb", type=Path, nargs="?", help="Existing USE/SAP workbook compatible with e2e_macro_use")
    parser.add_argument("--read-txt", action="store_true", help="Test only read-only retrieval of a prior TXT")
    parser.add_argument("--model", help="Already serving chat model; never switches models")
    args = parser.parse_args()
    if bool(args.xlsb) == args.read_txt:
        parser.error("Choose an XLSB fixture or --read-txt")
    if args.xlsb and (not args.xlsb.is_file() or args.xlsb.suffix.lower() != ".xlsb"):
        parser.error("Supply an existing USE/SAP .xlsb fixture")
    smoke = DialogueSmoke()
    try:
        smoke.connect(args.model)
        if args.read_txt:
            read_txt(smoke)
        else:
            run(smoke, args.xlsb)
    finally:
        errors = smoke.cleanup()
        check(not errors, "Cleanup failed: " + "; ".join(errors))
    print("PASS: TXT follow-up cited the original, recovered its marker and did not write a file." if args.read_txt
          else "PASS: clarification, LLM dialogue, topic switch, independent TXT and branched SAP repair.")


if __name__ == "__main__":
    main()
