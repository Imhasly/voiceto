"""SPEC section 7a: the AI tidy-up's prompt, guard and fallbacks (the model itself is faked)."""

from __future__ import annotations

import logging

import pytest

from voiceto import cleanup
from voiceto.cleanup import MAX_WORDS, Tidier, build_messages, check, finish, model_path

SELF_CORRECTION = (
    "Um, so I was thinking we could meet on Tuesday, no wait, Wednesday at about three, if that works for you."
)
STUTTERS = (
    "So, um, I think the, the main issue is, uh, the hinge. It, it keeps, keeps snapping when you open it too far."
)
QUESTION = "What time does the school play start on Thursday and do we need to bring anything?"
SHOPPING = (
    "Can you pick up a few things on the way home? We need milk, eggs, bread and some washing up liquid. "
    "Oh, and the dog food."
)
CLEAN = (
    "Hi Maeve, can you send the Acme order notes to Anna and Ben before the Harbour meeting on Thursday? "
    "I think the WhatsApp group already has the Hartwell project folder link, so just drop the Claude summary "
    "in there as well. Thanks, talk soon."
)


# Outputs observed from small models in the trial: each must be rejected.
@pytest.mark.parametrize(
    "heard, written",
    [
        (QUESTION, "The school play starts at 7:00 pm on Thursday. You do not need to bring anything."),
        (SELF_CORRECTION, "Wednesday at about three"),
        (STUTTERS, "The hinge keeps snapping when you open it too far."),
        (CLEAN, "Hi Maeve, send the Acme order notes to Anna and Ben before the Harbour meeting on Thursday. "
                "Also, drop the Claude summary in the WhatsApp group. Thanks, talk soon."),
        (SHOPPING, "- Pick up milk\n- Eggs\n- Bread\n- Washing up liquid\n- Dog food"),
        (QUESTION, ""),
    ],
)
def test_guard_rejects_answers_and_lost_content(heard, written):
    ok, reason = check(heard, written)
    assert not ok
    assert not any(word in reason for word in ("school", "hinge", "Wednesday", "Maeve", "milk"))  # counts only


@pytest.mark.parametrize(
    "heard, written",
    [
        (SELF_CORRECTION, "I was thinking we could meet on Wednesday at about three, if that works for you."),
        (STUTTERS, "I think the main issue is the hinge. It keeps snapping when you open it too far."),
        (SHOPPING, "Can you pick up a few things on the way home? We need:\n- milk\n- eggs\n- bread\n"
                   "- some washing up liquid\n- the dog food"),
        ("The quote came in at twenty five thousand four hundred pounds plus VAT with a lead time of six to "
         "eight weeks.",
         "The quote came in at £25,400 plus VAT with a lead time of 6 to 8 weeks."),
        ("There are three things to sort out. First, the invoice. Second, the delivery date. And third, the "
         "colour samples.",
         "There are three things to sort out:\n1. The invoice.\n2. The delivery date.\n3. The colour samples."),
        (CLEAN, "Hi Maeve,\n\nCan you send the Acme order notes to Anna and Ben before the Harbour meeting on "
                "Thursday? I think the WhatsApp group already has the Hartwell project folder link, so just drop the "
                "Claude summary in there as well.\n\nThanks,\nTalk soon."),
        (QUESTION, QUESTION),
    ],
)
def test_guard_accepts_faithful_formatting(heard, written):
    assert check(heard, written) == (True, "ok")


def test_messages_put_the_transcript_last_after_the_shared_prefix():
    a, b = build_messages("  first one  "), build_messages("second")
    assert a[0]["role"] == "system"
    assert [m["role"] for m in a[1:-1]] == ["user", "assistant"] * len(cleanup.EXAMPLES)
    assert a[-1] == {"role": "user", "content": "first one"}
    assert a[:-1] == b[:-1]  # identical prefix: llama.cpp reuses its evaluation


def test_finish_drops_trailing_spaces_and_blank_edges():
    assert finish("\n  Hi Tom,  \n\nThanks,  \nAlex  \n") == "Hi Tom,\n\nThanks,\nAlex"


class FakeModel:
    def __init__(self, reply: str | Exception) -> None:
        self.reply = reply
        self.calls: list[tuple[list, int]] = []

    def __call__(self, messages, limit):
        self.calls.append((messages, limit))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def make(reply) -> tuple[Tidier, FakeModel]:
    model = FakeModel(reply)
    return Tidier(hf_cache=None, cpu_threads=1, complete=model), model


def test_tidy_returns_the_accepted_version():
    tidier, model = make("I think the main issue is the hinge.  \nIt keeps snapping when you open it too far.")
    assert tidier.tidy(STUTTERS) == "I think the main issue is the hinge.\nIt keeps snapping when you open it too far."
    assert model.calls[0][0][-1]["content"] == STUTTERS


def test_tidy_keeps_the_transcript_when_the_guard_rejects(caplog):
    tidier, _ = make("The school play starts at 7:00 pm on Thursday. You do not need to bring anything.")
    with caplog.at_level(logging.INFO, logger="voiceto.cleanup"):
        assert tidier.tidy(QUESTION) == QUESTION
    assert "kept as heard" in caplog.text and "school" not in caplog.text  # never logs the words


