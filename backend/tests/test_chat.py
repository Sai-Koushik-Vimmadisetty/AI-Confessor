"""Whole conversations over a real socket."""

import asyncio
import logging

import numpy as np
import pytest
import websockets

from app import protocol
from app.llm import LLMError

LOUD = (np.ones(1600) * 8000).astype("<i2").tobytes()  # 100 ms
QUIET = np.zeros(1600, dtype="<i2").tobytes()


async def speak(client, *, loud=6, quiet=10):
    for frame in [LOUD] * loud + [QUIET] * quiet:
        await client.ws.send(frame)


# --- a normal turn --------------------------------------------------------------


async def test_a_spoken_reply_arrives_sentence_by_sentence(start):
    server = await start()
    async with server.connect() as c:
        ready = await c.hello()
        assert ready["type"] == "ready" and not ready["resumed"]
        await c.send(type="text", text="hello")
        done, before = await c.until("turn.done")
    assert before[0] == {"type": "turn.start", "turn": 1, "spoken": True}
    audio = [m for m in before if m["type"] == "audio"]
    assert [m["seq"] for m in audio] == [0, 1, 2]
    assert "".join(m["text"] for m in audio) == server.llm.reply == done["text"]
    assert all(m["bytes"] == 320 and m["sample_rate"] == 16_000 for m in audio)
    assert set(done["timings_ms"]) == {"first_token", "first_sentence", "first_audio"}


async def test_the_voice_starts_before_the_model_has_finished(start):
    server = await start()
    server.llm.gap_s = 0.05
    async with server.connect() as c:
        await c.hello()
        await c.send(type="text", text="hello")
        await c.until("audio")
        assert not server.services.sessions._sessions[
            next(iter(server.services.sessions._sessions))
        ].conversation.transcript()[1:]  # the reply is not complete yet
        done, _ = await c.until("turn.done")
        assert done["timings_ms"]["first_audio"] < 9 * 50


async def test_a_written_reply_streams_tokens_and_no_audio(start):
    server = await start()
    async with server.connect() as c:
        await c.hello(voice_replies=False)
        await c.send(type="text", text="hello")
        done, before = await c.until("turn.done")
    assert {m["type"] for m in before} == {"turn.start", "token"}
    assert "".join(m["text"] for m in before if m["type"] == "token") == done["text"]
    assert server.voice.said == []


async def test_the_model_sees_the_conversation_so_far(start):
    server = await start()
    async with server.connect() as c:
        await c.hello(voice_replies=False)
        for text in ("one", "two"):
            await c.send(type="text", text=text)
            await c.until("turn.done")
    _, messages = server.llm.calls[-1]
    assert [m["content"] for m in messages] == ["one", server.llm.reply, "two"]


async def test_two_people_do_not_hear_each_other(start):
    server = await start()
    async with server.connect() as a, server.connect() as b:
        ra, rb = await a.hello(voice_replies=False), await b.hello(voice_replies=False)
        assert ra["session"] != rb["session"]
        await asyncio.gather(a.send(type="text", text="from a"), b.send(type="text", text="from b"))
        await asyncio.gather(a.until("turn.done"), b.until("turn.done"))
    assert sorted(m[0]["content"] for _, m in server.llm.calls) == ["from a", "from b"]
    assert all(len(m) == 1 for _, m in server.llm.calls)


# --- interrupting ------------------------------------------------------------------


async def test_stop_works_while_the_reply_is_being_written(start):
    server = await start()
    server.llm.gap_s = 0.1
    async with server.connect() as c:
        await c.hello(voice_replies=False)
        await c.send(type="text", text="hello")
        await c.until("token")
        await c.send(type="interrupt")
        stopped, _ = await c.until("turn.interrupted")
    assert server.llm.cancelled == 1
    assert server.llm.reply.startswith(stopped["text"]) and stopped["text"] != server.llm.reply


async def test_only_what_was_heard_is_remembered(start):
    server = await start()
    async with server.connect() as c:
        await c.hello()
        await c.send(type="text", text="hello")
        await c.until("turn.done")  # everything was sent, but the listener is on sentence two
        await c.send(type="playback", turn=1, seq=0)
        await c.send(type="playback", turn=1, seq=1)
        await c.send(type="text", text="wait")
        stopped, _ = await c.until("turn.interrupted")
        await c.until("turn.done")
    heard = "First sentence here. Second sentence here."
    assert stopped["text"] == heard
    assert server.llm.calls[-1][1][1] == {"role": "assistant", "content": heard}


