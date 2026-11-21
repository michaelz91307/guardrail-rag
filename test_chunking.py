import unittest

from chunking import MAX_TOKENS, chunk_text, count_tokens, doc_chunks
from schema import Doc

PARAGRAPH = ("The gateway returned intermittent 502 errors for tenants in us-east after the "
             "rollout of build 4.12. Retries succeeded after a few seconds, but the error rate "
             "stayed above the alert threshold for most of the afternoon while traffic was high.")


def ticket_text(target_tokens):
    """Paragraphs separated by blank lines, about target_tokens tokens long."""
    paras = []
    while count_tokens("\n\n".join(paras)) < target_tokens:
        paras.append(f"Note {len(paras) + 1}. {PARAGRAPH}")
    return "\n\n".join(paras)


class CountTokensTest(unittest.TestCase):
    def test_short_text_is_not_padded(self):
        self.assertLessEqual(count_tokens("hello"), 3)

    def test_long_text_is_not_truncated(self):
        self.assertGreater(count_tokens(" ".join(["word"] * 600)), 500)


class ChunkTextTest(unittest.TestCase):
    def test_median_ticket_yields_four_or_five_chunks(self):
        text = ticket_text(877)
        self.assertTrue(860 <= count_tokens(text) <= 920)
        self.assertIn(len(chunk_text("Gateway 502s in us-east", text)), (4, 5))

    def test_every_chunk_fits_and_starts_with_the_title(self):
        title = "Gateway 502s in us-east"
        long_sentence = " ".join(["overflow"] * 500)
        for c in chunk_text(title, ticket_text(1500) + "\n\n" + long_sentence):
            self.assertLessEqual(count_tokens(c), MAX_TOKENS)
            self.assertTrue(c.startswith(title + "\n"))

    def test_text_is_kept_in_order_without_loss(self):
        text = ticket_text(900)
        joined = " ".join(c.split("\n", 1)[1] for c in chunk_text("T", text))
        self.assertEqual(joined.split(), text.split())

    def test_short_text_is_one_chunk(self):
        self.assertEqual(chunk_text("T", "short body"), ["T\nshort body"])

    def test_empty_text_is_the_title(self):
        self.assertEqual(chunk_text("T", ""), ["T"])

    def test_a_huge_title_still_leaves_room_for_the_body(self):
        title = " ".join(["title"] * 400)
        chunks = chunk_text(title, ticket_text(400))
        self.assertTrue(all(count_tokens(c) <= MAX_TOKENS for c in chunks))
        self.assertLess(len(chunks), 20)


class DocChunksTest(unittest.TestCase):
    def test_every_chunk_carries_the_document_metadata(self):
        doc = Doc("uuid-1", "Gateway 502s", ticket_text(900),
                  {"source": "jira", "doc_id": "uuid-1", "cite": "SUP-1", "customers": ["acme"]})
        rows = doc_chunks(doc)
        self.assertGreater(len(rows), 1)
        self.assertEqual([r[0] for r in rows], [f"uuid-1#{n}" for n in range(len(rows))])
        for n, (_, text, md) in enumerate(rows):
            self.assertTrue(text.startswith("Gateway 502s\n"))
            self.assertEqual(md, dict(doc.metadata, chunk=n, chunks=len(rows)))


if __name__ == "__main__":
    unittest.main()
