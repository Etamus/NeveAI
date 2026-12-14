"""Compare llama.cpp prefill and first-token latency, with the Neve compactor."""
import argparse
import asyncio
import json
from time import perf_counter

import httpx

from neveai.utils.context_compaction import ContextCompactor


async def measure(url):
    template = {"enable_thinking": False}
    async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=300) as client:
        async def count(messages):
            r = await client.post('/apply-template', json={"messages": messages, "add_generation_prompt": True,
                                                          "chat_template_kwargs": template})
            r.raise_for_status()
            r = await client.post('/tokenize', json={"content": r.json()["prompt"], "add_special": True, "parse_special": True})
            r.raise_for_status()
            return len(r.json()["tokens"])

        def payload(messages, budget, cache=True):
            return {"messages": messages, "chat_template_kwargs": template, "thinking_budget_tokens": 0,
                    "cache_prompt": cache, "max_tokens": budget, "temperature": 0, "seed": 0}

        async def summarize(messages, budget):
            r = await client.post('/v1/chat/completions', json=payload(messages, budget))
            r.raise_for_status()
            choice = r.json()["choices"][0]
            return choice["message"]["content"] if choice["finish_reason"] == "stop" else None

        async def sample(messages, cache):
            first = None
            stats = {}
            start = perf_counter()
            async with client.stream('POST', '/v1/chat/completions', json={
                **payload(messages, 12, cache), "stream": True, "stream_options": {"include_usage": True},
            }) as r:
                r.raise_for_status()
                async for line in r.aiter_lines():
                    if not line.startswith('data: ') or line.endswith('[DONE]'):
                        continue
                    packet = json.loads(line[6:])
                    if 'error' in packet:
                        raise RuntimeError(packet['error'])
                    for choice in packet.get('choices', []):
                        if first is None and any(choice.get('delta', {}).get(k) for k in ('content', 'reasoning_content')):
                            first = perf_counter() - start
                    for key in ('usage', 'timings'):
                        if packet.get(key):
                            stats[key] = packet[key]
            assert first is not None
            return {"first_token_seconds": round(first, 3), **stats}

        subjects = ['rotas impressas', 'ficha tecnica', 'mapa de perigo', 'caixas seladas', 'arquivo local', 'efeitos acusticos', 'telas de cadastro']
        chat = [{"role": "system", "content": "Ajude a organizar especificacoes do simulador. Preserve identificadores literais e valores confirmados."}]
        for index, subject in enumerate(subjects):
            chat.append({"role": "user", "content": f"Detalhe a tarefa {index + 1}: {subject}. Os codigos sao fixos para esta conversa."})
            chat.append({"role": "assistant", "content": '\n'.join(
                f'{item + 1}. Em {subject}, o registro {index:02d}-{item:03d} guarda a regra de validacao, '
                f'a prioridade {item % 7}, o limite {37 + item}, a unidade e a rota de verificacao. '
                'A equipe deve preservar o identificador quando revisar a etapa.' for item in range(18))})
        chat[2]['content'] += '\nIdentificador NEVE_ROUTE_Q17: a unidade confirmada foi quilometros.'
        chat.append({"role": "user", "content": "Qual a unidade para NEVE_ROUTE_Q17? Responda em uma palavra."})
        window = 8192
        compactor = ContextCompactor()

        async def compact(messages):
            before = perf_counter()
            result = await compactor.compact(messages, context_window=window, scope='benchmark:isolated', count=count, summarize=summarize)
            return result, round(perf_counter() - before, 3)

        full_count = await count(chat)
        draft, initial = await compact(chat)
        if draft is chat:
            raise RuntimeError(f'Benchmark prompt did not compact: {full_count=} window={window}')
        compact_count = await count(draft)
        cold_full = await sample(chat, False)
        # Prime the original prefix before its follow-up. The cold sample populated the slot.
        followup = [*chat, {"role": "assistant", "content": "Quilometros."},
                    {"role": "user", "content": "Confira de novo a unidade NEVE_ROUTE_Q17."}]
        warm_full = await sample(followup, True)
        cold_compact = await sample(draft, False)
        followup_compact, reuse = await compact(followup)
        warm_compact = await sample(followup_compact, True)
        print(json.dumps(dict(full_tokens=full_count, compact_tokens=compact_count,
                              followup_full_tokens=await count(followup), followup_compact_tokens=await count(followup_compact),
                              initial_preparation_seconds=initial, reuse_preparation_seconds=reuse,
                              cold_full=cold_full, cold_compact=cold_compact, warm_full=warm_full, warm_compact=warm_compact), indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', required=True)
    asyncio.run(measure(parser.parse_args().url))
