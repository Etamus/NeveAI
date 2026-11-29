"""Authorization boundaries for restoring a workbook from the active persisted branch."""
import unittest
from copy import deepcopy

from neveai.utils.document_edit_intent import macro_scope_question
from neveai.utils.middleware import (
    _clarified_workbook_attachment as recover,
    _LEGACY_SAP_REFUSAL,
    _LEGACY_WORKBOOK_QUESTION,
    _MAX_LEGACY_WORKBOOK_PAIRS,
)


REQUEST = "Melhore a macro de USE, s\u00f3 corrija as conex\u00f5es dela SAP e o caminho que ela faz"
FILE = {"id": "source", "name": "original.xlsb", "type": "file"}


def legacy(extended=False):
    question = _LEGACY_WORKBOOK_QUESTION.format(fmt="XLSB")
    texts = ["Melhore a macro por completo", question, REQUEST, _LEGACY_SAP_REFUSAL]
    if extended:
        texts += ["N\u00e3o entendi", question, "Corrija a conex\u00e3o SAP", _LEGACY_SAP_REFUSAL]
    branch = [dict(role="assistant" if i % 2 else "user", content=text) for i, text in enumerate([*texts, REQUEST])]
    branch[0]["files"] = [dict(FILE)]
    return branch


class WorkbookRetryTests(unittest.TestCase):
    def test_adaptive_reply_tracks_the_original_without_matching_prose(self):
        chain = legacy()[:3]
        chain[1].update(content="Podemos conversar primeiro.", _pending_document=FILE["id"])
        more = [dict(role="user", content="Ainda nao sei..."),
                dict(role="assistant", content="Sem pressa.")]
        self.assertEqual(recover(chain[:2] + more + chain[2:]), FILE)
        chain[1]["_pending_document"] = "different-id"
        self.assertIsNone(recover(chain[:2] + more + chain[2:]))

    def test_other_attachment_cuts_off_the_earlier_document(self):
        chain = legacy()[:3]
        chain[1].update(content="Tudo bem.", _pending_document=FILE["id"])
        other = [dict(role="user", content="Veja este.", files=[dict(FILE, id="other")]),
                 dict(role="assistant", content="Certo.")]
        self.assertIsNone(recover(chain[:2] + other + chain[2:]))

    def test_current_clarification_still_works(self):
        chain = legacy()[:3]
        chain[1]["content"] = macro_scope_question({"xlsb"})
        self.assertEqual(recover(chain), FILE)

    def test_retry_matches_same_named_scope(self):
        for extended in (True, False):
            chain = legacy(extended)
            chain[-1]["content"] = "Por favor, " + REQUEST
            self.assertEqual(recover(chain), FILE)

    def test_no_scope_inheritance(self):
        for extended in (True, False):
            for index in (2, -1):
                for text in ("Repita", "Corrija a conex\u00e3o SAP", REQUEST.replace("USE", "SUB"),
                             REQUEST.split(" e o caminho")[0], REQUEST + " e altere o backup"):
                    with self.subTest(extended=extended, index=index, text=text):
                        chain = legacy(extended)
                        chain[index]["content"] = text
                        self.assertIsNone(recover(chain))

    def test_neutral_wording_and_number_of_pairs_are_not_signatures(self):
        chain = legacy()
        chain[0]["content"] = "Preciso revisar a planilha."
        question = chain[1]["content"]
        for count in range(_MAX_LEGACY_WORKBOOK_PAIRS):
            retry = chain[:-1] + [dict(role="user", content="Pode explicar melhor?"),
                                  dict(role="assistant", content=question)] * count + chain[-1:]
            with self.subTest(count=count):
                self.assertEqual(recover(retry), FILE if 2 + count <= _MAX_LEGACY_WORKBOOK_PAIRS else None)

    def test_competing_named_attempt_is_a_barrier_even_after_a_match(self):
        chain = legacy()
        for different in (REQUEST.replace("USE", "SUB"), REQUEST.split(" e o caminho")[0]):
            other = [dict(role="user", content=different), dict(role="assistant", content=_LEGACY_SAP_REFUSAL)]
            self.assertIsNone(recover(chain[:2] + other + chain[2:]))
            self.assertIsNone(recover(chain[:-1] + other + chain[-1:]))

    def test_roles_attachments_and_assistant_signatures_are_boundaries(self):
        chain = legacy(True)
        for i in range(len(chain)):
            with self.subTest(i=i):
                mutations = [("role", "tool")]
                if i % 2:
                    mutations += [("content", "Outro assunto"), ("content", chain[i]["content"] + " Extra.")]
                for key, value in mutations:
                    altered = deepcopy(chain)
                    altered[i][key] = value
                    self.assertIsNone(recover(altered))
                if i:
                    altered = deepcopy(chain)
                    altered[i]["files"] = [dict(FILE, id="new")]
                    self.assertIsNone(recover(altered))
        self.assertIsNone(recover(chain[:-1] + [dict(role="user", content="Oi"),
                                                dict(role="assistant", content="Oi"), chain[-1]]))
        self.assertIsNone(recover(chain[2:]))
        altered = deepcopy(chain)
        altered[5]["content"] = _LEGACY_WORKBOOK_QUESTION.format(fmt="XLSM")
        self.assertIsNone(recover(altered))

    def test_requires_single_original_of_matching_format(self):
        for files in ([], [FILE, FILE], [dict(FILE, id="")], [dict(FILE, generated=True)], [dict(FILE, type="folder")],
                      [dict(FILE, name="book.xlsx")], [dict(FILE, name="other.xlsm")]):
            with self.subTest(files=files):
                chain = legacy()
                chain[0]["files"] = files
                self.assertIsNone(recover(chain))
