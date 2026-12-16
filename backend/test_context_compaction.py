import asyncio
import ast
import copy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import AsyncMock

import httpx

from neveai.utils.context_compaction import ContextCompactor

ROOT = Path(__file__).resolve().parent


class CompactionRoutingTests(unittest.TestCase):
    def test_opt_in_is_local_strict_boolean_and_cannot_leak_from_custom_params(self):
        tree = ast.parse((ROOT / 'neveai/utils/middleware.py').read_text(encoding='utf-8'))
        function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'apply_params_to_form_data')
        scope = {'json': json, 'deep_update': lambda a, b: dict(a, **b)}
        exec(compile(ast.Module(body=[function], type_ignores=[]), 'real-parameter-routing', 'exec'), scope)
        for owner in ['llamacpp', 'openai', 'ollama']:
            for value in [True, False, 'true', 1, None]:
                for custom in [None, {}, {'context_compaction': True}]:
                    with self.subTest(owner=owner, value=value, custom=custom):
                        result = scope['apply_params_to_form_data'](
                            {'params': {'context_compaction': value, 'custom_params': custom, 'temperature': .4}},
                            {'owned_by': owner})
                        if owner == 'llamacpp':
                            self.assertIs(result['context_compaction'], value is True)
                        else:
                            self.assertNotIn('context_compaction', result)
                        self.assertEqual(result['temperature'], .4)

    def test_unsafe_integration_and_continuation_gates(self):
        tree = ast.parse((ROOT / 'neveai/routers/llamacpp.py').read_text(encoding='utf-8'))
        fn = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'generate_chat_completion')
        assignment = next(n for n in fn.body if isinstance(n, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == 'compaction_unsafe' for t in n.targets))
        def unsafe(form=None, metadata=None, response_format=None):
            scope = dict(form_data=form or {}, metadata=metadata or {}, response_format=response_format)
            exec(compile(ast.Module(body=[assignment], type_ignores=[]), 'real-compaction-gate', 'exec'), scope)
            return bool(scope['compaction_unsafe'])
        self.assertFalse(unsafe())
        self.assertTrue(unsafe({'continue_response': True}))
        self.assertTrue(unsafe(metadata={'continue_response': True}))
        self.assertTrue(unsafe({'tools': [{'type': 'function'}]}))
        self.assertTrue(unsafe(response_format={'type': 'json_object'}))
        self.assertTrue(unsafe(metadata={'files': [{'id': 'attachment'}]}))
        self.assertTrue(unsafe(metadata={'tool_ids': ['tool']}))
        self.assertTrue(unsafe(metadata={'coding_review': {'recovery_target': {'name':'index.html'}}}))
        for feature in ['web_search', 'deep_search', 'file_generation', 'code_execution',
                        'stable_diffusion', 'video_generation', 'music_generation']:
            self.assertTrue(unsafe(metadata={'features': {feature: True}}))
            self.assertFalse(unsafe(metadata={'features': {feature: False}}))


class CompactionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = ContextCompactor()
        self.messages = [{"role": "system", "content": "Exact system instruction"}]
        for i in range(5):
            self.messages += [
                {"role": "user", "content": f"Keep literal instruction {i}: MAGENTA_873"},
                {"role": "assistant", "content": (f"Answer {i}. " * 700)},
            ]
        self.messages.append({"role": "user", "content": "Continue with all constraints"})
        self.summarize = AsyncMock(return_value="All constraints retained. MAGENTA_873. Price 37.")

    async def count(self, messages):
        return sum(len(m['content']) // 4 + 8 for m in messages)

    async def run_compact(self, **kwargs):
        return await self.engine.compact(kwargs.pop('messages', self.messages), context_window=kwargs.pop('context_window', 8192),
            scope=kwargs.pop('scope', 'user:chat:model:session'), count=kwargs.pop('count', self.count),
            summarize=kwargs.pop('summarize', self.summarize), **kwargs)

    async def test_progress_only_when_entering_compaction_work(self):
        progress = AsyncMock()
        await self.run_compact(count=AsyncMock(return_value=100), on_work=progress)
        progress.assert_not_awaited()

        async def summarize(_, budget):
            progress.assert_awaited_once()
            return 'Keep MAGENTA_873.'

        result = await self.run_compact(summarize=summarize, on_work=progress)
        self.assertIsNot(result, self.messages)

    async def test_guided_session_preserves_attempts_and_uses_existing_summary_call(self):
        from neveai.utils.guided_learning import GUIDED_LEARNING_PROMPT
        self.messages[0]["content"] += "\n" + GUIDED_LEARNING_PROMPT
        self.messages[-3]["content"] = "My attempt: one fifth plus one fifth is two tenths."
        before = copy.deepcopy(self.messages)
        compacted = await self.run_compact()
        self.assertIsNot(compacted, self.messages)
        self.assertEqual(compacted[-3:], before[-3:])
        self.assertEqual(self.messages, before)
        self.summarize.assert_awaited_once()
        instruction = self.summarize.await_args.args[0][0]["content"]
        self.assertIn("last pending exercise", instruction)
        self.assertIn("actual attempt", instruction)

    async def test_preserves_all_instructions_latest_answers_and_original(self):
        before = copy.deepcopy(self.messages)
        compacted = await self.run_compact()
        self.assertIsNot(compacted, self.messages)
        self.assertEqual(self.messages, before)
        self.assertEqual([m for m in compacted if m['role'] != 'assistant'],
                         [m for m in before if m['role'] != 'assistant'])
        self.assertEqual(compacted[-4:], before[-4:])
        self.assertEqual([m['role'] for m in compacted], [m['role'] for m in before])
        self.assertLess(await self.count(compacted), await self.count(before) * .6)

    async def test_cache_and_isolation(self):
        await self.run_compact()
        await self.run_compact()
        self.assertEqual(self.summarize.await_count, 1)
        await self.run_compact(scope='other-user:chat:model:session')
        self.assertEqual(self.summarize.await_count, 2)
        await self.run_compact(scope='user:chat:model:new-load')
        self.assertEqual(self.summarize.await_count, 3)

    async def test_checkpoint_survives_append_but_not_branch_rewrite(self):
        first = await self.run_compact()
        extended = [*self.messages, {'role': 'assistant', 'content': 'New answer unchanged.'},
                    {'role': 'user', 'content': 'Go on.'}]
        second = await self.run_compact(messages=extended)
        self.assertEqual(second[:-3], first[:-1])
        self.assertEqual(second[-3:], extended[-3:])
        self.summarize.assert_awaited_once()
        other_branch = copy.deepcopy(extended)
        other_branch[2]['content'] += ' Different early answer.'
        await self.run_compact(messages=other_branch)
        self.assertEqual(self.summarize.await_count, 2)

    async def test_recalls_exact_older_text_without_changing_archive(self):
        self.messages[2]['content'] += '\nawait filter_ledger_v7({ limit: 37 });'
        self.messages[-1]['content'] = 'Qual era a chamada exata de filter_ledger_v7?'
        before = copy.deepcopy(self.messages)
        compacted = await self.run_compact()
        self.assertEqual(compacted[-1], before[-1])
        self.assertIn('await filter_ledger_v7({ limit: 37 });', compacted[2]['content'])
        self.assertEqual(compacted[2]['role'], 'assistant')
        self.assertNotIn('Relevant quotes from older assistant answers', str(compacted))
        self.assertEqual(self.messages, before)

    async def test_short_histories_never_infer(self):
        await self.run_compact(count=AsyncMock(return_value=100))
        self.summarize.assert_not_awaited()
        await self.run_compact(messages=self.messages[-4:])
        self.summarize.assert_not_awaited()

    async def test_structured_multimodal_and_continue_are_untouched(self):
        for changed in [dict(role='tool', content='result'),
                        dict(role='user', content=[{'type': 'text', 'text': 'attachment'}]),
                        dict(role='assistant', content='call', tool_calls=[]),
                        dict(role='assistant', content='continue this')]:
            messages = self.messages + [changed]
            self.assertIs(await self.run_compact(messages=messages), messages)
        self.summarize.assert_not_awaited()

    async def test_failures_and_bad_summaries_fall_back(self):
        # A still-usable request falls back unchanged; an oversized one has separate recovery tests.
        for message in self.messages:
            if message['role'] == 'assistant':
                message['content'] = message['content'][:6000]
        for summary in [None, '', ' ', '<think>hidden', '<details>reasoning']:
            self.assertIs(await self.run_compact(summarize=AsyncMock(return_value=summary)), self.messages)
        for error in [RuntimeError('unavailable'), TimeoutError('timeout')]:
            self.assertIs(await self.run_compact(summarize=AsyncMock(side_effect=error)), self.messages)
        self.assertIs(await self.run_compact(count=AsyncMock(side_effect=RuntimeError('unsupported template'))), self.messages)

    async def test_insufficient_saving_and_input_too_large(self):
        count = AsyncMock(side_effect=[7000, 1000, 6900])
        self.assertIs(await self.run_compact(count=count), self.messages)
        self.engine = ContextCompactor()
        summary = AsyncMock()
        self.assertIs(await self.run_compact(count=AsyncMock(side_effect=[8000, 8000]), summarize=summary), self.messages)
        summary.assert_not_awaited()

    async def test_cancellation_propagates(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_compact(summarize=AsyncMock(side_effect=asyncio.CancelledError()))

    async def test_complete_internal_reasoning_never_enters_summary(self):
        compacted = await self.run_compact(summarize=AsyncMock(return_value='<think>Internal only</think>Keep MAGENTA_873.'))
        self.assertNotIn('Internal only', str(compacted))
        self.assertIn('Keep MAGENTA_873.', str(compacted))

    async def test_cache_is_bounded_and_does_not_retain_transcripts(self):
        for i in range(40):
            await self.run_compact(scope=f'user:chat:{i}')
        self.assertEqual(len(self.engine._cache), 32)
        self.assertTrue(all(isinstance(value, str) for value in self.engine._cache.values()))
        self.assertNotIn('Answer 0.', str(self.engine._cache))

    def overflow(self):
        return [
            {'role': 'system', 'content': 'Keep project constraints.'},
            {'role': 'developer', 'content': 'Do not invent identifiers.'},
            {'role': 'user', 'content': 'The file name must remain ledger.html.'},
            {'role': 'assistant', 'content': ('Old unrelated event. ' * 1250) + '\nawait filter_ledger_v7({ limit: 37 });\n'},
            {'role': 'user', 'content': 'Which fallback did we pick?'},
            {'role': 'assistant', 'content': 'Use the local cache.'},
            {'role': 'user', 'content': 'Show the exact call for filter_ledger_v7.'},
        ]

    async def test_recovers_with_two_answers_and_preserves_recent_turn_and_exact_reference(self):
        chat = self.overflow()
        saved = copy.deepcopy(chat)
        progress = AsyncMock()
        result = await self.run_compact(messages=chat, context_window=4096, on_work=progress)
        self.assertGreater(await self.count(chat), 4096)
        self.assertLess(await self.count(result), 4096 - 819)
        self.assertEqual(result[:2], chat[:2])
        self.assertEqual(result[-3:], chat[-3:])
        self.assertIn('ledger.html', str(result))
        self.assertIn('await filter_ledger_v7({ limit: 37 });', str(result))
        self.assertEqual(chat, saved)
        self.summarize.assert_awaited_once()
        self.assertNotIn('Old unrelated event. ' * 500, str(self.summarize.await_args.args[0]))
        progress.assert_awaited_once()

    async def test_summary_failure_or_truncation_uses_verified_exact_excerpts(self):
        for outcome in [AsyncMock(return_value=None), AsyncMock(side_effect=TimeoutError()),
                        AsyncMock(return_value='x' * 18000)]:
            with self.subTest(outcome=outcome):
                result = await self.run_compact(messages=self.overflow(), context_window=4096, summarize=outcome)
                self.assertLess(await self.count(result), 3277)
                self.assertIn('await filter_ledger_v7({ limit: 37 });', str(result))
                self.assertNotIn('"summary"', str(result))

    async def test_giant_recent_pair_can_be_archived_and_small_windows_stay_usable(self):
        chat = self.overflow()
        chat[-2]['content'] = 'Detailed technical output. ' * 2500
        result = await self.run_compact(messages=chat, context_window=1024, summarize=AsyncMock(return_value=None))
        self.assertLess(await self.count(result), 1024 - 256)
        self.assertEqual(result[:2], chat[:2])
        self.assertEqual(result[-1], chat[-1])

    async def test_recovery_never_truncates_the_current_message_when_it_alone_is_too_large(self):
        chat = self.overflow()
        chat[-1]['content'] *= 1000
        progress = AsyncMock()
        self.assertIs(await self.run_compact(messages=chat, on_work=progress), chat)
        self.summarize.assert_not_awaited()
        progress.assert_not_awaited()

    async def test_recovery_propagates_cancellation(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_compact(messages=self.overflow(), context_window=4096,
                                   summarize=AsyncMock(side_effect=asyncio.CancelledError()))

    async def test_near_limit_checkpoint_failure_does_not_repeat_the_summary_call(self):
        chat = self.overflow()
        chat[-1:-1] = [{'role': 'user', 'content': 'Which cache?'}, {'role': 'assistant', 'content': 'The local cache.'}]
        # Force the same failing checkpoint into a full 8K request, leaving its input small enough.
        chat[-2]['content'] = 'Current material. ' * 750
        summary = AsyncMock(return_value=None)
        result = await self.run_compact(messages=chat, context_window=8192, summarize=summary)
        self.assertGreater(await self.count(chat), 8192)
        self.assertLess(await self.count(result), 8192 - 1638)
        summary.assert_awaited_once()


class LiveRecoveryTest(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(os.getenv('NEVE_TEST_RECOVERY_PORT'), 'Requires an idle local llama.cpp model')
    async def test_real_runtime_accepts_recovered_request_and_finds_exact_value(self):
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{os.environ['NEVE_TEST_RECOVERY_PORT']}",
                                     trust_env=False, timeout=30) as client:
            slots = (await client.get('/slots')).raise_for_status().json()
            if not slots or any(slot['is_processing'] for slot in slots):
                self.skipTest('Local model is busy')
            window = slots[0]['n_ctx']
            self.assertTrue(4096 <= window <= 32768, 'Use a small context for the overflow fixture')
            template = {'enable_thinking': False}

            async def count(messages):
                formatted = (await client.post('/apply-template', json={'messages': messages, 'add_generation_prompt': True,
                                                                        'chat_template_kwargs': template})).raise_for_status().json()
                tokens = (await client.post('/tokenize', json={'content': formatted['prompt'], 'add_special': True,
                                                               'parse_special': True})).raise_for_status().json()
                return len(tokens['tokens'])

            messages = [
                {'role': 'system', 'content': 'Responda em portugues, sem inventar fatos.'},
                {'role': 'user', 'content': 'Registre o identificador da tela de auditoria.'},
                {'role': 'assistant', 'content': 'Codigo confirmado: filtro_movimento = 7418.\n' +
                                                  'Registro auxiliar, sem alterar o codigo confirmado. ' * (window // 6)},
                {'role': 'user', 'content': 'Qual o valor exato de filtro_movimento? Responda apenas com o numero.'},
            ]
            saved = copy.deepcopy(messages)
            params = {'max_tokens': 12, 'temperature': 0, 'seed': 0, 'cache_prompt': False,
                      'chat_template_kwargs': template, 'thinking_budget_tokens': 0}
            before = await count(messages)
            self.assertGreater(before, window)
            rejected = await client.post('/v1/chat/completions', json={**params, 'messages': messages})
            self.assertEqual(rejected.status_code, 400)
            self.assertIn('exceed_context_size_error', rejected.text)
            recovered = await ContextCompactor().compact(messages, context_window=window, scope='live-test', count=count,
                                                         summarize=AsyncMock(return_value=None))
            after = await count(recovered)
            self.assertLess(after, window - min(4096, window // 5))
            self.assertEqual(recovered[-1], saved[-1])
            self.assertEqual(messages, saved)
            reply = (await client.post('/v1/chat/completions', json={**params, 'messages': recovered})).raise_for_status().json()
            self.assertEqual(reply['choices'][0]['message']['content'].strip(), '7418')
            print(f'Actual llama.cpp window: {window}; before: {before}; recovered: {after}; exact value retained')


if __name__ == '__main__':
    unittest.main()
