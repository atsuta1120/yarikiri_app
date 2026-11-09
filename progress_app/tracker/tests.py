import json
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import TestCase

from .models import ClientSetting, Goal, Objective
from .utils import CLIENT_ID_COOKIE, get_today

JST = ZoneInfo("Asia/Tokyo")
CLIENT_ID = "11111111-1111-1111-1111-111111111111"


def _jst(*args):
    return datetime(*args, tzinfo=JST)


class GetTodayTests(TestCase):
    def test_default_reset_hour_switches_at_midnight(self):
        with patch("django.utils.timezone.now", return_value=_jst(2026, 11, 2, 0, 30)):
            self.assertEqual(get_today(CLIENT_ID).isoformat(), "2026-11-02")

    def test_before_reset_hour_is_previous_day(self):
        ClientSetting.objects.create(client_id=CLIENT_ID, reset_hour=3)
        with patch("django.utils.timezone.now", return_value=_jst(2026, 11, 2, 2, 59)):
            self.assertEqual(get_today(CLIENT_ID).isoformat(), "2026-11-01")
        with patch("django.utils.timezone.now", return_value=_jst(2026, 11, 2, 3, 0)):
            self.assertEqual(get_today(CLIENT_ID).isoformat(), "2026-11-02")


class SettingsApiTests(TestCase):
    def setUp(self):
        self.client.cookies[CLIENT_ID_COOKIE] = CLIENT_ID

    def _put(self, body):
        return self.client.put("/api/settings/", json.dumps(body), content_type="application/json", secure=True)

    def test_get_returns_default(self):
        self.assertEqual(self.client.get("/api/settings/", secure=True).json(), {"reset_hour": 0})

    def test_put_saves_reset_hour(self):
        self.assertEqual(self._put({"reset_hour": 4}).json(), {"reset_hour": 4})
        self.assertEqual(self.client.get("/api/settings/", secure=True).json(), {"reset_hour": 4})

    def test_put_rejects_out_of_range(self):
        for value in [7, -1, "3", None, True]:
            self.assertEqual(self._put({"reset_hour": value}).status_code, 400)

    def test_goals_use_reset_hour(self):
        self._put({"reset_hour": 3})
        Goal.objects.create(client_id=CLIENT_ID, title="前日の目標", difficulty="small", weight=1, date="2026-11-01")
        with patch("django.utils.timezone.now", return_value=_jst(2026, 11, 2, 1, 0)):
            data = self.client.get("/api/goals/", secure=True).json()
        self.assertEqual(data["today"], "2026-11-01")
        self.assertEqual([g["title"] for g in data["goals"]], ["前日の目標"])


OTHER_ID = "22222222-2222-2222-2222-222222222222"


