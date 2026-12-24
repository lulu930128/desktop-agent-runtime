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


if __name__ == "__main__":
    unittest.main()
