import unittest, tempfile, sqlite3
from pathlib import Path
from website import create


class Reader(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "site.db"
        self.app = create(self.db)
        self.client = self.app.test_client()

    def post(self, url, **data):
        return self.client.post(url, data=data, headers={"Origin": "http://localhost"})

    def rows(self, query):
        db = sqlite3.connect(self.db)
        try:
            return db.execute(query).fetchall()
        finally:
            db.close()

    def test_routes(self):
        for lang in ("fr", "en"):
            for path in (
                "",
                "articles",
                "archives",
                "issues/1",
                "stories/parley",
                "about",
                "privacy",
                "feed.xml",
            ):
                r = self.client.get(f"/{lang}/" + path)
                self.assertEqual(r.status_code, 200, path)
        self.assertEqual(self.client.get("/en/stories/fake").status_code, 404)
        self.assertNotIn(
            b"<script>bad", self.client.get("/en/articles?q=<script>bad").data
        )
        self.assertEqual(self.client.get("/desk").status_code, 404)

    def test_optin(self):
        self.assertEqual(self.post("/en/subscribe", email="bad").status_code, 400)
        for _ in range(2):
            self.post("/en/subscribe", email="User@example.com")
        self.assertEqual(
            self.rows("select email,active from readers"), [("user@example.com", 0)]
        )
        self.assertEqual(self.rows("select count(*) from mail"), [(1,)])
        token = self.rows("select token from readers")[0][0]
        self.client.get("/en/confirm/" + token)
        self.assertEqual(self.rows("select active from readers"), [(0,)])
        self.post("/en/confirm/" + token)
        self.assertEqual(self.rows("select active from readers"), [(1,)])
        self.post("/en/unsubscribe/" + token)
        self.assertFalse(self.rows("select * from readers"))
        self.assertFalse(self.rows("select * from mail"))

    def test_editor(self):
        self.client = create(self.db, editor=True).test_client()
        self.assertEqual(self.client.post("/desk/issue").status_code, 403)
        self.assertEqual(
            self.post("/desk/issue", slug=["parley"], en="Two", fr="Deux").status_code,
            303,
        )
        self.assertIn(b"Two", self.client.get("/en/issues/2").data)

    def test_delivery(self):
        from delivery import send
        from website import connect
        from unittest.mock import Mock

        db = connect(self.db)
        self.addCleanup(db.close)
        self.client = create(self.db, editor=True).test_client()
        self.post("/fr/subscribe", email="reader@example.org")
        self.assertIn(b"/fr/confirm/", self.client.get("/desk/mail/1").data)
        token = self.rows("select token from readers")[0][0]
        self.post("/fr/confirm/" + token)
        self.post("/desk/queue/1")
        self.post("/desk/queue/1")
        smtp = Mock()
        for _ in range(2):
            send(db, smtp, "https://example.org", "letters@example.org")
        smtp.send_message.assert_called_once()
        html = smtp.send_message.call_args.args[0].get_body(("html",)).get_content()
        self.assertIn("Allô", html)
        self.assertIn("/fr/unsubscribe/", html)
        self.assertEqual(self.client.get("/desk?edit=parley").status_code, 200)
