import io
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import call, patch

from bridge import even_g2_bridge


class EvenAiTest(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.multiple(
            even_g2_bridge,
            TOKEN="test-token",
            EVEN_AI_AGENT_ID="",
            EVEN_AI_SETTINGS_FILE=Path(temporary) / "settings.json",
            EVEN_AI_SESSION_FILE=Path(temporary) / "session.json",
        ))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), even_g2_bridge.Handler)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)

    def request(self, path, *, token="test-token", body=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.server.server_port}/eveng2{path}",
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        try:
            response = urllib.request.urlopen(request, timeout=3)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.code, json.load(response)

    @staticmethod
    def chat(text):
        return {"model": "openclaw", "messages": [{"role": "user", "content": text}]}

    def test_even_ai_requires_token_for_both_routes(self):
        self.assertEqual(self.request("/v1/models", token="")[0], 401)
        code, body = self.request("/v1/models")
        self.assertEqual((code, body["object"], body["data"][0]["id"]), (200, "list", "openclaw"))
        self.assertEqual(self.request("/v1/chat/completions", token="", body=self.chat("Test"))[0], 401)
        with patch.object(even_g2_bridge, "TOKEN", ""):
            self.assertEqual(self.request("/v1/models")[0], 503)
            self.assertEqual(self.request("/health")[0], 200)

    @patch.object(even_g2_bridge, "even_ai_reply", return_value="reply")
    @patch.object(even_g2_bridge, "request_json")
    def test_latest_message_uses_same_web_session_and_configured_agent(self, upstream, reply):
        catalog = {"agents": [{"id": "configured-agent", "workChannel": None}]}
        upstream.side_effect = [catalog, {"sessionId": "g2-session"}, catalog]
        with patch.object(even_g2_bridge, "EVEN_AI_AGENT_ID", "configured-agent"):
            for text in ("first", "again"):
                body = self.chat(text)
                body["messages"].insert(0, {"role": "user", "content": "older message"})
                body["model"] = "untrusted-client-agent"
                status, response = self.request("/v1/chat/completions", body=body)
                self.assertEqual(status, 200)
                self.assertEqual(response["choices"][0]["message"]["content"], "reply")
        self.assertEqual(upstream.call_args_list, [
            call("GET", "/api/agents", timeout=5),
            call("POST", "/api/sessions", {"agentId": "configured-agent"}, timeout=5),
            call("GET", "/api/agents", timeout=5),
        ])
        self.assertEqual([c.args[:2] for c in reply.call_args_list], [
            ("g2-session", "first"), ("g2-session", "again"),
        ])
        self.assertEqual(even_g2_bridge.EVEN_AI_SESSION_FILE.stat().st_mode & 0o777, 0o600)

    @patch.object(even_g2_bridge, "request_json")
    def test_work_channel_creates_linked_session_and_reuses_it(self, upstream):
        even_g2_bridge.write_json(even_g2_bridge.EVEN_AI_SETTINGS_FILE, {"agentId": "glasses"})
        for platform, channel_id in (("discord", "123456789"), ("slack", "C123456789")):
            with self.subTest(platform=platform):
                even_g2_bridge.EVEN_AI_SESSION_FILE.unlink(missing_ok=True)
                upstream.reset_mock()
                channel = {"platform": platform, "channelId": channel_id}
                catalog = {"agents": [
                    {"id": "other", "workChannel": {"platform": platform, "channelId": "other-channel"}},
                    {"id": "glasses", "workChannel": channel},
                ]}
                upstream.side_effect = [
                    catalog, {"sessionId": "linked/session"},
                    {"turn": {"state": "completed", "result": "first reply"}},
                    catalog, {"turn": {"state": "completed", "result": "second reply"}},
                ]
                for message, expected in (("first", "first reply"), ("second", "second reply")):
                    code, result = self.request("/v1/chat/completions", body=self.chat(message))
                    self.assertEqual(code, 200, result)
                    self.assertEqual(result["choices"][0]["message"]["content"], expected)

                self.assertEqual([request.args[:2] for request in upstream.call_args_list], [
                    ("GET", "/api/agents"),
                    ("POST", "/api/sessions"),
                    ("POST", "/api/sessions/linked%2Fsession/turns"),
                    ("GET", "/api/agents"),
                    ("POST", "/api/sessions/linked%2Fsession/turns"),
                ])
                _, creation, first, _, second = upstream.call_args_list
                request_id = creation.args[2]["requestId"]
                self.assertIsInstance(request_id, str)
                self.assertTrue(request_id)
                self.assertEqual(creation.args[2], {
                    "mode": "linked", "agentId": "glasses", "expectedAgentId": "glasses",
                    "expectedChannel": channel, "message": "first", "requestId": request_id,
                })
                self.assertEqual([first.args[2]["message"], second.args[2]["message"]], ["first", "second"])
                self.assertNotEqual(first.args[2]["requestId"], second.args[2]["requestId"])
                saved = even_g2_bridge.read_even_ai_session()
                self.assertEqual(saved["sessionId"], "linked/session")
                self.assertEqual(saved["latestRequestId"], second.args[2]["requestId"])
                upstream.reset_mock(side_effect=True)
                upstream.return_value = {"turn": {"state": "completed", "result": "saved reply"}}
                code, result = self.request("/v1/chat/completions", body=self.chat("前の回答"))
                self.assertEqual(code, 200, result)
                self.assertEqual(result["choices"][0]["message"]["content"], "saved reply")
                upstream.assert_called_once_with(
                    "GET", f"/api/sessions/linked%2Fsession/turn-requests/{saved['latestRequestId']}", timeout=5
                )

    @patch.object(even_g2_bridge, "request_json")
    def test_even_ai_passes_only_the_transcript_to_xangi(self, upstream):
        upstream.side_effect = [
            {"sessionId": "g2-session"},
            {"turn": {"state": "completed", "result": "reply"}},
        ]
        message = "新しい会話。"
        status, response = self.request("/v1/chat/completions", body=self.chat(message))
        self.assertEqual(status, 200, response)
        self.assertEqual(upstream.call_args.args[2]["message"], message)
        self.assertFalse(even_g2_bridge.even_ai_session_generation(even_g2_bridge.EVEN_AI_SESSION_FILE))

    def test_voice_control_releases_the_lock_before_sending_its_reply(self):
        send = even_g2_bridge.Handler._send_even_ai_reply
        lock_states = []

        def check_lock(handler, answer):
            lock_states.append(even_g2_bridge.EVEN_AI_LOCK.locked())
            send(handler, answer)

        with patch.object(even_g2_bridge.Handler, "_send_even_ai_reply", check_lock):
            status, _ = self.request("/v1/chat/completions", body=self.chat("さっきの返事"))
            self.assertEqual(status, 200)

        self.assertEqual(lock_states, [False])

    @patch.object(even_g2_bridge, "request_json")
    def test_linked_creation_timeout_reuses_the_receipt_before_sending_a_turn(self, upstream):
        even_g2_bridge.write_json(even_g2_bridge.EVEN_AI_SETTINGS_FILE, {"agentId": "glasses"})
        catalog = {"agents": [{
            "id": "glasses",
            "workChannel": {"platform": "discord", "channelId": "123456789"},
        }]}
        upstream.side_effect = [
            catalog, TimeoutError,
            catalog,
            catalog, {"sessionId": "discord-session"},
            {"turn": {"state": "completed", "result": "reply"}},
        ]

        for prompt in ("initial question", "a different question"):
            code, response = self.request("/v1/chat/completions", body=self.chat(prompt))
            self.assertEqual(code, 200)
            self.assertEqual(
                response["choices"][0]["message"]["content"], even_g2_bridge.EVEN_AI_LINKED_CREATION_PENDING
            )
        code, response = self.request("/v1/chat/completions", body=self.chat("initial question"))
        self.assertEqual(code, 200)
        self.assertEqual(response["choices"][0]["message"]["content"], "reply")
        requests = [request.args for request in upstream.call_args_list if request.args[0] == "POST"]
        self.assertEqual([request[1] for request in requests], [
            "/api/sessions", "/api/sessions", "/api/sessions/discord-session/turns",
        ])
        self.assertEqual(requests[0][2]["requestId"], requests[1][2]["requestId"])
        self.assertNotIn("pendingCreation", even_g2_bridge.read_even_ai_session())

    @patch.object(even_g2_bridge, "request_json")
    def test_unavailable_agent_settings_never_fall_back_to_web(self, upstream):
        even_g2_bridge.write_json(even_g2_bridge.EVEN_AI_SETTINGS_FILE, {"agentId": "glasses"})
        saved = {
            "target": {"xangi": even_g2_bridge.XANGI_BASE_URL, "agent": "glasses"},
            "sessionId": "old-web-session", "latestRequestId": "old-request",
        }
        even_g2_bridge.write_json(even_g2_bridge.EVEN_AI_SESSION_FILE, saved)
        for catalog in (
            urllib.error.HTTPError("http://localhost/api/agents", 503, "Unavailable", {}, None),
            {"agents": [{"id": "other", "workChannel": None}]},
            {"agents": [{"id": "glasses", "workChannel": {"platform": "slack"}}]},
        ):
            with self.subTest(catalog=catalog):
                upstream.reset_mock()
                upstream.side_effect = [catalog]
                code, result = self.request("/v1/chat/completions", body=self.chat("test"))
                self.assertEqual(code, 502, result)
                upstream.assert_called_once_with("GET", "/api/agents", timeout=5)
                self.assertEqual(even_g2_bridge.read_even_ai_session(), saved)

    @patch.object(even_g2_bridge, "even_ai_reply", side_effect=TimeoutError)
    @patch.object(even_g2_bridge, "request_json", return_value={"sessionId": "g2-session"})
    def test_timeout_does_not_resubmit_the_message(self, upstream, reply):
        self.assertEqual(self.request("/v1/chat/completions", body=self.chat("test"))[0], 504)
        upstream.assert_called_once_with("POST", "/api/sessions", {}, timeout=5)
        reply.assert_called_once()

    @patch.object(even_g2_bridge, "even_ai_reply")
    @patch.object(even_g2_bridge, "request_json")
    def test_deleted_session_is_replaced_and_persisted(self, upstream, reply):
        upstream.side_effect = [{"sessionId": "deleted"}, {"sessionId": "replacement"}]
        reply.side_effect = [
            urllib.error.HTTPError("http://localhost/api/chat", 404, "Not found", {}, None),
            "reply",
        ]
        self.assertEqual(self.request("/v1/chat/completions", body=self.chat("test"))[0], 200)
        self.assertEqual(even_g2_bridge.even_ai_session(time.monotonic() + 1, ""), "replacement")
        self.assertEqual([c.args[0] for c in reply.call_args_list], ["deleted", "replacement"])

    @patch.object(even_g2_bridge, "request_json")
    def test_only_the_submitted_turn_is_polled(self, upstream):
        upstream.side_effect = [
            {"turn": {"state": "accepted"}},
            {"turn": {"state": "completed", "result": "**reply**"}},
        ]
        answer = even_g2_bridge.even_ai_reply("g2-session", "test", time.monotonic() + 2)
        self.assertEqual(answer, "reply")
        submit, lookup = upstream.call_args_list
        self.assertEqual(submit.args[:2], ("POST", "/api/sessions/g2-session/turns"))
        request_id = submit.args[2]["requestId"]
        self.assertEqual(lookup.args, ("GET", f"/api/sessions/g2-session/turn-requests/{request_id}"))

    @patch.object(even_g2_bridge, "request_json")
    def test_timeout_after_acceptance_returns_pending_message(self, upstream):
        saved_at_poll = []

        def request_upstream(method, path, body=None, *, timeout):
            if path == "/api/sessions":
                return {"sessionId": "g2-session"}
            if path == "/api/sessions/g2-session/turns":
                return {"turn": {"state": "running"}}

            saved_at_poll.append(json.loads(
                even_g2_bridge.EVEN_AI_SESSION_FILE.read_text(encoding="utf-8")
            ))
            raise TimeoutError

        upstream.side_effect = request_upstream
        code, result = self.request("/v1/chat/completions", body=self.chat("slow test"))
        self.assertEqual(code, 200)
        self.assertEqual(result["choices"][0]["message"]["content"], even_g2_bridge.EVEN_AI_PENDING)
        self.assertEqual([call.args[0] for call in upstream.call_args_list], ["POST", "POST", "GET"])
        request_id = upstream.call_args_list[1].args[2]["requestId"]
        self.assertEqual(saved_at_poll, [{
            "target": {"xangi": even_g2_bridge.XANGI_BASE_URL, "agent": ""},
            "sessionId": "g2-session",
            "latestRequestId": request_id,
        }])
        self.assertIn("さっきの返事", result["choices"][0]["message"]["content"])

    @patch.object(even_g2_bridge, "request_json")
    def test_previous_answer_only_gets_the_saved_request(self, upstream):
        even_g2_bridge.write_json(even_g2_bridge.EVEN_AI_SETTINGS_FILE, {"agentId": "glasses"})
        even_g2_bridge.write_json(even_g2_bridge.EVEN_AI_SESSION_FILE, {
            "target": {"xangi": even_g2_bridge.XANGI_BASE_URL, "agent": "glasses"},
            "sessionId": "g2-session",
            "latestRequestId": "saved-request",
        })
        original = "元の回答です。\n\n" + "回答の続きです。" * 60
        completed = {"state": "completed", "result": original}
        lookup = ("GET", "/api/sessions/g2-session/turn-requests/saved-request")
        for phrase, turn, expected in (
            ("さっきの返事。", {"state": "running"}, even_g2_bridge.EVEN_AI_PENDING),
            ("さっきのへんじ", completed, original),
            ("さっきの返事を見せて", completed, original),
            ("前の回答", {"state": "running"}, even_g2_bridge.EVEN_AI_PENDING),
            ("前の回答を見せて", completed, original),
            ("前の回答は？", completed, original),
        ):
            with self.subTest(phrase=phrase):
                def request_upstream(method, path, body=None, *, timeout):
                    return {"turn": turn} if (method, path) == lookup else {}

                upstream.reset_mock()
                upstream.side_effect = request_upstream
                code, result = self.request("/v1/chat/completions", body=self.chat(phrase))
                self.assertEqual([call.args[:2] for call in upstream.call_args_list], [lookup])
                self.assertEqual(code, 200)
                self.assertEqual(result["choices"][0]["message"]["content"], expected)

    @patch.object(even_g2_bridge, "request_json")
    def test_previous_answer_without_a_request_for_current_settings_reports_no_history(self, upstream):
        target = {"xangi": even_g2_bridge.XANGI_BASE_URL, "agent": ""}
        for saved in (
            None,
            {"target": target, "sessionId": "g2-session"},
            {
                "target": {**target, "agent": "old-agent"},
                "sessionId": "old-session",
                "latestRequestId": "old-request",
            },
            {
                "target": {**target, "xangi": "https://old.example"},
                "sessionId": "old-session",
                "latestRequestId": "old-request",
            },
        ):
            with self.subTest(saved=saved):
                if saved is not None:
                    even_g2_bridge.write_json(even_g2_bridge.EVEN_AI_SESSION_FILE, saved)
                upstream.reset_mock()
                code, result = self.request("/v1/chat/completions", body=self.chat("前の回答"))
                upstream.assert_not_called()
                self.assertEqual(code, 200)
                self.assertRegex(
                    result["choices"][0]["message"]["content"], r"(回答|履歴).*(ありません|ない)",
                )

    @patch.object(even_g2_bridge, "request_json")
    def test_upstream_busy_reports_unsent_message(self, upstream):
        busy = io.BytesIO(json.dumps({"error": "この会話は処理中です"}).encode())
        upstream.side_effect = [
            {"sessionId": "g2-session"},
            urllib.error.HTTPError("http://localhost/api/chat", 409, "Conflict", {}, busy),
        ]
        code, result = self.request("/v1/chat/completions", body=self.chat("busy test"))
        self.assertEqual(code, 200)
        self.assertEqual(result["choices"][0]["message"]["content"], even_g2_bridge.EVEN_AI_BUSY)
        self.assertEqual(upstream.call_count, 2)