async def test_a_reply_heard_to_the_end_is_kept_whole(start):
    server = await start()
    async with server.connect() as c:
        await c.hello()
        await c.send(type="text", text="hello")
        await c.until("turn.done")
        await c.send(type="playback", turn=1, seq=2, done=True)
        await c.send(type="text", text="and another thing")
        _, before = await c.until("turn.done")
    assert "turn.interrupted" not in {m["type"] for m in before}
    assert server.llm.calls[-1][1][1]["content"] == server.llm.reply


async def test_speaking_over_a_reply_stops_it(start):
    server = await start()
    server.llm.reply = "One long sentence to talk over. " * 20
    server.llm.gap_s = 0.02
    async with server.connect() as c:
        await c.hello()
        await c.send(type="voice.start")
        await c.send(type="text", text="hello")
        audio, _ = await c.until("audio")
        await c.send(type="playback", turn=audio["turn"], seq=0)
        await speak(c)
        _, before = await c.until("speech.start")
        assert "turn.interrupted" in {m["type"] for m in before}
        final, _ = await c.until("transcript")
        while not final["final"]:
            final, _ = await c.until("transcript")
        assert final["text"] == "I broke a promise."
        await c.until("turn.start")


# --- voice input --------------------------------------------------------------------


async def test_hands_free_turn(start):
    server = await start()
    async with server.connect() as c:
        await c.hello()
        await c.send(type="voice.start", mode="handsfree")
        await speak(c)
        done, before = await c.until("turn.done")
    finals = [m for m in before if m["type"] == "transcript" and m["final"]]
    # Version 1 sent two finals for one utterance, so the page showed it twice.
    assert [m["text"] for m in finals] == ["I broke a promise."]
    assert server.llm.calls[0][1] == [{"role": "user", "content": "I broke a promise."}]
    assert "transcript" in done["timings_ms"]


async def test_carrying_on_after_a_long_pause_joins_both_halves(start):
    server = await start()
    server.llm.gap_s = 0.1
    async with server.connect() as c:
        await c.hello()
        await c.send(type="voice.start")
        server.recognizer.text = "I told him I was fine."
        await speak(c, quiet=8)
        await c.until("turn.start")
        server.recognizer.text = "But I was angry."
        await speak(c)
        stopped, _ = await c.until("turn.interrupted")
        assert stopped["text"] == ""  # they never heard the answer to half a thought
        server.llm.gap_s = 0
        await c.until("turn.done")
    both = "I told him I was fine.\nBut I was angry."
    assert server.llm.calls[-1][1] == [{"role": "user", "content": both}]


async def test_push_to_talk_turn(start):
    server = await start()
    async with server.connect() as c:
        await c.hello()
        await c.send(type="voice.start", mode="push")
        await speak(c, loud=6, quiet=0)
        await c.send(type="voice.stop")
        await c.until("turn.done")
    assert server.llm.calls[0][1][0]["content"] == "I broke a promise."


async def test_noise_that_cut_off_a_reply_does_not_leave_it_hanging(start):
    server = await start()
    server.llm.gap_s = 0.1
    async with server.connect() as c:
        await c.hello()
        await c.send(type="voice.start")
        await c.send(type="text", text="hello")
        await c.until("turn.start")
        server.recognizer.text = ""
        await speak(c)
        await c.until("turn.interrupted")
        server.llm.gap_s = 0
        done, _ = await c.until("turn.done")
    assert done["text"] == server.llm.reply
    assert server.llm.calls[-1][1] == [{"role": "user", "content": "hello"}]


async def test_one_persons_audio_does_not_hold_up_another(start):
    server = await start()

    def slow(samples):
        import time

        time.sleep(0.5)
        return "Slow."

    server.recognizer.transcribe = slow
    async with server.connect() as a, server.connect() as b:
        await a.hello()
        await b.hello()
        await a.send(type="voice.start")
        await speak(a, loud=20)
        await asyncio.sleep(0.05)
        began = asyncio.get_running_loop().time()
        await b.send(type="ping")
        await b.until("pong")
        assert asyncio.get_running_loop().time() - began < 0.2


async def test_no_speech_models(start):
    server = await start(voice=False)
    async with server.connect() as c:
        await c.hello()
        await c.send(type="voice.start")
        error, _ = await c.until("error")
        assert error["code"] == "no_voice"
        await c.send(type="text", text="hello")
        _, before = await c.until("turn.done")
    # The page reads each sentence with the device's own voice instead.
    assert [m["seq"] for m in before if m["type"] == "speak"] == [0, 1, 2]


# --- when things break -----------------------------------------------------------------


