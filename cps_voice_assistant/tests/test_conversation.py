"""Conversation layer: memory, follow-ups, small talk and spoken-style offline replies."""

import uuid

import pytest

from multi_agent.conversation import STORE, respond
from multi_agent.realtime_store import record_sample
from multi_agent.responder import describe_payload


@pytest.fixture()
def chat():
    STORE.clear()
    conversation_id = str(uuid.uuid4())
    return lambda question: respond(question, conversation_id)


def test_greeting_and_thanks_are_answered_without_a_specialist(chat):
    hello = chat("Hello!")
    assert hello.agent == "assistant" and hello.sources == []
    assert "?" in hello.answer
    assert chat("thanks").agent == "assistant"
    assert "Live status" in chat("What can you do?").answer


def test_follow_up_keeps_the_specialist_and_changes_the_subject(chat):
    first = chat("Is the CNC connected?")
    assert first.agent == "realtime"
    # Fixture: the newest CNC sample (telemetry log) says connected=True, and it is old.
    assert first.answer.startswith("Yes, the CNC machine is connected")
    assert "most recent update I have is from" in first.answer
    follow = chat("what about the RFID readers?")
    assert follow.agent == "realtime"
    assert "RFID" in follow.answer


def test_pronoun_follow_up_uses_the_earlier_subject(chat):
    chat("Where is RFID reader 1 connected?")
    follow = chat("Is it online?")
    assert follow.agent == "realtime"
    assert "RFID" in follow.answer


def test_long_document_answers_continue_on_tell_me_more(chat):
    first = chat("Trace the RFID to PLC network path")
    assert first.agent == "connection"
    assert not first.answer.startswith("**Connection specialist**")
    assert "tell me more" in first.answer
    more = chat("tell me more")
    assert more.agent == "connection"
    assert more.answer != first.answer


def test_conversations_are_kept_apart():
    STORE.clear()
    respond("Trace the RFID to PLC network path", "a")
    other = respond("tell me more", "b")
    assert other.agent == "assistant"  # nothing pending in conversation "b"


def test_live_payload_is_described_in_words(chat):
    record_sample("cnc/status", {"connected": False})
    answer = chat("Is the CNC connected?").answer
    assert "{" not in answer
    assert answer.startswith("No, the CNC machine isn't connected")
    assert "live feed" in answer  # the sample was just recorded
    assert describe_payload({"RF615R_1": {"enableLogic": False, "readError": True}}).startswith(
        "RF615R_1: **offline**"
    )


def test_status_is_told_as_sentences_not_a_table(chat):
    answer = chat("Which stock rack slots are occupied right now?").answer
    assert "slots 1 and 18" in answer  # fixture: sensors 1 and 18 occupied
    assert "`" not in answer and "- **" not in answer


def test_documents_are_retold_as_steps(chat):
    answer = chat("How do I go online in TIA Portal?").answer
    assert "click “Go Online”" in answer
    assert "\n- " not in answer and "**" not in answer