def make_detail(count: int) -> dict:
    return {
        "id": "session-1",
        "title": "Long thread",
        "platform": "discord",
        "messages": [
            {"id": str(index), "role": "user", "content": f"message {index}"}
            for index in range(count)
        ],
    }


class TerminalSessionDetailTest(unittest.TestCase):
    @patch.object(even_g2_bridge, "session_detail", return_value=make_detail(62))
    def test_returns_latest_window_by_default(self, _mock_detail):
        result = even_g2_bridge.terminal_session_detail("session-1", limit=30)

        self.assertEqual(result["start"], 32)
        self.assertEqual(result["end"], 62)
        self.assertEqual(result["totalMessages"], 62)
        self.assertTrue(result["hasOlder"])
        self.assertFalse(result["hasNewer"])
        self.assertEqual(result["messages"][0]["id"], "32")
        self.assertEqual(result["messages"][-1]["id"], "61")

    @patch.object(even_g2_bridge, "session_detail", return_value=make_detail(62))
    def test_returns_requested_window(self, _mock_detail):
        result = even_g2_bridge.terminal_session_detail("session-1", limit=30, start=0)

        self.assertEqual(result["start"], 0)
        self.assertEqual(result["end"], 30)
        self.assertFalse(result["hasOlder"])
        self.assertTrue(result["hasNewer"])
        self.assertEqual(result["messages"][0]["id"], "0")
        self.assertEqual(result["messages"][-1]["id"], "29")

    @patch.object(even_g2_bridge, "session_detail", return_value=make_detail(62))
    def test_returns_final_partial_window(self, _mock_detail):
        result = even_g2_bridge.terminal_session_detail("session-1", limit=30, start=60)

        self.assertEqual(result["start"], 60)
        self.assertEqual(result["end"], 62)
        self.assertEqual([message["id"] for message in result["messages"]], ["60", "61"])