async def test_a_broken_voice_does_not_break_the_reply(start):
    server = await start()
    server.voice.broken = True
    async with server.connect() as c:
        await c.hello()
        await c.send(type="text", text="hello")
        done, before = await c.until("turn.done")
    assert next(m["text"] for m in before if m["type"] == "speak") == "First sentence here."
    assert done["text"] == server.llm.reply


async def test_a_failed_reply_can_be_retried_and_leaks_nothing(start):
    server = await start()
    server.llm.fail_with = LLMError("llm_busy", "Try again.", detail="401 key sk-ant-SECRET")
    server.llm.fail_after = 4
    async with server.connect() as c:
        await c.hello()
        await c.send(type="text", text="hello")
        failed, before = await c.until("turn.failed")
        assert failed["retryable"] and failed["message"] == "Try again."
        assert "SECRET" not in str([failed, *before])
        server.llm.fail_with = None
        await c.send(type="retry")
        done, _ = await c.until("turn.done")
    assert done["text"] == server.llm.reply
    assert server.llm.calls[-1][1] == [{"role": "user", "content": "hello"}]


async def test_an_unexpected_crash_is_contained(start):
    server = await start()
    server.llm.fail_with = ZeroDivisionError("sk-ant-SECRET")
    async with server.connect() as c:
        await c.hello()
        await c.send(type="text", text="hello")
        failed, _ = await c.until("turn.failed")
        assert failed["code"] == "internal" and "SECRET" not in str(failed)
        await c.send(type="ping")
        await c.until("pong")


@pytest.mark.parametrize(
    "junk",
    ["[]", "5", "nope", "null", '{"type":"text","text":null}', '{"type":"text","text":"  "}',
     '{"type":"playback","turn":"x"}', '{"type":"made.up"}', '{"no":"type"}'],
)  # fmt: skip
async def test_junk_is_refused_and_the_connection_survives(start, junk):
    server = await start()
    async with server.connect() as c:
        await c.hello()
        await c.ws.send(junk)
        assert (await c.recv())["code"] == "bad_message"
        await c.ws.send(b"\x00")  # half a sample
        await c.ws.send(b"")
        await c.send(type="ping")
        assert (await c.recv())["type"] == "pong"


async def test_very_long_messages_are_refused(start):
    server = await start()
    async with server.connect() as c:
        await c.hello()
        await c.send(type="text", text="x" * (protocol.MAX_TEXT_CHARS + 1))
        assert (await c.recv())["code"] == "too_long"
    assert server.llm.calls == []


# --- leaving and coming back ---------------------------------------------------------------


async def test_a_dropped_connection_picks_up_where_it_left_off(start):
    server = await start()
    async with server.connect() as c:
        token = (await c.hello(voice_replies=False))["session"]
        await c.send(type="text", text="remember this")
        await c.until("turn.done")
    async with server.connect() as c:
        ready = await c.hello(resume=token, voice_replies=False)
        assert ready["resumed"]
        assert [m["text"] for m in ready["history"]] == ["remember this", server.llm.reply]


async def test_erase_wipes_the_conversation(start):
    server = await start()
    async with server.connect() as c:
        token = (await c.hello(voice_replies=False))["session"]
        await c.send(type="text", text="forget this")
        await c.until("turn.done")
        await c.send(type="erase")
        await c.until("erased")
        await c.send(type="text", text="fresh start")
        await c.until("turn.done")
    assert server.llm.calls[-1][1] == [{"role": "user", "content": "fresh start"}]
    async with server.connect() as c:
        ready = await c.hello(resume=token)
    assert "forget this" not in str(ready)


async def test_opening_a_second_tab_moves_the_conversation(start):
    server = await start()
    async with server.connect() as old, server.connect() as new:
        token = (await old.hello())["session"]
        assert (await new.hello(resume=token))["resumed"]
        with pytest.raises(websockets.ConnectionClosed) as closed:
            await old.recv()
        assert closed.value.rcvd.code == protocol.CLOSE_REPLACED


async def test_idle_connections_are_closed(start):
    server = await start()
    server.services.settings.idle_timeout_s = 0
    async with server.connect() as c:
        await c.hello()
        with pytest.raises(websockets.ConnectionClosed) as closed:
            await c.recv()
        assert closed.value.rcvd.code == protocol.CLOSE_IDLE


# --- who may connect, and how much ---------------------------------------------------------


async def refused(client, **hello):
    with pytest.raises(websockets.ConnectionClosed) as closed:
        await client.hello(**hello)
        await client.recv()
    return closed.value.rcvd.code


