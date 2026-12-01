import json
from unittest.mock import patch

from django.test import TestCase

from apps.participants.models import Participant

from . import marketing, text_news, texting
from .models import MarketingConsent


class _Resp:
    def __init__(self, data):
        self.data = json.dumps(data).encode()

    def read(self):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TextNewsTests(TestCase):
    def setUp(self):
        self.person = Participant.objects.create(first_name="SYNTHETIC", last_name="Text", contact_email="t@example.test",
                                                 contact_phone="(706) 555-0101")
        self.row = marketing.set_status(participant=self.person, status="off", source="signup", note="test")
        self.row.texts, self.row.texts_needs_sync = True, True
        self.row.save()
        self.calls = []

    def fake(self, req, timeout):
        self.calls.append((req.get_method(), req.full_url, json.loads(req.data) if req.data else None))
        if req.get_method() == "GET":
            return _Resp({"content": []})
        if req.full_url.endswith("/contact-groups"):
            return _Resp({"id": 77, "name": "Built to Work news"})
        return _Resp({})

    def sync(self):
        with patch("apps.events.sms_providers.ez_credentials", return_value=("u", "p", "app")), \
             patch("apps.messaging.text_news.request.urlopen", side_effect=self.fake):
            return text_news.sync_pending()

    def test_yes_adds_to_group_once_created(self):
        self.assertEqual(self.sync(), 1)
        posts = [c for c in self.calls if c[0] == "POST"]
        self.assertTrue(posts[0][1].endswith("/contact-groups"))
        self.assertEqual(posts[1][2]["phoneNumber"], "17065550101")
        self.assertEqual(posts[1][2]["groupIdsAdd"], ["77"])
        self.row.refresh_from_db()
        self.assertEqual(self.row.texts_synced_phone, "17065550101")
        self.assertFalse(self.row.texts_needs_sync)

    def test_stop_takes_them_out(self):
        self.sync()
        texting.receive({"fromNumber": "17065550101", "message": "STOP"})
        self.row.refresh_from_db()
        self.assertFalse(self.row.texts)
        self.calls.clear()
        self.sync()
        self.assertTrue(any(c[0] == "DELETE" and "phoneNumbers=17065550101" in c[1] for c in self.calls))
        self.row.refresh_from_db()
        self.assertEqual(self.row.texts_synced_phone, "")

    def test_one_off_texts_ignore_news_choice(self):
        self.row.texts = False
        self.row.save()
        self.assertFalse(texting.opted_out(self.person.contact_phone))