class TerminalSessionListTest(unittest.TestCase):
    @patch.object(even_g2_bridge, "discord_channel_contexts", return_value={})
    @patch.object(even_g2_bridge, "session_latest_message", return_value=("", ""))
    @patch.object(even_g2_bridge, "request_json")
    def test_recent_idle_session_is_not_hidden_by_old_idle_session(
        self,
        mock_request_json,
        _mock_latest_message,
        _mock_discord_contexts,
    ):
        mock_request_json.return_value = {
            "sessions": [
                {
                    "id": "old-idle",
                    "title": "Old completed session",
                    "platform": "discord",
                    "updatedAt": "2026-07-25T15:49:35.040Z",
                    "isActive": False,
                },
                {
                    "id": "recent-idle",
                    "title": "Recent completed session",
                    "platform": "discord",
                    "updatedAt": "2026-07-27T05:50:27.099Z",
                    "isActive": False,
                },
            ]
        }

        result = even_g2_bridge.list_terminal_sessions(limit=12)

        ids = [session["id"] for session in result["sessions"]]
        self.assertEqual(ids, ["recent-idle", "old-idle"])

    @patch.object(even_g2_bridge, "discord_channel_contexts", return_value={})
    @patch.object(even_g2_bridge, "session_latest_message", return_value=("", ""))
    @patch.object(even_g2_bridge, "request_json")
    def test_active_turn_is_busy(
        self,
        mock_request_json,
        _mock_latest_message,
        _mock_discord_contexts,
    ):
        mock_request_json.return_value = {
            "sessions": [
                {
                    "id": "active-turn",
                    "title": "Running session",
                    "platform": "discord",
                    "updatedAt": "2026-07-27T06:37:54.071Z",
                    "isActive": True,
                }
            ]
        }

        result = even_g2_bridge.list_terminal_sessions(limit=12)

        self.assertEqual(result["sessions"][0]["status"], "busy")
        self.assertTrue(result["sessions"][0]["isActive"])

    @patch.object(even_g2_bridge, "discord_channel_contexts", return_value={})
    @patch.object(even_g2_bridge, "session_latest_message", return_value=("", ""))
    @patch.object(even_g2_bridge, "request_json")
    def test_inactive_session_is_idle_even_with_future_timeout(
        self,
        mock_request_json,
        _mock_latest_message,
        _mock_discord_contexts,
    ):
        mock_request_json.return_value = {
            "sessions": [
                {
                    "id": "completed-turn",
                    "title": "Completed session",
                    "platform": "discord",
                    "updatedAt": "2026-07-27T06:37:54.071Z",
                    "isActive": False,
                    "timeoutAt": 9_999_999_999_999,
                }
            ]
        }

        result = even_g2_bridge.list_terminal_sessions(limit=12)

        self.assertEqual(result["sessions"][0]["status"], "idle")
        self.assertFalse(result["sessions"][0]["isActive"])

    @patch.object(even_g2_bridge.time, "time", return_value=1_000)
    @patch.object(even_g2_bridge, "discord_channel_contexts", return_value={})
    @patch.object(even_g2_bridge, "session_latest_message", return_value=("", ""))
    @patch.object(even_g2_bridge, "request_json")
    def test_invalid_and_expired_timeouts_are_idle(
        self,
        mock_request_json,
        _mock_latest_message,
        _mock_discord_contexts,
        _mock_time,
    ):
        mock_request_json.return_value = {
            "sessions": [
                {
                    "id": f"invalid-{index}",
                    "title": f"Invalid timeout {value}",
                    "platform": "discord",
                    "updatedAt": f"2026-07-27T06:37:5{index}.071Z",
                    "timeoutAt": value,
                }
                for index, value in enumerate(("0", "not-a-time", "Infinity", 999_000))
            ]
        }

        result = even_g2_bridge.list_terminal_sessions(limit=12)

        self.assertTrue(all(session["status"] == "idle" for session in result["sessions"]))
        self.assertTrue(all(not session["isActive"] for session in result["sessions"]))
        self.assertTrue(all(session["remainingSec"] == 0 for session in result["sessions"]))

    @patch.object(even_g2_bridge, "discord_channel_contexts", return_value={})
    @patch.object(even_g2_bridge, "session_latest_message", return_value=("", ""))
    @patch.object(even_g2_bridge, "request_json")
    def test_recent_web_session_is_not_hidden_by_discord_priority(
        self,
        mock_request_json,
        _mock_latest_message,
        _mock_discord_contexts,
    ):
        old_discord_sessions = [
            {
                "id": f"discord-{index}",
                "title": f"Discord {index}",
                "platform": "discord",
                "updatedAt": f"2026-07-18T{index:02d}:00:00.000Z",
            }
            for index in range(12)
        ]
        mock_request_json.return_value = {
            "sessions": [
                *old_discord_sessions,
                {
                    "id": "new-web-session",
                    "title": "Even G2 Terminal",
                    "platform": "web",
                    "updatedAt": "2026-07-19T04:54:39.615Z",
                },
            ]
        }

        result = even_g2_bridge.list_terminal_sessions(limit=12)

        ids = [session["id"] for session in result["sessions"]]
        self.assertEqual(ids[0], "new-web-session")
        self.assertIn("new-web-session", ids)


