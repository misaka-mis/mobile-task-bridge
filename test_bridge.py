import contextlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from bridge import DemoService, dispatch, fake_comment, init_db, repo_is_private, scan

class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        init_db(self.db)
        self.svc = DemoService()

    def scan(self):
        scan(self.db, self.svc, "test", 123)

    def test_old_duplicate_and_other_sender(self):
        self.svc.inbox = [fake_comment(1, 123, "DSH_PING old")]
        self.scan()
        self.svc.inbox += [fake_comment(2, 456, "DSH_PING denied"),
                           fake_comment(3, 123, "DSH_PING same"),
                           fake_comment(4, 123, "DSH_PING same")]
        self.scan()
        self.scan()
        self.assertEqual(self.svc.sent, ["DSH_PONG same"])

    def test_already_replied_remote(self):
        self.scan()
        self.svc.inbox = [fake_comment(1, 123, "DSH_PING retry"),
                          fake_comment(2, self.svc.actor, "DSH_PONG retry")]
        self.scan()
        self.assertEqual(self.svc.sent, [])

    def test_retry_after_post_error(self):
        self.scan()
        self.svc.inbox = [fake_comment(1, 123, "DSH_PING retry")]
        post = self.svc.reply
        def fail(_):
            raise OSError()
        self.svc.reply = fail
        with self.assertRaises(OSError):
            self.scan()
        self.svc.reply = post
        self.scan()
        self.assertEqual(self.svc.sent, ["DSH_PONG retry"])

    def test_edits_not_accepted(self):
        self.scan()
        c = fake_comment(1, 123, "DSH_PING edited")
        c["updated_at"] = "different"
        self.svc.inbox = [c]
        self.scan()
        self.assertEqual(self.svc.sent, [])

    def test_exact_whitelist(self):
        for body in ["DSH_TASK a", "DSH_PING a PDF_COUNT_TODAY", "DSH_CHAT a b c",
                     "DSH_PING a\n", "DSH_PING ;id", "DSH_PING 非", "DSH_TASK a PDF_COUNT_TODAY",
                     "DSH_PING " + "a"*65]:
            with self.subTest(body=body):
                self.assertIsNone(dispatch(body,None))

    def test_pdf_count_no_contents_no_recursion(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d/"test.PDF").touch()
            (d/"folder.pdf").mkdir()
            (d/"folder.pdf"/"inside.pdf").touch()
            self.assertEqual(dispatch("DSH_TASK q PDF_COUNT_TODAY",d),("q","DSH_RESULT q 1"))
            self.assertEqual(dispatch("DSH_TASK q PDF_COUNT_TODAY",d/"missing"),("q","DSH_ERROR q NO_ACCESS"))

    def test_private_repo_only(self):
        self.assertTrue(repo_is_private({"private":True,"visibility":"private","full_name":"A/b"},"a/b"))
        self.assertFalse(repo_is_private({"private":False,"visibility":"public","full_name":"a/b"},"a/b"))
        self.assertFalse(repo_is_private({"private":True,"visibility":"private","full_name":"other/b"},"a/b"))

if __name__ == "__main__":
    unittest.main()
