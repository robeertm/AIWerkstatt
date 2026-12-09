"""Chat with the Chief (company entry C3, docs/chief-chat.md): state of every message, one reply per message, cards,
chat protection, attachments, rights and the fresh confirmation for critical proposals.

Run: cd backend && python3 -m unittest tests.test_chat

``Core`` runs the logic against the fake task system of the Chief tests; ``Api`` talks to the real routes with a
browser-like client (sign-in security on). Credential look-alikes are assembled at run time.
"""
import base64
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from tests.test_chief_runtime import Base, T0, _Api, ROOT   # noqa: E402  (temporary data dirs, fake task system)
from tests.security_base import SecurityCase    # noqa: E402

from firm import chat, chief, events, store     # noqa: E402

GH = "".join(["gh", "p_", "Ab1" * 8])           # looks like a forge token; assembled so no scanner sees a literal
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24


def b64(data):
    return base64.b64encode(data).decode()


def att(name="note.txt", mime="text/plain", data=b"hello"):
    return {"name": name, "mime": mime, "data": b64(data)}


# ---------------------------------------------------------------- the logic

class Core(Base):
    def setUp(self):
        super().setUp()
        chief.collect(T0 - 100)       # the first round only sets the cursor: messages written afterwards are seen

    def test_a_message_is_sent_then_seen_when_its_wake_is_filed_then_answered_by_its_own_reply(self):
        r = chat.post("Please look at the shop.", "robin", now=T0)
        mid = r["message"]["id"]
        self.assertEqual(r["message"]["state"], "sent")
        self.assertTrue(r["message"]["open"])
        self.tick(T0 + 1)                                     # a person goes first: the wake is filed at once
        self.assertEqual(chat.get(mid)["state"], "seen")
        line = [m for m in self.wakes()][-1][1]
        self.assertIn("message #%d from robin" % mid, line, "the Chief is told the chat number, not the event number")
        self.assertIn("aiw reply", line)
        chat.reply(mid, "On it.", "chief", now=T0 + 5)
        got = chat.get(mid)
        self.assertEqual((got["state"], got["open"]), ("answered", False))
        self.assertEqual(chat.open_count(), 0)

    def test_every_message_needs_its_own_reply_no_message_is_left_over(self):
        a = chat.post("first", "robin", now=T0)["message"]["id"]
        b = chat.post("second", "robin", now=T0 + 1)["message"]["id"]
        chat.reply(b, "only the second", "chief", now=T0 + 2)
        self.assertEqual(chat.open_count(), 1)
        self.assertTrue(chat.get(a)["open"], "the first one is still marked open")
        self.assertFalse(chat.get(b)["open"])
        chat.reply(a, "now the first", "chief", now=T0 + 3)
        self.assertEqual(chat.open_count(), 0)
        replies = [m for m in chat.timeline() if m["author"] == "chief"]
        self.assertEqual(sorted(m["reply_to"] for m in replies), sorted([a, b]))

    def test_a_reply_must_name_a_message_of_a_person(self):
        with self.assertRaises(chief.Invalid):
            chat.reply(None, "x", "chief")
        with self.assertRaises(chief.NotFound):
            chat.reply(9999, "x", "chief")
        mid = chat.post("hello", "robin")["message"]["id"]
        rid = chat.reply(mid, "hi", "chief")["id"]
        with self.assertRaises(chief.NotFound):
            chat.reply(rid, "a reply to a reply", "chief")

    def test_the_wake_line_carries_the_attachments(self):
        mid = chat.post("see file", "robin", [att("log.txt", "text/plain", b"line one\nline two"),
                                              att("shot.png", "image/png", PNG)], now=T0)["message"]["id"]
        self.tick(T0 + 1)
        text = self.wakes()[-1][1]
        self.assertIn("message #%d" % mid, text)
        self.assertIn("log.txt (text/plain", text)
        self.assertIn("shot.png (image/png", text)
        self.assertIn("line one", text, "text files reach the Chief, washed")

    def test_the_old_admin_message_route_shows_up_in_the_chat_too(self):
        r = chief.message("from the old route", "robin")
        self.assertEqual(chat.get(r["message"])["text"], "from the old route")

    def test_mode_off_refuses_and_empty_messages_too(self):
        with self.assertRaises(chief.Invalid):
            chat.post("   ", "robin")
        chief.set_mode("off", "robin")
        with self.assertRaises(chief.Conflict):
            chat.post("anyone there?", "robin")

    def test_text_that_looks_like_a_key_is_held_back_or_washed(self):
        with self.assertRaises(chat.LooksSecret) as cm:
            chat.post("here: " + GH, "robin")
        self.assertTrue(cm.exception.rules)
        self.assertNotIn(GH, " ".join(cm.exception.rules))
        self.assertEqual(chat.open_count(), 0, "nothing was stored")
        sent = chat.post("here: " + GH, "robin", force=True)["message"]
        self.assertNotIn(GH, sent["text"])
        self.assertIn("[redacted:", sent["text"])
        dump = json.dumps([tuple(r) for r in store.query_all("SELECT payload FROM firm_events")])
        self.assertNotIn(GH, dump, "the event carries the washed text as well")

    def test_cards_for_questions_and_proposals_show_the_live_state(self):
        q = chief.ask("Ship it today?", ["Yes", "No"])
        p = chief.propose("task", {"project": "shop", "title": "Fix the cart", "text": "Details"}, reason="cart is broken")
        tl = chat.timeline()
        kinds = [m["kind"] for m in tl]
        self.assertEqual(kinds, ["question", "proposal"])
        self.assertEqual(tl[0]["card"]["options"], ["Yes", "No"])
        self.assertEqual(tl[0]["card"]["state"], "open")
        self.assertTrue(tl[1]["card"]["critical"])
        self.assertEqual(tl[1]["card"]["summary"], "shop: Fix the cart")
        chief.answer(q["id"], "Yes", "robin")
        chief.decide(p["id"], False, "robin")
        tl = chat.timeline()
        self.assertEqual((tl[0]["card"]["state"], tl[0]["card"]["answer"]), ("answered", "Yes"))
        self.assertEqual(tl[1]["card"]["state"], "rejected")

    def test_a_priority_change_is_not_critical(self):
        self.assertFalse(chat.is_critical("priority"))
        self.assertTrue(chat.is_critical("task") and chat.is_critical("followup"))

    def test_unread_counts_what_the_chief_said_after_the_marker(self):
        mid = chat.post("hi", "robin")["message"]["id"]
        self.assertEqual(chat.unread("robin"), 0, "your own messages are never unread")
        chat.reply(mid, "hello", "chief")
        chief.ask("one more thing?", [])
        self.assertEqual(chat.unread("robin"), 2)
        newest = chat.timeline()[-1]["id"]
        chat.mark_read("robin", newest)
        self.assertEqual(chat.unread("robin"), 0)
        chat.mark_read("robin", 0)                    # never back
        self.assertEqual(chat.unread("robin"), 0)
        self.assertEqual(chat.unread("someone-else"), 2, "the marker is per person")

    def test_state_line(self):
        self.assertEqual(chat.line_state(False, now=T0), "asleep")
        self.assertEqual(chat.line_state(True, now=T0), "thinking")
        chief.set_mode("off", "robin")
        self.assertEqual(chat.line_state(True, now=T0), "off")
        chief.set_mode("observer", "robin")
        self.tick(T0)
        with store.tx() as c:
            c.execute("INSERT INTO chief_wakes (created, reason, events, human, state, mode) VALUES (?,?,?,?,?,?)",
                      (T0, "quiet", 1, 0, "filed", "observer"))
        self.assertEqual(chat.line_state(False, now=T0 + 60), "quiet")
        self.assertEqual(chat.line_state(False, now=T0 + 4000), "asleep")
        chat.post("hi", "robin")
        self.assertEqual(chat.line_state(False, now=T0 + 60), "asleep", "a message that waits for an answer is not quiet")


