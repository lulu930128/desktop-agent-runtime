import unittest
from unittest.mock import patch
import workspace_inbox as inbox


class MailTests(unittest.TestCase):
    def test_label_changes(self):
        for value in (True, False):
            with (patch.object(inbox, "account", return_value="owner"),
                  patch.object(inbox.mail, "_load_token", return_value={"scope": inbox.MODIFY}),
                  patch.object(inbox.mail, "_access_token", return_value="test"),
                  patch.object(inbox.mail, "_provider_body"),
                  patch.object(inbox, "message", return_value={"unread": value}),
                  patch.object(inbox.mail.httpx, "post") as send):
                args = dict(owner="owner", mid="ab12", unread=value)
                self.assertEqual(inbox.run("inbox.mark", args)["unread"], value)
                send.assert_called_once()
                self.assertEqual(send.call_args.kwargs["json"],
                                 {"addLabelIds" if value else "removeLabelIds": ["UNREAD"]})
                self.assertTrue(send.call_args.args[0].endswith("/messages/ab12/modify"))

    def test_readonly_and_account_change(self):
        with (patch.object(inbox, "account", return_value="owner"),
              patch.object(inbox.mail, "_load_token", return_value={"scope": inbox.mail.GMAIL_SCOPE}),
              patch.object(inbox.mail.httpx, "post") as send):
            self.assertEqual(inbox.run("inbox.mark", dict(owner="owner")), {"problem": "readonly"})
            self.assertEqual(inbox.run("inbox.detail", dict(owner="other")), {"problem": "changed"})
            send.assert_not_called()


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.cache = inbox.InboxCache()
        self.token = {"access_token": "fake"}
        self.profile = {"emailAddress": "first@example.test", "historyId": "1"}
        self.meta = []
        def get(path, params=None):
            if path == "labels/INBOX":
                return {"messagesUnread": 4}
            return {"messages": [{"id": "ab"}]}
        def message(mid):
            self.meta.append(mid)
            return {"id": mid}
        for stub in [patch.object(inbox.mail,"_load_token",side_effect=lambda:self.token),
                     patch.object(inbox.mail,"_token_is_expiring",return_value=False),
                     patch.object(inbox.mail,"_gmail_profile",side_effect=lambda:self.profile),
                     patch.object(inbox.mail,"_gmail_get",side_effect=get),
                     patch.object(inbox,"message",side_effect=message)]:
            stub.start()
            self.addCleanup(stub.stop)

    def read(self, category="focus", refresh=False):
        return self.cache.request("inbox.list", {"filter":category, "refresh":refresh})

    def test_hit_history_and_force(self):
        a = self.read()
        with patch.object(inbox.mail,"_gmail_profile",side_effect=AssertionError):
            self.assertEqual(self.read(),a)
            self.assertEqual(self.cache.request("inbox.unread",{"owner":a["owner"]})["unread"],4)
        self.read("all")
        self.assertEqual(self.meta,["ab"])
        self.cache.checked -= 61
        self.profile["historyId"]="2"
        self.read()
        self.assertEqual(len(self.meta),2)
        self.read(refresh=True)
        self.assertEqual(len(self.meta),3)

    def test_rotation_and_removal(self):
        first = self.read()
        self.token={"access_token":"other"}
        self.profile["emailAddress"]="second@example.test"
        self.assertNotEqual(first["owner"],self.read()["owner"])
        self.assertEqual(self.cache.request("inbox.unread", {"owner":first["owner"]}),{"problem":"changed"})
        self.token=None
        self.assertEqual(self.read(),{"problem":"authorization"})
        self.assertFalse(self.cache.pages)

    def test_write_evicts_even_on_uncertain_outcome(self):
        self.read()
        with patch.object(inbox,"run",side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.cache.request("inbox.mark",{})
        self.assertFalse(self.cache.pages)


if __name__ == "__main__":
    unittest.main()
