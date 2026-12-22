from app.conversation import Conversation, SessionStore


def filled(turns: int, max_messages: int = 20) -> Conversation:
    c = Conversation(max_messages, 10_000)
    for i in range(1, turns + 1):
        c.add_user(f"u{i}", i)
        c.set_reply(f"a{i}", i)
    return c


def test_trimmed_history_never_starts_with_a_reply():
    # Version 1 sent the 11th turn with its first question cut off.
    for turns in range(1, 40):
        c = filled(turns)
        c.add_user("next", turns + 1)
        sent = c.for_model()
        assert sent[0]["role"] == "user"
        assert sent[-1] == {"role": "user", "content": "next"}
        assert len(sent) <= 20


def test_long_history_is_trimmed_by_size_too():
    c = Conversation(100, 1000)
    for i in range(30):
        c.add_user("x" * 200, i)
    assert sum(len(m["text"]) for m in c.transcript()) <= 1000


def test_unanswered_messages_are_sent_as_one():
    c = Conversation(20, 1000)
    c.add_user("I did something", 1)
    c.add_user("and I regret it", 2)
    assert c.for_model() == [{"role": "user", "content": "I did something\nand I regret it"}]


def test_reply_can_be_cut_down_after_the_fact():
    c = filled(2)
    c.set_reply("only this", 1)
    assert [m["text"] for m in c.transcript()] == ["u1", "only this", "u2", "a2"]
    c.set_reply("", 2)
    assert c.awaiting_reply


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def store(clock: Clock) -> SessionStore:
    return SessionStore(lambda: Conversation(20, 1000), ttl_s=60, clock=clock)


def test_session_can_be_resumed_until_it_expires():
    clock = Clock()
    s = store(clock)
    me = object()
    session, resumed = s.open(None, me, lambda: None)
    assert not resumed
    session.conversation.add_user("hi", 1)
    s.leave(session, me)

    clock.now = 59
    again, resumed = s.open(session.token, me, lambda: None)
    assert resumed and again is session

    s.leave(session, me)
    clock.now = 59 + 60
    fresh, resumed = s.open(session.token, me, lambda: None)
    assert not resumed and fresh.token != session.token
    assert session.conversation.transcript() == []  # wiped, not just forgotten


def test_a_second_tab_takes_over():
    s = store(Clock())
    old, new, kicked = object(), object(), []
    session, _ = s.open(None, old, lambda: kicked.append("old"))
    s.open(session.token, new, lambda: kicked.append("new"))
    assert kicked == ["old"]
    session.conversation.add_user("hi", 1)
    s.leave(session, old)  # the old tab closing must not release the session
    assert session.left_at is None


def test_visitors_who_said_nothing_are_not_kept():
    s = store(Clock())
    for _ in range(100):
        me = object()
        s.leave(s.open(None, me, lambda: None)[0], me)
    assert len(s) == 0


def test_guessing_a_token_gets_a_new_session():
    s = store(Clock())
    session, resumed = s.open("not-a-real-token", object(), lambda: None)
    assert not resumed and session.token != "not-a-real-token"