class Attachments(Base):
    def test_positive_list_and_content_checks(self):
        ok = chat.post("x", "robin", [att("a.txt"), att("b.md", "text/markdown", b"# t"), att("c.csv", "text/csv", b"a,b"),
                                      ])["message"]
        self.assertEqual([a["name"] for a in ok["attachments"]], ["a.txt", "b.md", "c.csv"])
        bad = [att("x.svg", "image/svg+xml", b"<svg/>"), att("x.html", "text/html", b"<b>"),
               att("x.png", "image/png", b"not a png at all"), att("x.exe", "application/octet-stream", b"MZ"),
               att("x.txt", "text/plain", b"\xff\xfe\x00bad"), att("x.json", "text/plain", b"{}"),
               att("x.webp", "image/webp", b"RIFF1234AVI "), {"name": "n", "mime": "text/plain", "data": "@@@"}]
        for item in bad:
            with self.assertRaises(chief.Invalid, msg=item["name"]):
                chat.post("x", "robin", [item])

    def test_size_and_count_limits(self):
        with self.assertRaises(chief.Invalid):
            chat.post("x", "robin", [att("big.txt", "text/plain", b"a" * (chat.ATTACH_BYTES + 1))])
        with self.assertRaises(chief.Invalid):
            chat.post("x", "robin", [att("%d.txt" % i) for i in range(chat.ATTACH_MAX + 1)])
        chat.post("x", "robin", [att("max.txt", "text/plain", b"a" * chat.ATTACH_BYTES)])

    def test_text_is_washed_and_names_are_cleaned(self):
        m = chat.post("x", "robin", [att("../../etc/pass wd.txt", "text/plain", ("key " + GH).encode())])["message"]
        a = m["attachments"][0]
        self.assertEqual(a["name"], "pass wd.txt")
        name, mime, data = chat.attachment(a["id"])
        self.assertNotIn(GH, data.decode())
        self.assertIn("[redacted:", data.decode())