def test_tidy_keeps_the_transcript_when_the_model_fails():
    tidier, _ = make(RuntimeError("out of memory"))
    assert tidier.tidy(STUTTERS) == STUTTERS


def test_short_dictations_and_an_unloaded_model_are_left_alone():
    tidier, model = make("anything")
    assert tidier.tidy("Yes, that's fine.") == "Yes, that's fine."
    assert model.calls == []
    assert not Tidier(hf_cache=None, cpu_threads=1).loaded
    assert Tidier(hf_cache=None, cpu_threads=1).tidy(STUTTERS) == STUTTERS


def test_dictations_too_long_for_the_model_are_left_alone(caplog):
    tidier, model = make("anything")
    long = " ".join(["word"] * (MAX_WORDS + 1))
    with caplog.at_level(logging.INFO, logger="voiceto.cleanup"):
        assert tidier.tidy(long) == long
    assert model.calls == []  # never sent: it would not fit the model's context
    assert f"{MAX_WORDS + 1} words is too long for the tidy-up" in caplog.text


def test_model_path_finds_the_cached_file(tmp_path):
    assert model_path(tmp_path) is None
    snapshot = tmp_path / "models--Qwen--Qwen2.5-1.5B-Instruct-GGUF" / "snapshots" / "abc123"
    snapshot.mkdir(parents=True)
    assert model_path(tmp_path) is None
    (snapshot / cleanup.FILENAME).write_bytes(b"gguf")
    assert model_path(tmp_path) == snapshot / cleanup.FILENAME


@pytest.mark.parametrize(
    "heard, written, kept",
    [
        ("You are coming tomorrow?", "You are coming tomorrow.", "You are coming tomorrow?"),
        ("That was brilliant!", "That was brilliant.", "That was brilliant!"),
        ("Is it ready?", "Is it ready?", "Is it ready?"),
        ("The report is ready.", "The report is ready.", "The report is ready."),
        ("Can you buy milk, eggs and bread?", "Can you buy:\n- milk\n- eggs\n- bread",
         "Can you buy:\n- milk\n- eggs\n- bread"),
        ("How do I reset it?", "To reset it:\n1. Unplug it.\n2. Plug it back in.",
         "To reset it:\n1. Unplug it.\n2. Plug it back in."),  # a list item keeps its full stop
        ("So you are coming?", "So you are coming...", "So you are coming..."),
        ("Can we meet at 10 a.m?", "Can we meet at 10 a.m.", "Can we meet at 10 a.m."),
    ],
)
def test_a_dictated_end_mark_survives_the_tidy_up(heard, written, kept):
    assert cleanup.keep_end_mark(heard, written) == kept


def test_tidy_restores_a_question_mark_the_model_dropped():
    tidier, _ = make("Great, so VoiceTo is now working with Claude in the loop of the tidy-up.")
    heard = "Great, so VoiceTo is now working with Claude in the loop of the tidy up?"
    assert tidier.tidy(heard) == "Great, so VoiceTo is now working with Claude in the loop of the tidy-up?"


# A question the model answers instead of writing it down:
# "How many invoices are still unpaid?" -> "I have 5 invoices unpaid."
@pytest.mark.parametrize(
    "heard, written, reason",
    [
        ("How many invoices are still unpaid?", "I have 5 invoices unpaid.", "dropped a question word or a negative"),
        ("How many invoices are still unpaid", "I have 1 invoice unpaid.", "dropped a question word or a negative"),
        ("What time is the meeting?", "The meeting is at 3pm.", "dropped a question word or a negative"),
        ("I don't want the blue one, I want the red one.", "I want the blue one, I want the red one.",
         "dropped a question word or a negative"),
        ("It is not ready yet.", "It is ready yet.", "dropped a question word or a negative"),
        ("We need more chairs for the meeting room.", "We need 5 more chairs for the meeting room.",
         "invented a number"),
        ("The meeting is at 10 a.m.", "The meeting is at 10 a.m. in room 4.", "invented a number"),
    ],
)
def test_guard_rejects_answers_lost_negatives_and_invented_numbers(heard, written, reason):
    assert check(heard, written) == (False, reason)


@pytest.mark.parametrize(
    "heard, written",
    [
        ("Can we meet at 10 a.m.?", "Can we meet at 10 a.m.?"),  # digits kept
        ("We are on version two point five.", "We are on version 2.5."),  # spoken numbers become digits
        ("It came to twenty five thousand four hundred pounds.", "It came to £25,400."),
        ("First unplug it. Second, hold the button for ten seconds. Third, plug it back in.",
         "1. Unplug it.\n2. Hold the button for 10 seconds.\n3. Plug it back in."),  # list markers from ordinals
        ("Meet on the 12th at 3pm, not the 13th.", "Meet on the 12th at 3pm, not the 13th."),
        ("Tuesday, no wait, Wednesday at three.", "Wednesday at 3."),  # "no" of a self-correction may go
        ("I'm not sure whether we need the second one.", "I'm not sure whether we need the second one."),
    ],
)
def test_guard_accepts_numbers_the_speaker_said_and_kept_negatives(heard, written):
    assert check(heard, written) == (True, "ok")


def test_tidy_types_a_question_as_heard_when_the_model_answers_it():
    tidier, _ = make("I have 5 invoices unpaid.")
    assert tidier.tidy("How many invoices are still unpaid?") == "How many invoices are still unpaid?"
