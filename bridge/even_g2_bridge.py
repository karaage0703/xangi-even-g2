#!/usr/bin/env python3
"""Even Realities G2 <-> xangi bridge.

Even Hub 専用アプリから呼ばれる HTTP bridge。
G2 マイク音声の STT、xangi terminal session 操作、Discord 投稿を中継する。

依存なし（Python 標準ライブラリのみ）。設定はすべて環境変数。
  EVEN_BRIDGE_TOKEN   受け付ける Bearer トークン（未設定なら認証スキップ・ローカル用）
  EVEN_BRIDGE_PORT    待受ポート（既定 8791）
  EVEN_BRIDGE_HOST    待受アドレス（既定 0.0.0.0）
  XANGI_BASE_URL      橋渡し先 xangi Web Chat（既定 http://127.0.0.1:3100）
  EVEN_MAX_CHARS      返答の最大文字数（既定 400）
  EVEN_AI_AGENT_ID    Even AI専用セッションのxangiエージェントID（空欄は既定）
  EVEN_AI_REPLY_TIMEOUT_SEC Even AIで最終回答を待つ秒数（既定 27）
  EVEN_HISTORY_MESSAGE_MAX_CHARS G2履歴へ渡す1メッセージ最大文字数（既定 60000）
  EVEN_DISCORD_REPLY_TIMEOUT_SEC Discord返信生成の待ち時間（既定 1800）
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import urllib.error
import urllib.parse
import uuid
import wave
from http.server import BaseHTTPRequestHandler
from pathlib import Path

if __package__:
    from .even_ai_settings import (
        even_ai_session_generation, read_agent_id, write_json,
    )
else:
    from even_ai_settings import (
        even_ai_session_generation, read_agent_id, write_json,
    )

TOKEN = os.environ.get("EVEN_BRIDGE_TOKEN", "").strip()
PORT = int(os.environ.get("EVEN_BRIDGE_PORT", "8791"))
HOST = os.environ.get("EVEN_BRIDGE_HOST", "0.0.0.0")
XANGI_BASE_URL = os.environ.get("XANGI_BASE_URL", "http://127.0.0.1:3100").rstrip("/")
MAX_CHARS = int(os.environ.get("EVEN_MAX_CHARS", "400"))
EVEN_AI_MODEL = "openclaw"  # Even AI sends this compatibility label.
EVEN_AI_PENDING = "返事を作成中です。少し待って「さっきの返事」と話しかけてください。"
EVEN_AI_BUSY = "前の発話を処理中です。今回は受け付けていません。「さっきの返事」で確認できます。"
EVEN_AI_NO_PREVIOUS_REPLY = "この会話に取り出せる前の回答がありません。"
EVEN_AI_LINKED_CREATION_PENDING = "連携先で会話を作れたか、まだ確認できていません。少し待ってから、最初の発話をもう一度送ってください。"
EVEN_AI_PREVIOUS_REPLY_PHRASES = {
    "さっきの返事", "さっきのへんじ", "さっきの返事は",
    "さっきの返事を見せて", "さっきの返事を見せてください",
    "さっきの返事を読んで", "さっきの返事を教えて",
    "前の回答", "前の回答は", "前の回答を見せて", "前の回答を見せてください",
    "前の回答を表示して", "前の回答を読んで", "前の回答を教えて", "前の回答を教えてください",
    "previous answer", "show the previous answer",
}
EVEN_AI_AGENT_ID = os.environ.get("EVEN_AI_AGENT_ID", "").strip()
EVEN_AI_SETTINGS_FILE = (
    Path(settings_file) if (settings_file := os.environ.get("EVEN_AI_SETTINGS_FILE")) else None
)
EVEN_AI_REPLY_TIMEOUT = float(os.environ.get("EVEN_AI_REPLY_TIMEOUT_SEC", "27"))
EVEN_AI_SESSION_FILE = Path(os.environ.get(
    "EVEN_AI_SESSION_FILE", str(Path(__file__).with_name(".even-ai-session.local"))
))
EVEN_AI_LOCK = threading.Lock()
HISTORY_MESSAGE_MAX_CHARS = int(os.environ.get("EVEN_HISTORY_MESSAGE_MAX_CHARS", "60000"))
DISCORD_REPLY_TIMEOUT_SEC = float(os.environ.get("EVEN_DISCORD_REPLY_TIMEOUT_SEC", "1800"))
DISCORD_REPLY_JOB_TTL_SEC = float(os.environ.get("EVEN_DISCORD_REPLY_JOB_TTL_SEC", "3600"))
DISCORD_BOT_TOKEN = (
    os.environ.get("DISCORD_BOT_TOKEN", "") or os.environ.get("DISCORD_TOKEN", "")
).strip()
DISCORD_GUILD_ID = os.environ.get("DISCORD_GUILD_ID", "").strip()
DISCORD_DEFAULT_CHANNEL_ID = os.environ.get("DISCORD_DEFAULT_CHANNEL_ID", "").strip()
DISCORD_API_BASE = os.environ.get("DISCORD_API_BASE", "https://discord.com/api/v10").rstrip("/")
EVEN_DISCORD_SPEAKER_NAME = os.environ.get("EVEN_DISCORD_SPEAKER_NAME", "G2 User").strip()
EVEN_DISCORD_PROCESSING_REACTION = os.environ.get(
    "EVEN_DISCORD_PROCESSING_REACTION",
    "👀",
).strip()
DISCORD_REPLY_JOBS: dict[str, dict] = {}
DISCORD_REPLY_JOBS_LOCK = threading.Lock()
DISCORD_CHANNEL_CONTEXT_CACHE_TTL_SEC = 300.0
DISCORD_CHANNEL_CONTEXT_CACHE: dict[str, dict] = {}
DISCORD_CHANNEL_CONTEXT_CACHE_EXPIRES_AT = 0.0
DISCORD_CHANNEL_CONTEXT_CACHE_LOCK = threading.Lock()
# ---- STT 設定（メガネのマイク音声 -> テキスト）------------------------------
# 既定はローカル Whisper。常駐 STT サーバ（stt_server.py）にまず転送し、不在なら
# transcriber_tool の subprocess にフォールバックする。クラウド STT に替えたいときは
# transcribe_pcm() の中身だけ変えれば、アプリ側の /stt 契約は不変。
# 常駐サーバ URL（stt_server.py）。空文字にすると subprocess 直行。
STT_URL = os.environ.get("EVEN_STT_URL", "http://127.0.0.1:8792/transcribe").strip()
STT_CMD = os.environ.get("EVEN_STT_CMD", "").strip() or (
    shutil.which("transcriber_tool")
    or os.path.expanduser("~/.local/bin/transcriber_tool")
)
STT_MODEL = os.environ.get("EVEN_STT_MODEL", "base")
STT_LANG = os.environ.get("EVEN_STT_LANG", "ja")
STT_TIMEOUT = float(os.environ.get("EVEN_STT_TIMEOUT", "60"))
STT_RATE = int(os.environ.get("EVEN_STT_RATE", "16000"))  # G2 マイク = 16kHz mono s16le


# ---------------------------------------------------------------------------
# 整形: Markdown 除去 + 改行潰し + 文字数トリム（メガネ表示向け）
# ---------------------------------------------------------------------------
def clean_for_glasses(
    text: str,
    max_chars: int = MAX_CHARS,
    collapse_newlines: bool = True,
) -> str:
    if not text:
        return ""
    t = text
    # コードフェンス / インラインコード
    t = re.sub(r"```[\w-]*\n?", "", t)
    t = t.replace("`", "")
    # 見出し記号・引用・リスト先頭記号
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.MULTILINE)
    t = re.sub(r"^\s{0,3}>\s?", "", t, flags=re.MULTILINE)
    t = re.sub(r"^\s{0,3}[-*+]\s+", "・", t, flags=re.MULTILINE)
    # 強調 ** __ * _
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    t = re.sub(r"__(.+?)__", r"\1", t)
    t = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"\1", t)
    # リンク [text](url) -> text、画像 ![..](..) は落とす
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    if collapse_newlines:
        # 短い一覧表示は1行へ寄せる。
        t = re.sub(r"\n{2,}", " / ", t)
        t = t.replace("\n", " ")
        t = re.sub(r"[ \t]{2,}", " ", t).strip()
    else:
        # 長文履歴はアプリ側の pixel pagination に任せるため段落を残す。
        t = re.sub(r"[ \t]{2,}", " ", t)
        t = re.sub(r"\n{3,}", "\n\n", t).strip()
    if len(t) > max_chars:
        t = t[: max_chars - 1].rstrip() + "…"
    return t


def request_json(method: str, path: str, body: dict | None = None, timeout: float = 10.0) -> dict:
    data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{XANGI_BASE_URL}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw) if raw else {}


def even_ai_timeout(deadline: float, limit: float = 5.0) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("xangi reply deadline exceeded")
    return min(remaining, limit)


def read_even_ai_session() -> dict:
    try:
        saved = json.loads(EVEN_AI_SESSION_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    return saved if isinstance(saved, dict) else {}


def even_ai_work_channel(agent_id: str, deadline: float) -> dict | None:
    if not agent_id:
        return None
    catalog = request_json("GET", "/api/agents", timeout=even_ai_timeout(deadline))
    agents = catalog.get("agents")
    if not isinstance(agents, list):
        raise RuntimeError("xangi agent list unavailable")
    agent = next(
        (item for item in agents if isinstance(item, dict) and item.get("id") == agent_id),
        None,
    )
    if agent is None:
        raise RuntimeError("configured xangi agent is missing")
    channel = agent.get("workChannel")
    if channel is None:
        return None
    if (
        not isinstance(channel, dict)
        or channel.get("platform") not in ("discord", "slack")
        or not isinstance(channel.get("channelId"), str)
        or not channel["channelId"]
    ):
        raise RuntimeError("invalid xangi agent work channel")
    return {"platform": channel["platform"], "channelId": channel["channelId"]}


class EvenAiLinkedCreationPending(Exception):
    pass


def even_ai_linked_session_options(target: dict, saved: dict, message: str) -> dict:
    # Reuse the creation request ID if the upstream accepted the original request
    # but the bridge did not receive its response before the timeout.
    message_hash = hashlib.sha256(message.encode("utf-8")).hexdigest()
    pending = saved.get("pendingCreation")
    if isinstance(pending, dict) and pending.get("target") == target:
        if pending.get("messageHash") != message_hash:
            raise EvenAiLinkedCreationPending()
        request_id = pending["requestId"]
    else:
        request_id = uuid.uuid4().hex
        saved["pendingCreation"] = {
            "target": target, "messageHash": message_hash, "requestId": request_id,
        }
        write_json(EVEN_AI_SESSION_FILE, saved)
    return {
        "mode": "linked",
        "agentId": target["agent"],
        "expectedAgentId": target["agent"],
        "expectedChannel": target["workChannel"],
        "message": message,
        "requestId": request_id,
    }


def even_ai_session(
    deadline: float, agent_id: str, *, work_channel: dict | None = None,
    message: str = "", generation: str = "", replace: bool = False,
) -> str:
    target = {"xangi": XANGI_BASE_URL, "agent": agent_id}
    if work_channel is not None:
        target["workChannel"] = work_channel
    if generation:
        target["generation"] = generation
    saved = read_even_ai_session()
    if not replace:
        session_id = saved.get("sessionId")
        if saved.get("target") == target and isinstance(session_id, str) and session_id:
            return session_id

    options = {"agentId": agent_id} if agent_id else {}
    if work_channel is not None:
        options = even_ai_linked_session_options(target, saved, message)
    try:
        session_id = request_json(
            "POST", "/api/sessions", options,
            timeout=even_ai_timeout(deadline, 12.0 if work_channel is not None else 5.0),
        ).get("sessionId")
    except (TimeoutError, urllib.error.URLError) as exc:
        timed_out = isinstance(exc, TimeoutError) or (
            isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError)
        )
        if work_channel is not None and timed_out:
            raise EvenAiLinkedCreationPending() from exc
        raise
    if not isinstance(session_id, str) or not session_id:
        raise RuntimeError("xangi sessionId missing")

    write_json(EVEN_AI_SESSION_FILE, {"target": target, "sessionId": session_id})
    return session_id


def even_ai_turn_status(session_id: str, request_id: str, deadline: float) -> dict:
    base = f"/api/sessions/{urllib.parse.quote(session_id, safe='')}"
    path = f"{base}/turn-requests/{urllib.parse.quote(request_id, safe='')}"
    return request_json("GET", path, timeout=even_ai_timeout(deadline)).get("turn", {})


def even_ai_previous_reply(agent_id: str, deadline: float) -> str:
    saved = read_even_ai_session()
    target = saved.get("target")
    if (
        not isinstance(target, dict)
        or target.get("xangi") != XANGI_BASE_URL
        or target.get("agent") != agent_id
    ):
        return EVEN_AI_NO_PREVIOUS_REPLY
    session_id, request_id = saved.get("sessionId"), saved.get("latestRequestId")
    if (
        not isinstance(session_id, str) or not session_id
        or not isinstance(request_id, str) or not request_id
    ):
        return EVEN_AI_NO_PREVIOUS_REPLY
    try:
        turn = even_ai_turn_status(session_id, request_id, deadline)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            exc.close()
            return EVEN_AI_NO_PREVIOUS_REPLY
        raise
    if turn.get("state") in ("accepted", "running"):
        return EVEN_AI_PENDING
    if turn.get("state") == "completed" and isinstance(turn.get("result"), str):
        reply = clean_for_glasses(
            turn["result"], max_chars=HISTORY_MESSAGE_MAX_CHARS, collapse_newlines=False
        )
        if reply:
            return reply
    return "前の回答を取得できませんでした。もう一度質問してください。"


def even_ai_reply(session_id: str, message: str, deadline: float) -> str:
    base = f"/api/sessions/{urllib.parse.quote(session_id, safe='')}"
    request_id = uuid.uuid4().hex
    accepted = request_json(
        "POST", f"{base}/turns", {"requestId": request_id, "message": message},
        timeout=even_ai_timeout(deadline),
    )
    turn = accepted.get("turn", {})
    saved = read_even_ai_session()
    if saved.get("sessionId") == session_id:
        saved["latestRequestId"] = request_id
        write_json(EVEN_AI_SESSION_FILE, saved)
    while turn.get("state") in ("accepted", "running"):
        try:
            time.sleep(min(even_ai_timeout(deadline), 0.25))
            turn = even_ai_turn_status(session_id, request_id, deadline)
        except TimeoutError:
            print("[bridge] Even AI reply still pending at deadline", file=sys.stderr)
            return EVEN_AI_PENDING
        except urllib.error.HTTPError as exc:
            # Submission succeeded. A lookup failure must never cause a resubmission.
            exc.close()
            raise RuntimeError("xangi lost the turn status") from exc
    result = turn.get("result") if turn.get("state") == "completed" else None
    answer = clean_for_glasses(result) if isinstance(result, str) else ""
    if not answer:
        raise RuntimeError("xangi returned no final reply")
    return answer


def clean_session_message_content(content: object, max_chars: int = 120) -> str:
    if isinstance(content, dict):
        result = content.get("result")
        content = result if isinstance(result, str) else json.dumps(content, ensure_ascii=False)
    text = str(content or "")
    lines = []
    skip_rest = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[チャンネルルール"):
            skip_rest = True
        if skip_rest:
            continue
        if stripped.startswith("[runtime]"):
            continue
        if stripped.startswith("[プラットフォーム:"):
            continue
        if stripped.startswith("[チャンネル:"):
            continue
        if stripped.startswith("[発言者:"):
            continue
        if stripped.startswith("[現在時刻:"):
            continue
        lines.append(line)
    return clean_for_glasses("\n".join(lines), max_chars=max_chars, collapse_newlines=False)


def session_detail(session_id: str) -> dict:
    sid = str(session_id or "").strip()
    if not sid:
        raise ValueError("session_id is required")
    return request_json(
        "GET",
        f"/api/sessions/{urllib.parse.quote(sid, safe='')}",
        None,
        timeout=2.0,
    )


def session_latest_message(session_id: str) -> tuple[str, str]:
    try:
        detail = session_detail(session_id)
    except Exception as e:
        print(f"[bridge] WARN: session detail failed for {session_id}: {e}", file=sys.stderr)
        return "", ""
    messages = detail.get("messages", []) if isinstance(detail, dict) else []
    if not isinstance(messages, list):
        return "", ""
    for msg in reversed(messages):
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "")
        if role not in ("user", "assistant"):
            continue
        text = clean_session_message_content(msg.get("content"), max_chars=120)
        if text:
            return role, text
    return "", ""


def terminal_session_detail(
    session_id: str,
    limit: int = 20,
    start: int | None = None,
) -> dict:
    detail = session_detail(session_id)
    messages = detail.get("messages", []) if isinstance(detail, dict) else []
    if not isinstance(messages, list):
        messages = []
    safe_limit = max(1, min(50, int(limit or 20)))
    cleaned_messages = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "")
        if role not in ("user", "assistant"):
            continue
        text = clean_session_message_content(
            msg.get("content"),
            max_chars=HISTORY_MESSAGE_MAX_CHARS,
        )
        if not text:
            continue
        item = {
            "id": str(msg.get("id") or ""),
            "role": role,
            "content": text,
            "createdAt": str(msg.get("createdAt") or ""),
        }
        raw_suggestions = msg.get("replySuggestions")
        if isinstance(raw_suggestions, list):
            suggestions: list[str] = []
            seen: set[str] = set()
            for value in raw_suggestions:
                if not isinstance(value, str):
                    continue
                candidate = clean_for_glasses(value, max_chars=60, collapse_newlines=True)
                if not candidate or candidate in seen:
                    continue
                seen.add(candidate)
                suggestions.append(candidate)
                if len(suggestions) >= 5:
                    break
            if suggestions:
                item["replySuggestions"] = suggestions
        cleaned_messages.append(item)
    total_messages = len(cleaned_messages)
    if start is None:
        slice_start = max(0, total_messages - safe_limit)
    else:
        slice_start = max(0, min(int(start), total_messages))
    slice_end = min(total_messages, slice_start + safe_limit)
    cleaned = cleaned_messages[slice_start:slice_end]
    return {
        "id": str(detail.get("id") or session_id),
        "title": clean_for_glasses(str(detail.get("title") or session_id), max_chars=80),
        "platform": str(detail.get("platform") or ""),
        "messages": cleaned,
        "start": slice_start,
        "end": slice_end,
        "totalMessages": total_messages,
        "hasOlder": slice_start > 0,
        "hasNewer": slice_end < total_messages,
    }


def remaining_seconds(timeout_at: object) -> int:
    try:
        target = int(float(str(timeout_at or "0")))
    except (TypeError, ValueError, OverflowError):
        return 0
    if target <= 0:
        return 0
    return max(0, int(round((target - time.time() * 1000) / 1000)))


def create_terminal_session(title: str) -> dict:
    created = request_json("POST", "/api/sessions", {})
    session_id = str(created.get("sessionId") or "")
    if not session_id:
        raise RuntimeError("xangi sessionId missing")
    request_json(
        "PATCH",
        f"/api/sessions/{urllib.parse.quote(session_id, safe='')}",
        {"title": title or "Even G2 Terminal"},
    )
    thread_id = f"web:{session_id}"
    return {
        "session_id": session_id,
        "thread_id": thread_id,
        "events_url": f"/terminal/events?thread_id={urllib.parse.quote(thread_id, safe='')}",
        "inbox_url": "/terminal/inbox",
    }


def terminal_session_from_id(session_id: str) -> dict:
    sid = str(session_id or "").strip()
    if not sid:
        raise ValueError("session_id is required")
    thread_id = f"web:{sid}"
    return {
        "session_id": sid,
        "thread_id": thread_id,
        "events_url": f"/terminal/events?thread_id={urllib.parse.quote(thread_id, safe='')}",
        "inbox_url": "/terminal/inbox",
    }


def list_terminal_sessions(limit: int = 10) -> dict:
    data = request_json("GET", "/api/sessions", None, timeout=5.0)
    sessions = data.get("sessions", []) if isinstance(data, dict) else []
    safe_limit = max(1, min(20, int(limit or 10)))
    candidates = []
    for s in sessions:
        if not isinstance(s, dict):
            continue
        platform = str(s.get("platform") or "")
        # G2 から操作できる主対象は web session だが、作業監視用途では
        # Discord/Slack の進行状態も見たいので一覧には含める。
        if platform not in ("web", "discord", "slack"):
            continue
        sid = str(s.get("id") or "")
        title = clean_for_glasses(str(s.get("title") or sid), max_chars=80)
        if not sid:
            continue
        timeout_at = s.get("timeoutAt")
        remaining_sec = remaining_seconds(timeout_at)
        is_busy = s.get("isActive") is True
        candidates.append(
            {
                "id": sid,
                "title": title or sid,
                "platform": platform,
                "contextKey": str(s.get("contextKey") or ""),
                "updatedAt": str(s.get("updatedAt") or ""),
                "messageCount": int(s.get("messageCount") or 0),
                "status": "busy" if is_busy else "idle",
                "isActive": is_busy,
                "timeoutAt": str(timeout_at or ""),
                "timeoutMs": int(s.get("timeoutMs") or 0),
                "remainingSec": remaining_sec,
                "lastRole": "",
                "lastMessage": "",
            }
        )
    candidates.sort(key=session_sort_key, reverse=True)
    out = candidates[:safe_limit]
    discord_contexts: dict[str, dict] = {}
    if any(item.get("platform") == "discord" for item in out):
        try:
            discord_contexts = discord_channel_contexts()
        except Exception as e:  # noqa: BLE001
            print(f"[bridge] WARN: Discord channel context lookup failed: {e}", file=sys.stderr)
    for item in out:
        if item.get("platform") == "discord":
            context = discord_contexts.get(str(item.get("contextKey") or ""))
            if context:
                item.update(context)
        last_role, last_message = session_latest_message(item["id"])
        item["lastRole"] = last_role
        item["lastMessage"] = last_message
    return {
        "sessions": out,
        "new_session": {"id": "__new__", "title": "+ New Session"},
    }


def session_sort_key(item: dict) -> tuple[str, int, int]:
    platform_priority = 2 if item.get("platform") in ("discord", "slack") else 1
    return (
        str(item.get("updatedAt") or ""),
        1 if item.get("isActive") else 0,
        platform_priority,
    )


def terminal_session_summary(session_id: str) -> dict:
    sid = str(session_id or "").strip()
    if not sid:
        raise ValueError("session_id is required")
    data = request_json("GET", "/api/sessions", None, timeout=5.0)
    sessions = data.get("sessions", []) if isinstance(data, dict) else []
    if not isinstance(sessions, list):
        sessions = []
    for s in sessions:
        if isinstance(s, dict) and str(s.get("id") or "") == sid:
            return s
    # /api/sessions/:id does not currently include contextKey, but it still lets
    # callers distinguish missing sessions from transient list failures.
    detail = session_detail(sid)
    if isinstance(detail, dict) and detail.get("id"):
        return detail
    raise ValueError("session not found")


def send_terminal_message(body: dict) -> dict:
    session_id = str(body.get("appSessionId") or body.get("session_id") or "").strip()
    text = str(body.get("text") or "").strip()
    if not session_id:
        raise ValueError("appSessionId is required")
    if not text:
        raise ValueError("text is required")
    payload = {
        "appSessionId": session_id,
        "source": str(body.get("source") or "even-g2"),
        "text": text,
    }
    return request_json("POST", "/api/terminal/inbox", payload, timeout=5.0)


def set_reply_job(job_id: str, **updates: object) -> None:
    with DISCORD_REPLY_JOBS_LOCK:
        job = DISCORD_REPLY_JOBS.setdefault(
            job_id,
            {
                "job_id": job_id,
                "status": "queued",
                "created_at": time.time(),
                "updated_at": time.time(),
            },
        )
        job.update(updates)
        job["updated_at"] = time.time()


def get_reply_job(job_id: str) -> dict:
    prune_reply_jobs()
    with DISCORD_REPLY_JOBS_LOCK:
        job = DISCORD_REPLY_JOBS.get(job_id)
        if not job:
            return {"ok": True, "job_id": job_id, "status": "expired"}
        out = {
            "ok": True,
            "job_id": job_id,
            "status": str(job.get("status") or "queued"),
        }
        if job.get("reply"):
            out["reply"] = job["reply"]
        if job.get("error"):
            out["error"] = str(job.get("error") or "")
        return out


def prune_reply_jobs() -> None:
    now = time.time()
    with DISCORD_REPLY_JOBS_LOCK:
        expired = [
            job_id
            for job_id, job in DISCORD_REPLY_JOBS.items()
            if now - float(job.get("created_at") or now) > DISCORD_REPLY_JOB_TTL_SEC
        ]
        for job_id in expired:
            DISCORD_REPLY_JOBS.pop(job_id, None)


def continue_discord_session(session_id: str, text: str) -> dict:
    sid = urllib.parse.quote(str(session_id or "").strip(), safe="")
    if not sid:
        raise ValueError("session_id is required")
    return request_json(
        "POST",
        f"/api/sessions/{sid}/discord-continue",
        {"message": text},
        timeout=DISCORD_REPLY_TIMEOUT_SEC,
    )


def discord_reply_worker(job_id: str, session_id: str, text: str) -> None:
    set_reply_job(job_id, status="running")
    try:
        result = continue_discord_session(session_id, text)
        cleaned = clean_for_glasses(
            str(result.get("response") or ""),
            max_chars=HISTORY_MESSAGE_MAX_CHARS,
            collapse_newlines=False,
        ) or "(応答が空でした)"
    except Exception as e:  # noqa: BLE001
        print(f"[bridge] WARN: discord async reply failed: {e}", file=sys.stderr)
        cleaned = f"(Even G2 bridge error: {e})"
        set_reply_job(job_id, status="error", error=str(e), reply={"content": cleaned})
        return
    set_reply_job(job_id, status="done", reply={"content": cleaned})


def post_terminal_session_message(body: dict) -> dict:
    session_id = str(body.get("session_id") or body.get("sessionId") or body.get("appSessionId") or "").strip()
    text = str(body.get("text") or body.get("content") or "").strip()
    if not session_id:
        raise ValueError("session_id is required")
    if not text:
        raise ValueError("text is required")
    summary = terminal_session_summary(session_id)
    platform = str(summary.get("platform") or "web")
    if platform == "discord":
        job_id = f"discord-{int(time.time() * 1000)}-{session_id}"
        set_reply_job(
            job_id,
            status="queued",
            session_id=session_id,
        )
        threading.Thread(
            target=discord_reply_worker,
            args=(job_id, session_id, text),
            daemon=True,
        ).start()
        return {"ok": True, "reply": "queued", "reply_job_id": job_id}
    if platform == "web":
        return send_terminal_message(
            {
                "appSessionId": session_id,
                "source": str(body.get("source") or "even-g2"),
                "text": text,
            }
        )
    raise ValueError(f"{platform or 'unknown'} session is read-only")


def generate_terminal_candidates(body: dict) -> dict:
    session_id = str(body.get("session_id") or body.get("sessionId") or "").strip()
    if not session_id:
        raise ValueError("session_id is required")
    detail = terminal_session_detail(session_id, limit=20)
    candidates: list[str] = []
    messages = detail.get("messages", []) if isinstance(detail, dict) else []
    for message in reversed(messages if isinstance(messages, list) else []):
        if not isinstance(message, dict):
            continue
        if message.get("role") != "assistant":
            break
        stored = message.get("replySuggestions")
        if isinstance(stored, list):
            candidates = [value for value in stored if isinstance(value, str) and value.strip()]
        break
    return {
        "ok": True,
        "candidates": [{"text": c} for c in candidates[:5]],
    }


# ---------------------------------------------------------------------------
# Discord Bot API（G2 からチャンネルを読み、確認後に投稿する）
# ---------------------------------------------------------------------------
def discord_request(
    method: str,
    path: str,
    body: dict | None = None,
    timeout: float = 10.0,
) -> object:
    if not DISCORD_BOT_TOKEN:
        raise RuntimeError("DISCORD_BOT_TOKEN is not configured")
    data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{DISCORD_API_BASE}{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Bot {DISCORD_BOT_TOKEN}",
            "Content-Type": "application/json",
            "User-Agent": "xangi-even-g2-bridge",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"Discord HTTP {e.code}: {detail}") from e


def discord_guild_ids() -> list[str]:
    if DISCORD_GUILD_ID:
        return [DISCORD_GUILD_ID]
    guilds = discord_request("GET", "/users/@me/guilds")
    if not isinstance(guilds, list):
        return []
    return [str(g.get("id")) for g in guilds if isinstance(g, dict) and g.get("id")]


def discord_channel_contexts() -> dict[str, dict]:
    global DISCORD_CHANNEL_CONTEXT_CACHE_EXPIRES_AT
    with DISCORD_CHANNEL_CONTEXT_CACHE_LOCK:
        now = time.monotonic()
        if now < DISCORD_CHANNEL_CONTEXT_CACHE_EXPIRES_AT:
            return {key: dict(value) for key, value in DISCORD_CHANNEL_CONTEXT_CACHE.items()}

        contexts: dict[str, dict] = {}
        for gid in discord_guild_ids():
            quoted_gid = urllib.parse.quote(gid, safe="")
            raw_channels = discord_request("GET", f"/guilds/{quoted_gid}/channels")
            if not isinstance(raw_channels, list):
                raw_channels = []
            for channel in raw_channels:
                if not isinstance(channel, dict):
                    continue
                channel_id = str(channel.get("id") or "")
                name = str(channel.get("name") or "").strip()
                if not channel_id or not name:
                    continue
                contexts[channel_id] = {
                    "channelName": name,
                    "parentChannelName": "",
                    "isThread": False,
                }

            active = discord_request("GET", f"/guilds/{quoted_gid}/threads/active")
            threads = active.get("threads", []) if isinstance(active, dict) else []
            if not isinstance(threads, list):
                threads = []
            for thread in threads:
                if not isinstance(thread, dict):
                    continue
                thread_id = str(thread.get("id") or "")
                name = str(thread.get("name") or "").strip()
                if not thread_id or not name:
                    continue
                parent_id = str(thread.get("parent_id") or "")
                parent = contexts.get(parent_id, {})
                contexts[thread_id] = {
                    "channelName": name,
                    "parentChannelName": str(parent.get("channelName") or ""),
                    "isThread": True,
                }

        DISCORD_CHANNEL_CONTEXT_CACHE.clear()
        DISCORD_CHANNEL_CONTEXT_CACHE.update(contexts)
        DISCORD_CHANNEL_CONTEXT_CACHE_EXPIRES_AT = now + DISCORD_CHANNEL_CONTEXT_CACHE_TTL_SEC
        return {key: dict(value) for key, value in contexts.items()}


def discord_channels() -> dict:
    chans: list[dict] = []
    for gid in discord_guild_ids():
        raw_channels = discord_request("GET", f"/guilds/{urllib.parse.quote(gid, safe='')}/channels")
        if not isinstance(raw_channels, list):
            continue
        for ch in raw_channels:
            if not isinstance(ch, dict):
                continue
            if int(ch.get("type", -1)) not in (0, 5):
                continue
            name = str(ch.get("name") or "")
            cid = str(ch.get("id") or "")
            if not name or not cid:
                continue
            chans.append(
                {
                    "id": cid,
                    "name": name,
                    "guild_id": gid,
                    "position": int(ch.get("position") or 0),
                    "parent_id": str(ch.get("parent_id") or ""),
                }
            )
    chans.sort(key=lambda c: (c["guild_id"], c["position"], c["name"]))
    if DISCORD_DEFAULT_CHANNEL_ID:
        chans.sort(key=lambda c: 0 if c["id"] == DISCORD_DEFAULT_CHANNEL_ID else 1)
    return {
        "channels": chans,
        "default_channel_id": DISCORD_DEFAULT_CHANNEL_ID or (chans[0]["id"] if chans else ""),
    }


def discord_messages(channel_id: str, limit: int = 5) -> dict:
    if not re.fullmatch(r"\d{8,25}", channel_id or ""):
        raise ValueError("invalid channel_id")
    safe_limit = max(1, min(10, int(limit or 5)))
    raw_messages = discord_request(
        "GET",
        f"/channels/{urllib.parse.quote(channel_id, safe='')}/messages?limit={safe_limit}",
    )
    if not isinstance(raw_messages, list):
        raw_messages = []
    messages = []
    for msg in reversed(raw_messages):
        if not isinstance(msg, dict):
            continue
        author = msg.get("author") if isinstance(msg.get("author"), dict) else {}
        content = clean_for_glasses(str(msg.get("content") or ""), max_chars=180)
        if not content and msg.get("attachments"):
            content = "(添付ファイル)"
        messages.append(
            {
                "id": str(msg.get("id") or ""),
                "author": str(author.get("global_name") or author.get("username") or "unknown"),
                "content": content or "(本文なし)",
                "timestamp": str(msg.get("timestamp") or ""),
            }
        )
    return {"messages": messages}


def format_g2_discord_post(content: str) -> str:
    name = EVEN_DISCORD_SPEAKER_NAME or "G2"
    return f"{name}: {content}"


def discord_send_message(
    channel_id: str,
    content: str,
    reply_to_message_id: str | None = None,
) -> dict:
    if not re.fullmatch(r"\d{8,25}", channel_id or ""):
        raise ValueError("invalid channel_id")
    text = str(content or "").strip()
    if not text:
        raise ValueError("content is required")
    text = text[:1900]
    body: dict = {"content": text, "allowed_mentions": {"parse": []}}
    if reply_to_message_id:
        body["message_reference"] = {
            "message_id": str(reply_to_message_id),
            "channel_id": channel_id,
            "fail_if_not_exists": False,
        }
    msg = discord_request(
        "POST",
        f"/channels/{urllib.parse.quote(channel_id, safe='')}/messages",
        body,
    )
    if not isinstance(msg, dict):
        return {"ok": True}
    return {
        "ok": True,
        "id": str(msg.get("id") or ""),
        "channel_id": str(msg.get("channel_id") or channel_id),
        "content": str(msg.get("content") or text),
    }


def discord_reaction_path(channel_id: str, message_id: str, emoji: str) -> str:
    if not re.fullmatch(r"\d{8,25}", channel_id or ""):
        raise ValueError("invalid channel_id")
    if not re.fullmatch(r"\d{8,25}", message_id or ""):
        raise ValueError("invalid message_id")
    value = str(emoji or "").strip()
    if not value:
        raise ValueError("emoji is required")
    return (
        f"/channels/{urllib.parse.quote(channel_id, safe='')}"
        f"/messages/{urllib.parse.quote(message_id, safe='')}"
        f"/reactions/{urllib.parse.quote(value, safe='')}/@me"
    )


def discord_add_reaction(channel_id: str, message_id: str, emoji: str) -> None:
    discord_request("PUT", discord_reaction_path(channel_id, message_id, emoji))


def discord_remove_reaction(channel_id: str, message_id: str, emoji: str) -> None:
    discord_request("DELETE", discord_reaction_path(channel_id, message_id, emoji))


# ---------------------------------------------------------------------------
# STT: 生 PCM (s16le 16kHz mono) を WAV 化してローカル Whisper で文字起こし
# ---------------------------------------------------------------------------
def transcribe_pcm(pcm: bytes) -> str:
    if not pcm:
        return ""
    # 1) 常駐 STT サーバ優先（モデル載せっぱなし、~0.1 秒）
    if STT_URL:
        try:
            req = urllib.request.Request(
                STT_URL, data=pcm, method="POST",
                headers={"Content-Type": "application/octet-stream"},
            )
            with urllib.request.urlopen(req, timeout=STT_TIMEOUT) as resp:
                obj = json.loads(resp.read().decode("utf-8"))
            if "error" in obj:
                raise RuntimeError(obj["error"])
            return (obj.get("text") or "").strip()
        except urllib.error.URLError as e:
            print(
                f"[bridge] STT server unreachable ({e}); fallback to subprocess",
                file=sys.stderr,
            )
    # 2) フォールバック: transcriber_tool subprocess（モデル毎回ロード ~3 秒）
    if not STT_CMD or not os.path.exists(STT_CMD):
        raise RuntimeError(
            f"STT コマンドが見つからない (EVEN_STT_CMD={STT_CMD!r})"
        )
    with tempfile.TemporaryDirectory(prefix="even_stt_") as d:
        wav_path = os.path.join(d, "in.wav")
        out_path = os.path.join(d, "out.txt")
        with wave.open(wav_path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)  # 16-bit
            w.setframerate(STT_RATE)
            w.writeframes(pcm)
        cmd = [
            STT_CMD, "transcribe", wav_path,
            "--model-size", STT_MODEL,
            "--output", out_path,
            "--language", STT_LANG,
            "--device", "auto",
        ]
        try:
            subprocess.run(
                cmd, timeout=STT_TIMEOUT, check=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError("STT タイムアウト")
        except subprocess.CalledProcessError as e:
            tail = (e.stderr or b"").decode("utf-8", "replace")[-300:]
            raise RuntimeError(f"STT 失敗: {tail}")
        try:
            with open(out_path, "r", encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: N802
        sys.stderr.write("[bridge] %s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers", "Authorization, Content-Type"
        )
        self.end_headers()
        self.wfile.write(body)

    def _err(self, code: int, msg: str):
        print(f"[bridge] ERROR {code}: {msg}", file=sys.stderr)
        self._send(code, json.dumps({"error": {"message": msg}}).encode("utf-8"))

    def _authorized(self, allow_query_token: bool = False) -> bool:
        if not TOKEN:
            return True
        auth = self.headers.get("Authorization", "")
        given = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if allow_query_token:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            given = given or (qs.get("token", [""])[0]).strip()
        if given == TOKEN:
            return True
        self._err(401, "invalid token")
        return False

    def _even_ai_authorized(self) -> bool:
        if not TOKEN:
            self._err(503, "Even AI requires a configured bridge token")
            return False
        return self._authorized()

    def _even_ai_chat(self, body: object) -> None:
        messages = body.get("messages") if isinstance(body, dict) else None
        if not isinstance(messages, list) or body.get("stream") is True:
            self._err(400, "Expected a non-streaming chat request with messages")
            return
        user = next(
            (m for m in reversed(messages) if isinstance(m, dict) and m.get("role") == "user"),
            {},
        )
        message = user.get("content")
        if not isinstance(message, str) or not message.strip():
            self._err(400, "A text user message is required")
            return
        if not EVEN_AI_LOCK.acquire(blocking=False):
            self._send_even_ai_reply(EVEN_AI_BUSY)
            return
        failure = None
        try:
            deadline = time.monotonic() + EVEN_AI_REPLY_TIMEOUT
            agent_id = read_agent_id(EVEN_AI_SETTINGS_FILE, EVEN_AI_AGENT_ID)
            message = message.strip()
            phrase = message.rstrip(" 。、！？.!?").casefold()
            if phrase in EVEN_AI_PREVIOUS_REPLY_PHRASES:
                answer = even_ai_previous_reply(agent_id, deadline)
            else:
                generation = even_ai_session_generation(EVEN_AI_SESSION_FILE)
                work_channel = even_ai_work_channel(agent_id, deadline)
                session_id = even_ai_session(
                    deadline, agent_id, work_channel=work_channel, message=message, generation=generation,
                )
                try:
                    answer = even_ai_reply(session_id, message, deadline)
                except urllib.error.HTTPError as exc:
                    if exc.code != 404:
                        raise
                    exc.close()
                    session_id = even_ai_session(
                        deadline, agent_id, work_channel=work_channel, message=message,
                        generation=generation, replace=True,
                    )
                    answer = even_ai_reply(session_id, message, deadline)
        except EvenAiLinkedCreationPending:
            answer = EVEN_AI_LINKED_CREATION_PENDING
        except urllib.error.HTTPError as exc:
            with exc:
                failure = (409 if exc.code == 409 else 502, "xangi rejected the Even AI request")
                if exc.code == 409:
                    try:
                        error = json.loads(exc.read(4096))
                    except (OSError, ValueError):
                        error = {}
                    if isinstance(error, dict) and error.get("error") == "この会話は処理中です":
                        answer = EVEN_AI_BUSY
                        failure = None
        except (TimeoutError, urllib.error.URLError) as exc:
            is_timeout = isinstance(exc, TimeoutError) or (
                isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError)
            )
            failure = (504 if is_timeout else 502, "xangi did not return an Even AI reply")
        except (RuntimeError, OSError, ValueError):
            failure = (502, "xangi did not return an Even AI reply")
        finally:
            EVEN_AI_LOCK.release()
        if failure:
            self._err(*failure)
        else:
            self._send_even_ai_reply(answer)

    def _send_even_ai_reply(self, answer: str) -> None:
        payload = {
            "id": f"chatcmpl-{uuid.uuid4().hex}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": EVEN_AI_MODEL,
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": answer},
                "finish_reason": "stop",
            }],
        }
        self._send(200, json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def do_OPTIONS(self):  # noqa: N802 — WebView の CORS preflight
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers", "Authorization, Content-Type"
        )
        self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")
        if path.endswith("/v1/models"):
            if self._even_ai_authorized():
                payload = {"object": "list", "data": [{"id": EVEN_AI_MODEL, "object": "model"}]}
                self._send(200, json.dumps(payload).encode("utf-8"))
            return
        # ヘルスチェック
        if path in ("", "/", "/health") or path.endswith("/health"):
            self._send(200, json.dumps({"ok": True, "xangi": XANGI_BASE_URL}).encode())
            return
        if path.endswith("/terminal/events"):
            if not self._authorized(allow_query_token=True):
                return
            self._proxy_terminal_events(parsed)
            return
        if path.endswith("/terminal/sessions"):
            if not self._authorized():
                return
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                limit = int((qs.get("limit") or ["10"])[0])
                out = list_terminal_sessions(limit=limit)
            except Exception as e:  # noqa: BLE001
                self._err(502, f"xangi terminal sessions error: {e}")
                return
            self._send(200, json.dumps(out, ensure_ascii=False).encode())
            return
        if path.endswith("/terminal/session"):
            if not self._authorized():
                return
            qs = urllib.parse.parse_qs(parsed.query)
            session_id = (qs.get("session_id") or qs.get("sessionId") or [""])[0].strip()
            try:
                limit = int((qs.get("limit") or ["20"])[0])
                raw_start = (qs.get("start") or [""])[0].strip()
                start = int(raw_start) if raw_start else None
                out = terminal_session_detail(session_id, limit=limit, start=start)
            except ValueError as e:
                self._err(400, str(e))
                return
            except Exception as e:  # noqa: BLE001
                self._err(502, f"xangi terminal session detail error: {e}")
                return
            self._send(200, json.dumps(out, ensure_ascii=False).encode())
            return
        if path.endswith("/terminal/reply"):
            if not self._authorized():
                return
            qs = urllib.parse.parse_qs(parsed.query)
            job_id = (qs.get("job_id") or qs.get("jobId") or [""])[0].strip()
            if not job_id:
                self._err(400, "job_id is required")
                return
            self._send(200, json.dumps(get_reply_job(job_id), ensure_ascii=False).encode())
            return
        if path.endswith("/discord/channels"):
            if not self._authorized():
                return
            try:
                out = discord_channels()
            except Exception as e:  # noqa: BLE001
                self._err(502, f"discord channels error: {e}")
                return
            self._send(200, json.dumps(out, ensure_ascii=False).encode())
            return
        if path.endswith("/discord/messages"):
            if not self._authorized():
                return
            qs = urllib.parse.parse_qs(parsed.query)
            channel_id = (qs.get("channel_id") or qs.get("channelId") or [""])[0].strip()
            try:
                limit = int((qs.get("limit") or ["5"])[0])
                out = discord_messages(channel_id, limit=limit)
            except ValueError as e:
                self._err(400, str(e))
                return
            except Exception as e:  # noqa: BLE001
                self._err(502, f"discord messages error: {e}")
                return
            self._send(200, json.dumps(out, ensure_ascii=False).encode())
            return
        self._err(404, "not found")

    def _proxy_terminal_events(self, parsed: urllib.parse.ParseResult):
        qs = urllib.parse.parse_qs(parsed.query)
        thread_id = (qs.get("thread_id") or qs.get("threadId") or [""])[0].strip()
        query = urllib.parse.urlencode({"thread_id": thread_id}) if thread_id else ""
        upstream = f"{XANGI_BASE_URL}/api/events/stream" + (f"?{query}" if query else "")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            with urllib.request.urlopen(upstream, timeout=65) as resp:
                for raw in resp:
                    self.wfile.write(raw)
                    self.wfile.flush()
        except Exception as e:  # noqa: BLE001
            try:
                payload = {
                    "type": "agent.error",
                    "thread_id": thread_id,
                    "message": f"terminal events proxy error: {e}",
                    "ts": int(time.time()),
                }
                self.wfile.write(f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.flush()
            except Exception:
                pass

    def do_POST(self):  # noqa: N802
        # body は認証より先に必ず読み切る（keep-alive 接続で未読 body が
        # 次リクエストの行として誤パースされるのを防ぐ）
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""

        path = urllib.parse.urlparse(self.path).path.rstrip("/")
        even_ai = path.endswith("/v1/chat/completions")
        if not (self._even_ai_authorized() if even_ai else self._authorized()):
            return

        # STT エンドポイント: body は生 PCM (s16le 16kHz mono)、応答は {"text": ...}
        if self.path.rstrip("/").endswith("/stt"):
            try:
                started = time.monotonic()
                print(f"[bridge] STT received bytes={len(raw)}", file=sys.stderr, flush=True)
                text = transcribe_pcm(raw)
            except Exception as e:  # noqa: BLE001
                self._err(500, f"stt error: {e}")
                return
            print(
                f"[bridge] STT completed bytes={len(raw)} elapsed={time.monotonic()-started:.2f} text_chars={len(text)}", file=sys.stderr
            )
            self._send(200, json.dumps({"text": text}, ensure_ascii=False).encode())
            print("[bridge] STT response written status=200", file=sys.stderr, flush=True)
            return

        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, json.JSONDecodeError):
            self._err(400, "invalid json")
            return

        if even_ai:
            self._even_ai_chat(body)
            return
        if path.endswith("/terminal/session"):
            try:
                existing_id = str(body.get("session_id") or body.get("sessionId") or "").strip()
                out = (
                    terminal_session_from_id(existing_id)
                    if existing_id
                    else create_terminal_session(str(body.get("title") or "Even G2 Terminal"))
                )
            except Exception as e:  # noqa: BLE001
                self._err(502, f"xangi terminal session error: {e}")
                return
            self._send(200, json.dumps(out, ensure_ascii=False).encode())
            return

        if path.endswith("/terminal/inbox"):
            try:
                out = send_terminal_message(body)
            except ValueError as e:
                self._err(400, str(e))
                return
            except Exception as e:  # noqa: BLE001
                self._err(502, f"xangi terminal inbox error: {e}")
                return
            self._send(202, json.dumps(out, ensure_ascii=False).encode())
            return

        if path.endswith("/terminal/post"):
            try:
                out = post_terminal_session_message(body)
            except ValueError as e:
                self._err(400, str(e))
                return
            except Exception as e:  # noqa: BLE001
                self._err(502, f"terminal post error: {e}")
                return
            self._send(202, json.dumps(out, ensure_ascii=False).encode())
            return

        if path.endswith("/terminal/candidates"):
            try:
                out = generate_terminal_candidates(body)
            except ValueError as e:
                self._err(400, str(e))
                return
            except Exception as e:  # noqa: BLE001
                self._err(502, f"terminal candidates error: {e}")
                return
            self._send(200, json.dumps(out, ensure_ascii=False).encode())
            return

        if path.endswith("/discord/messages"):
            try:
                out = discord_send_message(
                    str(body.get("channel_id") or body.get("channelId") or ""),
                    str(body.get("content") or ""),
                )
            except ValueError as e:
                self._err(400, str(e))
                return
            except Exception as e:  # noqa: BLE001
                self._err(502, f"discord send error: {e}")
                return
            self._send(200, json.dumps(out, ensure_ascii=False).encode())
            return

        self._err(410, "root chat endpoint is not supported; use /terminal/* and /stt")


def main():
    print(
        f"[bridge] Even G2 <-> xangi bridge listening on {HOST}:{PORT}\n"
        f"          xangi   = {XANGI_BASE_URL}\n"
        f"          discord = {'ON' if DISCORD_BOT_TOKEN else 'OFF'}\n"
        f"          auth    = {'ON' if TOKEN else 'OFF (local only!)'}\n"
        f"          maxchar = {MAX_CHARS}, history_maxchar = {HISTORY_MESSAGE_MAX_CHARS}, "
        f"discord_reply_timeout = {DISCORD_REPLY_TIMEOUT_SEC}s",
        file=sys.stderr,
    )
    from managed_listener import create_server

    create_server(HOST, PORT, Handler).serve_forever()


if __name__ == "__main__":
    main()