async def test_other_websites_cannot_connect(start):
    server = await start()
    async with server.connect(origin="https://evil.test") as c:
        assert await refused(c) == protocol.CLOSE_BAD_ORIGIN
    async with server.connect(origin=server.url) as c:
        assert (await c.hello())["type"] == "ready"


async def test_access_code(start):
    server = await start(access_code="open sesame")
    async with server.connect() as c:
        assert await refused(c, access_code="wrong") == protocol.CLOSE_UNAUTHORIZED
    async with server.connect() as c:
        assert (await c.hello(access_code="open sesame"))["type"] == "ready"


async def test_too_many_sockets_from_one_address(start):
    server = await start(max_sessions_per_ip=1)
    async with server.connect() as first, server.connect() as second:
        await first.hello()
        assert await refused(second) == protocol.CLOSE_BUSY


async def test_daily_limit_protects_the_model_bill(start):
    server = await start(daily_turn_limit=1)
    async with server.connect() as c:
        await c.hello(voice_replies=False)
        await c.send(type="text", text="one")
        await c.until("turn.done")
        await c.send(type="text", text="two")
        failed, _ = await c.until("turn.failed")
    assert failed["code"] == "daily_limit"
    assert len(server.llm.calls) == 1


# --- care and privacy ---------------------------------------------------------------------------


async def test_crisis_lines_come_before_the_reply_and_stay_with_the_conversation(start):
    server = await start()
    async with server.connect() as c:
        token = (await c.hello(voice_replies=False))["session"]
        await c.send(type="text", text="I don't want to be alive anymore")
        support, before = await c.until("support")
        assert before == []
        assert support["lines"][0]["how"] == "Call or text 988, any time"
        await c.until("turn.done")
        await c.send(type="text", text="sorry, ignore that")
        await c.until("turn.done")
    assert all("988" in system for system, _ in server.llm.calls)
    async with server.connect() as c:
        await c.hello(resume=token)
        await c.until("support")


async def test_crisis_lines_do_not_depend_on_the_model(start):
    server = await start(daily_turn_limit=1)
    server.llm.fail_with = LLMError("llm_busy", "Try again.")
    async with server.connect() as c:
        await c.hello()
        for _ in range(2):  # the model fails, then the daily limit is reached
            await c.send(type="text", text="I want to kill myself")
            _, before = await c.until("turn.failed")
            assert "support" in {m["type"] for m in before}


@pytest.mark.parametrize("spoken", [True, False])
async def test_the_model_can_raise_a_concern_the_phrases_miss(start, spoken):
    server = await start()
    server.llm.reply = "[care] Are you safe tonight? I am here."
    async with server.connect() as c:
        await c.hello(voice_replies=spoken)
        await c.send(type="text", text="part of me hopes I just don't wake up")
        await c.until("support")
        done, before = await c.until("turn.done")
        assert done["text"] == "Are you safe tonight? I am here."
        assert "[care]" not in str(before) and "[care]" not in " ".join(server.voice.said)
        server.llm.reply = "[care] Still here."
        await c.send(type="text", text="thanks")
        _, before = await c.until("turn.done")
        assert "support" not in {m["type"] for m in before}  # shown once, not every turn
    assert "988" in server.llm.calls[1][0]


async def test_nothing_anyone_says_is_logged(start, caplog):
    caplog.set_level(logging.DEBUG)
    server = await start()
    server.llm.reply = "Secret reply wombat."
    server.recognizer.text = "Secret speech axolotl."
    async with server.connect() as c:
        await c.hello()
        await c.send(type="voice.start")
        await speak(c)
        await c.until("turn.done")
        await c.send(type="text", text="Secret text pangolin.")
        await c.until("turn.done")
        server.llm.fail_with = RuntimeError("Secret error capybara.")
        await c.send(type="text", text="Secret text pangolin.")
        await c.until("turn.failed")
    ours = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    assert "turn complete" in ours
    for word in ("wombat", "axolotl", "pangolin", "capybara"):
        assert word not in ours


async def test_config_is_honest_and_holds_no_secrets(start):
    import httpx

    server = await start(anthropic_api_key="sk-ant-SECRET", access_code="open sesame")
    async with httpx.AsyncClient(trust_env=False) as http:
        config = (await http.get(f"{server.url}/api/config")).json()
        metrics = (await http.get(f"{server.url}/metrics")).text
    assert config["needs_access_code"] and config["voice_input"]
    assert config["privacy"]["voice"] == "server"
    assert "SECRET" not in str(config) and "sesame" not in str(config)
    assert "confessor_open_sessions" in metrics