class TerminalCandidateTest(unittest.TestCase):
    @patch.object(even_g2_bridge, "terminal_session_detail")
    def test_returns_only_stored_ai_candidates(self, mock_detail):
        mock_detail.return_value = {
            "messages": [
                {
                    "role": "assistant",
                    "content": "answer",
                    "replySuggestions": ["続けて", "詳しく教えて"],
                }
            ]
        }

        result = even_g2_bridge.generate_terminal_candidates({"session_id": "session-1"})

        self.assertEqual(
            result["candidates"],
            [{"text": "続けて"}, {"text": "詳しく教えて"}],
        )

    @patch.object(even_g2_bridge, "terminal_session_detail")
    def test_does_not_add_fixed_candidates(self, mock_detail):
        mock_detail.return_value = {
            "messages": [{"role": "assistant", "content": "answer"}]
        }

        result = even_g2_bridge.generate_terminal_candidates({"session_id": "session-1"})

        self.assertEqual(result["candidates"], [])

    @patch.object(even_g2_bridge, "terminal_session_detail")
    def test_does_not_reuse_candidates_after_a_new_user_message(self, mock_detail):
        mock_detail.return_value = {
            "messages": [
                {
                    "role": "assistant",
                    "content": "answer",
                    "replySuggestions": ["古い候補"],
                },
                {"role": "user", "content": "new question"},
            ]
        }

        result = even_g2_bridge.generate_terminal_candidates({"session_id": "session-1"})

        self.assertEqual(result["candidates"], [])


