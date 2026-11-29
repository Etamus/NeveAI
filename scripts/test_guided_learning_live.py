"""Opt-in tutor smoke on a running backend. Only synthetic, non-persisted messages."""
import re

import httpx


def main():
    with httpx.Client(base_url="http://127.0.0.1:8080", trust_env=False, timeout=900) as client:
        user = client.get("/api/v1/auths/").raise_for_status().json()
        client.headers["Authorization"] = "Bearer " + user["token"]

        def loaded():
            return sorted(m["id"] for m in client.get("/llamacpp/models").raise_for_status().json()["models"]
                          if m["is_loaded"])

        before = loaded()
        assert before, "Load a chat model before running the live lesson."
        model = before[0]
        messages = []
        try:
            for prompt in ("Quero aprender a somar fracoes. De uma pista curta para 1/2 + 1/4, sem resolver.",
                           "Acho que deu 2/6; somei os numeros de cima e os de baixo. Onde errei?",
                           "Agora quero a resposta completa com explicacao, sem mais perguntas."):
                messages.append({"role": "user", "content": prompt})
                reply = client.post("/api/chat/completions", json={
                    "model": model, "features": {"guided_learning": True}, "stream": False, "messages": messages,
                }).raise_for_status().json()
                assert reply["model"] == model
                answer = reply["choices"][0]["message"]["content"].strip()
                assert len(answer) > 25, reply
                print(answer, flush=True)
                messages.append({"role": "assistant", "content": answer})
            assert re.search(r"3\s*/\s*4|\\(?:d?frac)\{3\}\{4\}|¾|tr[eê]s quartos", answer, re.I)
            assert "?" not in answer, "Another check question after an explicit opt-out"
        finally:
            assert before == loaded(), "Chat model residency changed during smoke"


if __name__ == "__main__":
    main()