# ---------------------------------------------------------------- the routes

class Api(SecurityCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_CHIEF": ""})
        p.start()
        self.addCleanup(p.stop)
        chief.set_mode("observer", "test")
        chat.set_member_write(True, "test")
        self.admin = self.browser(self.user("admin", prefix="ca"))
        self.member = self.browser(self.user("member", prefix="cm"))
        self.guest = self.browser(self.user("guest", prefix="cg"))

    def test_admin_and_member_write_guest_cannot_even_read(self):
        for who in (self.admin, self.member):
            r = who.post("/api/firm/chat/messages", {"text": "hello chief"})
            self.assertEqual(r.status_code, 201, r.get_json())
            self.assertEqual(r.get_json()["message"]["state"], "sent")
        self.assertEqual(self.guest.get("/api/firm/chat").status_code, 403)
        self.assertEqual(self.guest.post("/api/firm/chat/messages", {"text": "hi"}).status_code, 403)
        self.assertEqual(self.guest.get("/api/firm/chat/attachments/1").status_code, 403)

    def test_the_member_write_setting_is_enforced_and_only_an_admin_changes_it(self):
        self.assertEqual(self.member.send("PUT", "/api/firm/chat/settings", {"member_write": False}).status_code, 403)
        r = self.admin.send("PUT", "/api/firm/chat/settings", {"member_write": False})
        self.assertIn(r.status_code, (200, 403), r.get_json())
        if r.status_code == 403:                                 # a fresh confirmation is asked (security on)
            r = self.admin.confirmed("PUT", "/api/firm/chat/settings", {"member_write": False})
        self.assertEqual(r.status_code, 200)
        w = self.member.post("/api/firm/chat/messages", {"text": "can I?"})
        self.assertEqual((w.status_code, w.get_json().get("member_write")), (403, False))
        g = self.member.get("/api/firm/chat").get_json()
        self.assertEqual((g["can_write"], g["member_write"], g["is_admin"]), (False, False, False), "members still read")
        self.assertEqual(self.admin.get("/api/firm/chat").get_json()["can_write"], True)

    def test_listing_carries_state_chips_and_limits(self):
        g = self.admin.get("/api/firm/chat")
        self.assertEqual(g.status_code, 200)
        d = g.get_json()
        self.assertIn(d["state"], ("off", "thinking", "quiet", "asleep"))
        self.assertEqual(d["mode"], "observer")
        self.assertEqual(d["modes"], ["off", "observer", "leading"])
        self.assertIn("models", d["chief"])
        self.assertEqual(d["limits"]["attachments"], 3)
        self.assertEqual(self.member.get("/api/firm/chat?since=x").status_code, 400)

    def test_secret_look_alike_is_held_with_the_rule_names_then_sent_washed(self):
        r = self.member.post("/api/firm/chat/messages", {"text": "key: " + GH})
        self.assertEqual(r.status_code, 409)
        body = r.get_json()
        self.assertTrue(body["looks_secret"] and body["rules"])
        self.assertNotIn(GH, json.dumps(body))
        r = self.member.post("/api/firm/chat/messages", {"text": "key: " + GH, "force": True})
        self.assertEqual(r.status_code, 201)
        self.assertNotIn(GH, json.dumps(r.get_json()))

    def test_attachments_come_back_with_nosniff_and_the_stored_type(self):
        r = self.member.post("/api/firm/chat/messages", {"text": "pic", "attachments": [att("p.png", "image/png", PNG)]})
        self.assertEqual(r.status_code, 201, r.get_json())
        url = r.get_json()["message"]["attachments"][0]["url"]
        a = self.admin.get(url)
        self.assertEqual((a.status_code, a.mimetype), (200, "image/png"))
        self.assertEqual(a.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("sandbox", a.headers["Content-Security-Policy"])
        bad = self.member.post("/api/firm/chat/messages", {"text": "x", "attachments": [att("p.svg", "image/svg+xml", b"<svg/>")]})
        self.assertEqual(bad.status_code, 400)

    def test_read_marker_and_unread_count(self):
        mid = self.member.post("/api/firm/chat/messages", {"text": "ping"}).get_json()["message"]["id"]
        chat.reply(mid, "pong", "chief")
        before = self.member.get("/api/firm/chat").get_json()["unread"]
        self.assertGreaterEqual(before, 1)
        newest = self.member.get("/api/firm/chat").get_json()["messages"][-1]["id"]
        r = self.member.post("/api/firm/chat/read", {"upto": newest})
        self.assertEqual((r.status_code, r.get_json()["unread"]), (200, 0))
        self.assertEqual(self.member.post("/api/firm/chat/read", {"upto": "x"}).status_code, 400)

    def test_a_member_answers_a_question_with_a_button_and_a_free_text_answer_is_checked_for_keys(self):
        q = chief.ask("Which one?", ["A", "B"])
        r = self.member.post("/api/firm/chat/questions/%d/answer" % q["id"], {"answer": "A"})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["question"]["state"], "answered")
        self.assertEqual(self.member.post("/api/firm/chat/questions/%d/answer" % q["id"], {"answer": "B"}).status_code, 409)
        free = chief.ask("Name it", [])
        held = self.member.post("/api/firm/chat/questions/%d/answer" % free["id"], {"answer": GH})
        self.assertEqual(held.status_code, 409)
        self.assertTrue(held.get_json()["looks_secret"])

    def test_critical_proposals_need_the_fresh_confirmation_and_the_old_route_does_not_bypass_it(self):
        p = chief.propose("task", {"project": "nowhere", "title": "T", "text": "x"}, reason="r")
        # the old decide route refuses to approve it while sign-in security is on
        r = self.admin.post("/api/firm/chief/proposals/%d/decide" % p["id"], {"approve": True})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json()["use"], "/api/firm/chat/proposals/%d/approve" % p["id"])
        # the chat route asks for the confirmation first
        r = self.admin.post("/api/firm/chat/proposals/%d/approve" % p["id"], {})
        self.assertEqual(r.status_code, 403)
        self.assertTrue(r.get_json().get("confirm_required"), r.get_json())
        self.assertEqual(r.get_json().get("purpose"), "chief.proposal")
        self.assertEqual(chief.get_proposal(p["id"])["state"], "pending")
        r = self.admin.confirmed("POST", "/api/firm/chat/proposals/%d/approve" % p["id"], {})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertIn(chief.get_proposal(p["id"])["state"], ("done", "failed"))
        # rejecting never needs it, and members never decide
        p2 = chief.propose("task", {"project": "nowhere", "title": "T2", "text": "x"}, reason="r")
        self.assertEqual(self.member.post("/api/firm/chat/proposals/%d/approve" % p2["id"], {}).status_code, 403)
        r = self.admin.post("/api/firm/chief/proposals/%d/decide" % p2["id"], {"approve": False})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(chief.get_proposal(p2["id"])["state"], "rejected")

    def test_a_priority_proposal_is_decided_on_the_old_route_without_the_second_confirmation(self):
        p = chief.propose("priority", {"thread": 999999, "action": "up"}, reason="r")
        r = self.admin.post("/api/firm/chief/proposals/%d/decide" % p["id"], {"approve": True})
        self.assertEqual(r.status_code, 200, r.get_json())

    def test_model_chip_is_admin_only_and_checked_against_the_provider(self):
        self.assertEqual(self.member.send("PUT", "/api/firm/chat/model", {"model": "x"}).status_code, 403)
        r = self.admin.send("PUT", "/api/firm/chat/model", {"model": "no-such-model"})
        if r.status_code == 403:                                  # confirmation first (security on)
            r = self.admin.confirmed("PUT", "/api/firm/chat/model", {"model": "no-such-model"})
        self.assertEqual(r.status_code, 400)

    def test_with_the_area_off_every_chat_route_answers_404(self):
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM_CHIEF": "off"}):
            self.assertEqual(self.admin.get("/api/firm/chat").status_code, 404)
            self.assertEqual(self.admin.post("/api/firm/chat/messages", {"text": "x"}).status_code, 404)
        with mock.patch.dict(os.environ, {"AIWERKSTATT_FIRM": "off"}):
            self.assertEqual(self.admin.get("/api/firm/chat").status_code, 404)

    def test_the_chief_token_replies_people_cannot(self):
        mid = self.member.post("/api/firm/chat/messages", {"text": "hello"}).get_json()["message"]["id"]
        self.assertEqual(self.admin.post("/api/firm/chief/reply", {"reply_to": mid, "text": "x"}).status_code, 403)
        self.assertEqual(self.admin.post("/api/firm/chief/say", {"text": "x"}).status_code, 403)