class ObjectiveApiTests(TestCase):
    def setUp(self):
        self.client.cookies[CLIENT_ID_COOKIE] = CLIENT_ID
        self.now = patch("django.utils.timezone.now", return_value=_jst(2026, 11, 9, 12, 0))
        self.now.start()
        self.addCleanup(self.now.stop)

    def _send(self, method, url, body):
        return getattr(self.client, method)(url, json.dumps(body), content_type="application/json", secure=True)

    def _create(self, **overrides):
        body = {"title": "TOEIC 800点", "level": "long", "deadline": "2027-03-31", "tag": "学習"}
        body.update(overrides)
        return self._send("post", "/api/objectives/", body)

    def test_create_and_list(self):
        long_goal = self._create().json()
        self.assertEqual(long_goal["days_left"], 142)
        mid = self._create(title="単語帳1冊", level="mid", deadline="2026-12-31", parent_id=long_goal["id"]).json()
        self.assertEqual(mid["parent_id"], long_goal["id"])

        data = self.client.get("/api/objectives/", secure=True).json()
        # 期限が近い順
        self.assertEqual([o["title"] for o in data["objectives"]], ["単語帳1冊", "TOEIC 800点"])

    def test_rejects_invalid_values(self):
        self.assertEqual(self._create(title=" ").status_code, 400)
        self.assertEqual(self._create(level="short").status_code, 400)
        self.assertEqual(self._create(deadline="2026-11-08").status_code, 400)
        self.assertEqual(self._create(deadline="あした").status_code, 400)

    def test_parent_must_be_own_long_objective(self):
        mine_mid = self._create(level="mid").json()
        others = Objective.objects.create(client_id=OTHER_ID, title="他人", level="long", deadline="2027-01-01")
        self.assertEqual(self._create(level="mid", parent_id=mine_mid["id"]).status_code, 400)
        self.assertEqual(self._create(level="mid", parent_id=others.id).status_code, 400)
        long_goal = self._create().json()
        self.assertEqual(self._create(level="long", parent_id=long_goal["id"]).status_code, 400)

    def test_daily_goal_links_to_objective_and_counts(self):
        mid = self._create(level="mid").json()
        goal = self._send("post", "/api/goals/", {"title": "単語50個", "difficulty": "small", "objective_id": mid["id"]}).json()
        self.assertEqual(goal["objective_title"], "TOEIC 800点")
        self.client.post(f"/api/goals/{goal['id']}/toggle/", secure=True)

        objective = self.client.get("/api/objectives/", secure=True).json()["objectives"][0]
        self.assertEqual((objective["daily_total"], objective["daily_done"]), (1, 1))

    def test_old_app_put_keeps_link(self):
        mid = self._create(level="mid").json()
        goal = self._send("post", "/api/goals/", {"title": "単語", "difficulty": "small", "objective_id": mid["id"]}).json()
        # 1.1 以前のアプリは objective_id を送らない
        self._send("put", f"/api/goals/{goal['id']}/", {"title": "単語100個", "difficulty": "small", "tag": "学習"})
        self.assertEqual(Goal.objects.get(id=goal["id"]).objective_id, mid["id"])
        self._send("put", f"/api/goals/{goal['id']}/", {"title": "単語", "difficulty": "small", "objective_id": None})
        self.assertIsNone(Goal.objects.get(id=goal["id"]).objective_id)

    def test_cannot_link_others_objective(self):
        others = Objective.objects.create(client_id=OTHER_ID, title="他人", level="mid", deadline="2027-01-01")
        res = self._send("post", "/api/goals/", {"title": "x", "difficulty": "small", "objective_id": others.id})
        self.assertEqual(res.status_code, 400)

    def test_delete_keeps_children(self):
        long_goal = self._create().json()
        mid = self._create(level="mid", parent_id=long_goal["id"]).json()
        self.assertEqual(self.client.delete(f"/api/objectives/{long_goal['id']}/", secure=True).status_code, 200)
        self.assertIsNone(Objective.objects.get(id=mid["id"]).parent_id)

    def test_toggle_and_react(self):
        objective = self._create().json()
        self.assertTrue(self.client.post(f"/api/objectives/{objective['id']}/toggle/", secure=True).json()["is_done"])
        self.client.cookies[CLIENT_ID_COOKIE] = OTHER_ID
        self.assertEqual(self.client.post(f"/api/objectives/{objective['id']}/toggle/", secure=True).status_code, 404)
        res = self.client.post(f"/api/objectives/{objective['id']}/react/fire/", secure=True).json()
        self.assertEqual(res, {"reacted": True, "count": 1})

    def test_timeline_objectives_before_deadline(self):
        self._create(title="期限内")
        Objective.objects.create(client_id=OTHER_ID, title="期限切れ", level="long", tag="学習", deadline="2026-11-01")
        data = self.client.get("/api/timeline/学習/objectives/", secure=True).json()
        self.assertEqual([o["title"] for o in data["objectives"]], ["期限内"])
        # 日々の目標のタイムラインには含めない（別画面）
        self.assertNotIn("objectives", self.client.get("/api/timeline/学習/", secure=True).json())

    def test_view_count_counts_others_once(self):
        mine = self._create().json()
        # 自分で開いても数えない
        self.client.get("/api/timeline/学習/objectives/", secure=True)
        self.client.cookies[CLIENT_ID_COOKIE] = OTHER_ID
        self.client.get("/api/timeline/学習/objectives/", secure=True)
        data = self.client.get("/api/timeline/学習/objectives/", secure=True).json()
        self.assertEqual([o["view_count"] for o in data["objectives"] if o["id"] == mine["id"]], [1])
        # 日々の目標のタイムラインを開いただけでは数えない
        self.client.cookies[CLIENT_ID_COOKIE] = "44444444-4444-4444-4444-444444444444"
        self.client.get("/api/timeline/学習/", secure=True)
        self.assertEqual(Objective.objects.get(id=mine["id"]).views.count(), 1)
