"""Exercise the actual attachment extraction function without changing user chats."""
import ast
import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
import unittest


class ChatAttachmentContextTests(unittest.IsolatedAsyncioTestCase):
    async def test_branch_order_and_access_control(self):
        from neveai.retrieval.utils import get_sources_from_items
        from unittest.mock import patch
        chat = SimpleNamespace(id="source", user_id="owner", title="Source", chat={"history": {
            "currentId": "a2", "messages": {
                "u1": {"id": "u1", "role": "user", "content": "Remember cobalt-742", "parentId": None, "childrenIds": ["a1", "discarded"]},
                "a1": {"id": "a1", "role": "assistant", "content": "Stored", "parentId": "u1", "childrenIds": ["u2"]},
                "u2": {"id": "u2", "role": "user", "content": "Second", "parentId": "a1", "childrenIds": ["a2"]},
                "a2": {"id": "a2", "role": "assistant", "content": "Final", "parentId": "u2", "childrenIds": []},
                "discarded": {"id": "discarded", "role": "assistant", "content": "WRONG BRANCH", "parentId": "u1", "childrenIds": []},
            }}})
        for role, user_id, allowed in [("user", "owner", True), ("user", "other", False), ("admin", "admin", True)]:
            with patch("neveai.retrieval.utils.Chats.get_chat_by_id", return_value=chat):
                result = await get_sources_from_items(SimpleNamespace(), [{"type": "chat", "id": "source"}], ["question"], None, 3, None, 3, 0, 0, False, user=SimpleNamespace(role=role, id=user_id))
            self.assertEqual(bool(result), allowed)
            if allowed:
                text = result[0]["document"][0]
                self.assertNotIn("WRONG BRANCH", text)
                self.assertIn("cobalt-742", text)
                self.assertLess(text.index("Stored"), text.index("Second"))
                self.assertEqual(result[0]["source"]["id"], "source")


class PastedPromptTests(unittest.TestCase):
    def setUp(self):
        from neveai.utils.middleware import _apply_paste_only_turn
        self.apply = _apply_paste_only_turn
        self.file = {"id": "paste", "type": "file", "pastedText": True}
        self.source = {"source": self.file, "document": ["Create a garden.\nKeep the lighting soft."]}

    def test_only_paste_supplies_exact_user_prompt_once(self):
        messages = [{"role": "user", "content": ""}]
        remaining, displayed = self.apply(messages, [self.file], [self.source])
        self.assertEqual(messages[0]["content"], self.source["document"][0])
        self.assertEqual(remaining, [])
        self.assertEqual(displayed, [self.source])

    def test_mixed_sources_and_multimodal_input(self):
        image = {"type": "image_url", "image_url": {"url": "local"}}
        messages = [{"role": "user", "content": [image]}]
        second = {**self.file, "id": "other"}
        source2 = {"source": second, "document": ["Use this picture."]}
        pdf = {"source": {"id": "pdf"}, "document": ["Notes"]}
        remaining, displayed = self.apply(messages, [self.file, second], [self.source, pdf, source2])
        self.assertEqual(remaining, [pdf])
        self.assertEqual(displayed, [self.source, source2])
        self.assertEqual(messages[0]["content"], [
            {"type": "text", "text": self.source["document"][0] + "\n\nUse this picture."}, image
        ])

    def test_existing_question_old_paste_and_missing_content_are_not_replaced(self):
        for text, files, source in [
            ("Summarize this.", [self.file], self.source),
            (" ", [], self.source),
            ("", [{"id": "paste", "name": "Texto colado"}], self.source),
            ("", [self.file], {"source": self.file, "document": []}),
        ]:
            with self.subTest(text=text, files=files):
                messages = [{"role": "user", "content": text}]
                self.assertEqual(self.apply(messages, files, [source]), ([source], []))
                self.assertEqual(messages[0]["content"], text)


if __name__ == "__main__":
    unittest.main()
