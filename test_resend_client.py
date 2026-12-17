import base64
import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from resend_client import ResendClient, sign_token, verify_token


EMAIL = "reader+news@example.org"


class TokenTests(unittest.TestCase):
    def setUp(self):
        self.token = sign_token(EMAIL, "fr", "advanced", "secret", now=100)

    def test_confirm_at_expiry(self):
        payload, signature = self.token.split(".")
        self.assertNotIn("=", self.token)
        self.assertEqual(len(signature), 43)
        self.assertEqual(json.loads(base64.urlsafe_b64decode(payload + "==")),
                         {"e": EMAIL, "l": "fr", "v": "advanced", "a": "confirm", "x": 172900})
        self.assertEqual(verify_token(self.token, "secret", "confirm", now=172900),
                         {"email": EMAIL, "lang": "fr", "level": "advanced", "action": "confirm"})

    def test_invalid(self):
        payload, signature = self.token.split(".")
        for token in (None, "", ".", "bad", self.token + ".", "é." + signature,
                      payload + ".é", "x" + self.token, self.token + "x"):
            with self.subTest(token=token):
                self.assertIsNone(verify_token(token, "secret", now=100))
        self.assertIsNone(verify_token(self.token, "wrong", now=100))
        self.assertIsNone(verify_token(self.token, "secret", "unsubscribe", now=100))
        self.assertIsNone(verify_token(self.token, "secret", now=172901))

    def test_fractional_clock(self):
        token = sign_token(EMAIL, "en", "all", "secret", ttl_seconds=1, now=10.5)
        self.assertIsNotNone(verify_token(token, "secret", now=11.5))
        self.assertIsNone(verify_token(token, "secret", now=11.6))

    def test_permanent_unsubscribe(self):
        token = sign_token(EMAIL, "en", "all", b"key", "unsubscribe", None, now=0)
        self.assertEqual(verify_token(token, b"key", "unsubscribe", now=10**12)["email"], EMAIL)
        self.assertIsNone(verify_token(token, b"key", "confirm", now=0))


def response(body):
    return io.BytesIO(json.dumps(body).encode())


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.opener = Mock(return_value=response({"id": "abc"}))
        self.client = ResendClient("key", audience_id="aud", opener=self.opener)

    def request_body(self, method, path, index=0):
        args, kwargs = self.opener.call_args_list[index]
        request, = args
        self.assertEqual(kwargs, {"timeout": 10})
        self.assertEqual(request.method, method)
        self.assertEqual(request.full_url, "https://api.resend.com" + path)
        self.assertEqual(request.get_header("Authorization"), "Bearer key")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(request.get_header("User-agent"), "SlopLetter/1.0")
        return json.loads(request.data) if request.data is not None else None

    def test_email(self):
        headers = {"List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
        result = self.client.send_email(EMAIL, "Hi", "<p>Hello</p>", "Hello", headers)
        self.assertEqual(result, {"id": "abc"})
        self.assertEqual(self.request_body("POST", "/emails"), {
            "from": "Slop Letter <hello@slopletter.com>", "to": [EMAIL],
            "subject": "Hi", "html": "<p>Hello</p>", "text": "Hello", "headers": headers,
        })

    def test_batch(self):
        self.assertEqual(self.client.send_batch([]), [])
        self.opener.assert_not_called()
        self.opener.side_effect = [response({"data": []}) for _ in range(3)]
        messages = [{"to": [EMAIL], "subject": str(i), "text": "Hi"} for i in range(201)]
        messages[0]["from"] = "custom@example.org"
        self.assertEqual(len(self.client.send_batch(messages)), 3)
        chunks = [self.request_body("POST", "/emails/batch", i) for i in range(3)]
        self.assertEqual([len(chunk) for chunk in chunks], [100, 100, 1])
        self.assertEqual([m for chunk in chunks for m in chunk],
                         [{"from": self.client.from_email, **m} for m in messages])
        self.assertNotIn("from", messages[1])

    def test_upsert(self):
        self.client.upsert_contact(EMAIL, "fr", "beginner")
        self.assertEqual(self.request_body("POST", "/audiences/aud/contacts"), {
            "email": EMAIL, "first_name": "fr", "last_name": "beginner", "unsubscribed": False,
        })

    def test_unsubscribe(self):
        self.client.unsubscribe_contact(EMAIL)
        path = "/audiences/aud/contacts/reader%2Bnews%40example.org"
        self.assertEqual(self.request_body("PATCH", path), {"unsubscribed": True})

    def test_list_active_contacts(self):
        self.opener.side_effect = [
            response({"has_more": True, "data": [
                {"email": EMAIL, "first_name": " FR ", "last_name": "Practitioner"},
                {"email": "removed@example.org", "unsubscribed": True, "id": "end"},
            ]}),
            response({"data": [
                {"email": "NEW@example.org", "first_name": "de", "last_name": "unknown"},
                {"email": "other@example.org", "last_name": None},
            ]}),
        ]
        self.assertEqual(self.client.list_active_contacts(), [
            {"email": EMAIL, "lang": "fr", "level": "practitioner"},
            {"email": "new@example.org", "lang": "en", "level": "all"},
            {"email": "other@example.org", "lang": "en", "level": "all"},
        ])
        self.assertIsNone(self.request_body("GET", "/audiences/aud/contacts"))
        self.assertIsNone(self.request_body("GET", "/audiences/aud/contacts?after=end", 1))

    @patch.dict(os.environ, {}, clear=True)
    def test_from_env(self):
        self.assertIsNone(ResendClient.from_env())
        os.environ["RESEND_API_KEY"] = "key"
        client = ResendClient.from_env()
        self.assertEqual(client.api_key, "key")
        self.assertEqual(client.from_email, self.client.from_email)
        with self.assertRaises(ValueError):
            client.list_active_contacts()
        os.environ.update(RESEND_FROM_EMAIL=EMAIL, RESEND_AUDIENCE_ID="aud")
        client = ResendClient.from_env()
        self.assertEqual(client.from_email, EMAIL)
        self.assertEqual(client.audience_id, "aud")


if __name__ == "__main__":
    unittest.main()