# ---------------------------------------------------------------- the demo Chief answers every message on its own

class _ReplyApi(_Api):
    posted = []

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        ok = self.headers.get("Authorization") == "Bearer " + _Api.token
        _ReplyApi.posted.append((self.path, body, ok))
        data = json.dumps({"message": {"id": 100 + len(_ReplyApi.posted), "reply_to": body.get("reply_to")}}).encode()
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class DemoChiefReplies(unittest.TestCase):
    def test_one_reply_call_per_human_message(self):
        tmp = tempfile.mkdtemp(prefix="aiw-chat-run-")
        events_dir, inbox, ws = (os.path.join(tmp, d) for d in ("events", "inbox", "ws"))
        for d in (events_dir, inbox, ws):
            os.makedirs(d)
        tok = "t-" + os.urandom(12).hex()
        tf = os.path.join(tmp, "token")
        fd = os.open(tf, os.O_WRONLY | os.O_CREAT, 0o600)
        os.write(fd, (tok + "\n").encode())
        os.close(fd)
        first = os.path.join(tmp, "first.txt")
        with open(first, "w") as f:
            f.write("[wake 1] 2026-01-01T00:00:00Z · mode observer · 2 event(s)\n"
                    '- message #4 from robin: "one"\n- message #6 from robin: "two"\n')
        _Api.token, _Api.seen, _ReplyApi.posted = tok, [], []
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ReplyApi)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("WK_", "AIW_"))}
        env.update({"WK_SLUG": chief.PROJECT, "WK_THREAD_ID": "7", "WK_FIRST_MSG_FILE": first, "WK_FIRST_TASK": "11",
                    "WK_PROVIDER": "demo", "WK_EVENTS": events_dir, "WK_INBOX": inbox, "WK_WT": ws,
                    "WK_RUNLOG": os.path.join(tmp, "run.jsonl"), "WK_IDLE_TIMEOUT": "1", "WK_STALL_GUARD": "0",
                    "AIW_CHIEF": "1", "AIW_API": "http://127.0.0.1:%d" % srv.server_address[1], "AIW_TOKEN_FILE": tf,
                    "AIW_CLI": os.path.join(ROOT, "agent-runner", "aiw.py")})
        p = subprocess.run([sys.executable, os.path.join(ROOT, "agent-runner", "session.py")], env=env, cwd=ws,
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        got = [(path, b["reply_to"], ok) for path, b, ok in _ReplyApi.posted if path == "/api/firm/chief/reply"]
        self.assertEqual(got, [("/api/firm/chief/reply", 4, True), ("/api/firm/chief/reply", 6, True)])
        # the demo Chief steers (docs/chief-central.md): it tries one task per message before it replies
        acts = [b for path, b, ok in _ReplyApi.posted if path == "/api/firm/chief/act"]
        self.assertEqual([(a["action"], a["payload"]["for"]) for a in acts], [("task", [4]), ("task", [6])])
        self.assertNotIn(tok, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
