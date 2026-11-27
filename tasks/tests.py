from datetime import date
from unittest.mock import patch

from rest_framework.test import APITestCase

from .ai import parse_task_text
from .idempotency import _STORE
from .models import Task

VALID = {"title": "Pay rent", "description": "Monthly rent"}


class TaskApiTests(APITestCase):
    def setUp(self):
        _STORE.clear()

    def assert_error_shape(self, res, status, code=None):
        self.assertEqual(res.status_code, status)
        err = res.json()["error"]
        self.assertEqual(set(err), {"code", "message", "details"})
        self.assertIsInstance(err["code"], str)
        self.assertIsInstance(err["message"], str)
        if code:
            self.assertEqual(err["code"], code)
        return err

    # ---- CRUD / validation ----
    def test_crud_flow(self):
        r = self.client.post("/api/tasks/", VALID, format="json")
        self.assertEqual(r.status_code, 201)
        tid = r.json()["id"]
        self.assertEqual(self.client.get(f"/api/tasks/{tid}/").status_code, 200)
        self.assertEqual(self.client.patch(f"/api/tasks/{tid}/", {"completed": True}, format="json").json()["completed"], True)
        self.assertEqual(self.client.delete(f"/api/tasks/{tid}/").status_code, 204)
        self.assert_error_shape(self.client.get(f"/api/tasks/{tid}/"), 404, "NOT_FOUND")

    def test_validation_rules(self):
        bad = [
            ({"title": "", "description": "x"}, "title"),
            ({"title": "x", "description": ""}, "description"),
            ({**VALID, "completed": "yes"}, "completed"),
            ({**VALID, "due_date": "2026-02-30"}, "due_date"),
            ({**VALID, "priority": "urgent"}, "priority"),
        ]
        for payload, field in bad:
            err = self.assert_error_shape(self.client.post("/api/tasks/", payload, format="json"), 400, "VALIDATION_ERROR")
            self.assertEqual(err["details"][0]["field"], field)
        self.assertEqual(Task.objects.count(), 0)

    def test_unknown_and_non_numeric_ids(self):
        self.assert_error_shape(self.client.get("/api/tasks/999/"), 404)
        self.assert_error_shape(self.client.put("/api/tasks/999/", VALID, format="json"), 404)
        self.assert_error_shape(self.client.delete("/api/tasks/abc/"), 404)

    # ---- from-text ----
    def test_parser(self):
        out = parse_task_text("Remind me to pay rent on the 1st of every month", date(2026, 3, 15))
        self.assertEqual(out["title"], "Pay rent")
        self.assertEqual(out["due_date"], "2026-04-01")
        self.assertEqual(out["recurrence"], "monthly")
        self.assertEqual(parse_task_text("call mom tomorrow", date(2026, 1, 31))["due_date"], "2026-02-01")

    def test_from_text_ok(self):
        r = self.client.post("/api/tasks/from-text/", {"text": "Remind me to pay rent on the 1st of every month"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["recurrence"], "monthly")

    def test_from_text_empty(self):
        self.assert_error_shape(self.client.post("/api/tasks/from-text/", {"text": "  "}, format="json"), 400)

    def test_bad_parser_output_gives_502_and_saves_nothing(self):
        with patch("tasks.views.parse_task_text", return_value={"title": "", "description": "x"}):
            self.assert_error_shape(self.client.post("/api/tasks/from-text/", {"text": "hi"}, format="json"), 502)
        with patch("tasks.views.parse_task_text", return_value={"title": 5, "description": "x", "due_date": 12}):
            self.assert_error_shape(self.client.post("/api/tasks/from-text/", {"text": "hi"}, format="json"), 502)
        with patch("tasks.views.parse_task_text", side_effect=RuntimeError("boom")):
            self.assert_error_shape(self.client.post("/api/tasks/from-text/", {"text": "hi"}, format="json"), 502)
        self.assertEqual(Task.objects.count(), 0)

    # ---- subtasks / breakdown ----
    def test_subtasks_breakdown_cascade(self):
        parent = self.client.post("/api/tasks/", {"title": "Plan trip and book hotel, pack bags", "description": "d"}, format="json").json()
        pid = parent["id"]
        r = self.client.post(f"/api/tasks/{pid}/subtasks/", {"title": "Sub", "description": "d"}, format="json")
        self.assertEqual(r.status_code, 201)
        sid = r.json()["id"]
        self.assertEqual(len(self.client.get(f"/api/tasks/{pid}/subtasks/").json()), 1)
        # subtask of a subtask / breakdown of a subtask
        self.assert_error_shape(self.client.post(f"/api/tasks/{sid}/subtasks/", {"title": "x", "description": "d"}, format="json"), 400)
        self.assert_error_shape(self.client.post(f"/api/tasks/{sid}/breakdown/"), 400)
        r = self.client.post(f"/api/tasks/{pid}/breakdown/")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(len(r.json()), 3)
        self.client.delete(f"/api/tasks/{pid}/")
        self.assertEqual(Task.objects.count(), 0)

    def test_breakdown_invalid_item_saves_none(self):
        t = Task.objects.create(title="a and b", description="d")
        bad = [{"title": "ok", "description": "d"}, {"title": "", "description": "d"}]
        with patch("tasks.views.break_down_task", return_value=bad):
            self.assert_error_shape(self.client.post(f"/api/tasks/{t.id}/breakdown/"), 502)
        self.assertEqual(Task.objects.count(), 1)

    # ---- idempotency ----
    def test_idempotency(self):
        h = {"HTTP_IDEMPOTENCY_KEY": "k1"}
        a = self.client.post("/api/tasks/", VALID, format="json", **h)
        b = self.client.post("/api/tasks/", VALID, format="json", **h)
        self.assertEqual((a.status_code, b.status_code), (201, 201))
        self.assertEqual(a.json(), b.json())
        self.assertEqual(Task.objects.count(), 1)
        c = self.client.post("/api/tasks/", {**VALID, "title": "Other"}, format="json", **h)
        self.assert_error_shape(c, 422)

    def test_idempotency_not_stored_on_failure_and_parser_not_recalled(self):
        h = {"HTTP_IDEMPOTENCY_KEY": "k2"}
        self.assertEqual(self.client.post("/api/tasks/", {"title": ""}, format="json", **h).status_code, 400)
        self.assertEqual(self.client.post("/api/tasks/", VALID, format="json", **h).status_code, 201)
        h = {"HTTP_IDEMPOTENCY_KEY": "k3"}
        with patch("tasks.views.parse_task_text", wraps=parse_task_text) as spy:
            for _ in range(2):
                self.client.post("/api/tasks/from-text/", {"text": "buy milk tomorrow"}, format="json", **h)
            self.assertEqual(spy.call_count, 1)
        self.assertEqual(Task.objects.count(), 2)

    # ---- filtering / pagination ----
    def test_filter_search_order_paginate(self):
        for i in range(12):
            Task.objects.create(title=f"rent {i}", description="d", priority="high" if i % 2 else "low", completed=i < 4)
        r = self.client.get("/api/tasks/?page=2").json()
        self.assertEqual((r["count"], len(r["results"])), (12, 2))
        r = self.client.get("/api/tasks/?completed=true&priority=low&search=rent&ordering=-created_at").json()
        self.assertEqual(r["count"], 2)
        self.assertEqual(len(self.client.get("/api/tasks/priority/high/").json()["results"]), 6)
        self.assert_error_shape(self.client.get("/api/tasks/priority/urgent/"), 400)
        self.assert_error_shape(self.client.get("/api/tasks/?priority=bogus"), 400)
        self.assert_error_shape(self.client.get("/api/tasks/?page=99"), 404)