class DiscordReplyTest(unittest.TestCase):
    @patch.object(even_g2_bridge, "send_terminal_message")
    @patch.object(even_g2_bridge, "terminal_session_summary")
    def test_web_post_continues_the_selected_web_session(
        self,
        mock_summary,
        mock_send_terminal_message,
    ):
        mock_summary.return_value = {
            "id": "web-session-1",
            "platform": "web",
        }
        mock_send_terminal_message.return_value = {"ok": True}

        result = even_g2_bridge.post_terminal_session_message(
            {"session_id": "web-session-1", "text": "続きをお願いします"}
        )

        self.assertEqual(result, {"ok": True})
        mock_send_terminal_message.assert_called_once_with(
            {
                "appSessionId": "web-session-1",
                "source": "even-g2",
                "text": "続きをお願いします",
            }
        )

    @patch.object(even_g2_bridge, "discord_request")
    def test_adds_and_removes_processing_reaction(self, mock_discord_request):
        even_g2_bridge.discord_add_reaction(
            "123456789012345678",
            "123456789012345679",
            "👀",
        )
        even_g2_bridge.discord_remove_reaction(
            "123456789012345678",
            "123456789012345679",
            "👀",
        )

        path = (
            "/channels/123456789012345678/messages/123456789012345679"
            "/reactions/%F0%9F%91%80/@me"
        )
        self.assertEqual(
            mock_discord_request.call_args_list,
            [
                unittest.mock.call("PUT", path),
                unittest.mock.call("DELETE", path),
            ],
        )

    @patch.object(even_g2_bridge.threading, "Thread")
    @patch.object(even_g2_bridge, "terminal_session_summary")
    def test_starts_worker_for_the_selected_discord_session(
        self,
        mock_summary,
        mock_thread,
    ):
        mock_summary.return_value = {
            "id": "session-1",
            "platform": "discord",
            "contextKey": "123456789012345678",
        }
        result = even_g2_bridge.post_terminal_session_message(
            {"session_id": "session-1", "text": "長い作業をして"}
        )

        mock_thread.assert_called_once_with(
            target=even_g2_bridge.discord_reply_worker,
            args=(
                result["reply_job_id"],
                "session-1",
                "長い作業をして",
            ),
            daemon=True,
        )
        mock_thread.return_value.start.assert_called_once_with()

    @patch.object(even_g2_bridge, "set_reply_job")
    @patch.object(
        even_g2_bridge,
        "continue_discord_session",
        return_value={"ok": True, "response": "完了しました"},
    )
    def test_worker_continues_the_selected_discord_session(
        self,
        mock_continue,
        mock_set_job,
    ):
        even_g2_bridge.discord_reply_worker(
            "job-1",
            "session-1",
            "長い作業をして",
        )

        mock_continue.assert_called_once_with("session-1", "長い作業をして")
        self.assertEqual(mock_set_job.call_args_list[0], unittest.mock.call("job-1", status="running"))
        self.assertEqual(mock_set_job.call_args_list[-1].kwargs["status"], "done")
        self.assertEqual(
            mock_set_job.call_args_list[-1].kwargs["reply"],
            {"content": "完了しました"},
        )

    @patch.object(even_g2_bridge, "request_json")
    def test_discord_continue_uses_the_selected_session_id(self, mock_request_json):
        mock_request_json.return_value = {"ok": True, "response": "続きの回答"}

        result = even_g2_bridge.continue_discord_session("session/1", "続きをお願いします")

        self.assertEqual(result["response"], "続きの回答")
        mock_request_json.assert_called_once_with(
            "POST",
            "/api/sessions/session%2F1/discord-continue",
            {"message": "続きをお願いします"},
            timeout=even_g2_bridge.DISCORD_REPLY_TIMEOUT_SEC,
        )


if __name__ == "__main__":
    unittest.main()
