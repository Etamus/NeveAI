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


class InlineClipboardTests(unittest.TestCase):
    def setUp(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from neveai.utils import middleware

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "original.txt"
        self.dashboard = "  <html>\r\n" + "".join(f"  <section>{i}</section>\r\n" for i in range(2428)) + "</html>\n"
        path.write_bytes(self.dashboard.encode())
        self.ref = {"id": "paste", "pastedText": True, "type": "file"}
        owner = SimpleNamespace(id="owner")
        record = SimpleNamespace(path=str(path), filename="Texto colado.txt", data={"content": "indexed"})
        db = patch.object(middleware.Files, "get_file_by_id_and_user_id",
                          side_effect=lambda fid, uid: record if (fid, uid) == ("paste", "owner") else None)
        storage = patch.object(middleware.Storage, "get_file", side_effect=lambda p: p)
        self.lookup = db.start()
        storage.start()
        self.addCleanup(db.stop)
        self.addCleanup(storage.stop)
        self.apply = lambda messages, parent=None: middleware._inline_clipboard_turns(messages, parent, owner)

    def test_long_dashboard_equals_direct_input(self):
        for instruction in ("Melhore esse dash visualmente", ""):
            message = {"role": "user", "content": instruction}
            ordinary = {"type": "file", "id": "pdf"}
            consumed = self.apply([message], {"files": [self.ref, ordinary, self.ref]})
            self.assertEqual(consumed, {"paste"})
            self.assertEqual(message["content"], (instruction + "\n\n" if instruction else "") + self.dashboard)

    def test_history_and_multimodal_followup(self):
        image = {"type": "image_url", "image_url": {"url": "local"}}
        msgs = [{"role": "user", "files": [self.ref], "content": [{"type": "text", "text": "Veja"}, image]},
                {"role": "assistant", "content": "OK"}, {"role": "user", "content": "E as cores?"}]
        self.apply(msgs)
        self.assertEqual(msgs[0]["content"], [{"type": "text", "text": "Veja\n\n" + self.dashboard}, image])
        self.assertEqual(msgs[-1]["content"], "E as cores?")

    def test_focused_retrieval_and_normal_file_are_unchanged(self):
        message = {"role": "user", "content": "Resumo", "files": [
            {**self.ref, "_contextManuallySet": True}, {"id": "pdf", "type": "file", "name": "Texto colado.txt"}]}
        self.assertEqual(self.apply([message]), set())
        self.lookup.assert_not_called()
        self.assertEqual(message["content"], "Resumo")

    def test_inaccessible_paste_does_not_silently_send_empty_prompt(self):
        with self.assertRaises(ValueError):
            self.apply([{"role": "user", "content": "", "files": [{**self.ref, "id": "unowned"}]}])


if __name__ == "__main__":
    unittest.main()
