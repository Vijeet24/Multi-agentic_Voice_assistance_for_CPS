"""Conversation layer: chat memory, follow-up questions, small talk and spoken-style replies.

The specialists answer one question at a time from their own data. This layer sits in front
of them so a chat feels like a conversation with a colleague:

- remembers the last turns of each conversation (in memory, keyed by ``conversation_id``);
- resolves follow-ups such as "what about RFID 2?", "is it online?" or "tell me more";
- answers greetings, thanks and "what can you do?" itself;
- without an LLM, wraps the specialist's evidence in natural sentences, and reads long
  document sections out in parts.

Nothing here invents plant data: every fact still comes from a specialist's own folder.
"""

from __future__ import annotations

import math
import random
import re
import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field

from multi_agent.catalog import AGENT_BY_ID
from multi_agent.crew import has_openai_key, selected_mode
from multi_agent.documents import _tokens, read_text
from multi_agent.main import run_query
from multi_agent.narrator import decapitalise, describe_history, describe_status, section_to_speech
from multi_agent.responder import answer_for
from multi_agent.router import rank_agent
from multi_agent.trace import QueryTrace

MAX_CONVERSATIONS = 200
MAX_TURNS = 8
CHUNK_CHARS = 900  # document text read out per turn; the rest waits for "tell me more"
ASSISTANT_ROLE = "CPS Assistant"
DOCUMENT_AGENTS = ("connection", "software", "maintenance")


@dataclass
class Turn:
    question: str
    topic: str  # the question as understood (follow-ups resolved against earlier turns)
    agent: str
    answer: str


@dataclass
class Conversation:
    turns: list[Turn] = field(default_factory=list)
    pending_more: list[str] = field(default_factory=list)
    pending_agent: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


@dataclass(frozen=True)
class Reply:
    answer: str
    agent: str
    role: str
    sources: list[str]
    charts: list[str]
    mode: str
    conversation_id: str


class ConversationStore:
    """Small in-memory LRU of conversations; enough for a lab assistant, lost on restart."""

    def __init__(self, limit: int = MAX_CONVERSATIONS) -> None:
        self._items: OrderedDict[str, Conversation] = OrderedDict()
        self._limit = limit
        self._lock = threading.Lock()

    def get(self, conversation_id: str) -> Conversation:
        with self._lock:
            conversation = self._items.pop(conversation_id, None) or Conversation()
            self._items[conversation_id] = conversation
            while len(self._items) > self._limit:
                self._items.popitem(last=False)
            return conversation

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


STORE = ConversationStore()

# ---- Recognising the kind of message ---------------------------------------------------------

_GREETING = re.compile(
    r"^(hi|hello|hey|hiya|howdy|yo|bonjour|salut|good (morning|afternoon|evening|day))"
    r"( there| assistant| everyone| team)?$"
)
_HOW_ARE_YOU = re.compile(r"\b(how are you|how's it going|how is it going|how are things)\b")
_THANKS = re.compile(
    r"^(ok(ay)? )?(thanks|thank you|thx|cheers|great|perfect|awesome|cool|nice|got it|"
    r"ok|okay|alright|understood|that helps|that's helpful)\b"
)
_BYE = re.compile(
    r"^(bye|goodbye|good bye|see you|see ya|that's all|thats all|that is all|no thanks|"
    r"nothing else|i'm done|im done|we're done)\b"
)
_HELP = re.compile(
    r"\b(who are you|what are you|what can you do|what do you know|how can you help|"
    r"what can i ask|help me|^help$)\b"
)
_MORE = re.compile(
    r"^(please )?(tell me more|more( details| info(rmation)?| please)?|go on|continue|"
    r"keep going|and then|what else|next|next step|what's next|whats next|elaborate|"
    r"explain more|say more)\b"
)
_PRONOUN = re.compile(r"\b(it|its|it's|that|this|they|them|those|these|there|one)\b")
_WHAT_ABOUT = re.compile(r"^((and|also|so|ok|okay),? )?(what about|how about|and|what of|same for|now)\b")
# Words that name a device or subject; the rest of a question is its intent ("how do I test").
_SUBJECT_WORDS = set(AGENT_BY_ID["realtime"].keywords) | {
    "reader", "readers", "camera", "robot", "robots", "plc", "switch", "workstation",
    "ap", "ap1", "ap2", "ap3", "ap4", "rfid1", "rfid2", "1", "2", "3", "4",
}


def _normalise(text: str) -> str:
    text = text.lower().replace("’", "'")
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s']", " ", text)).strip()


def _small_talk(text: str, has_history: bool) -> str | None:
    if _GREETING.match(text):
        return random.choice(
            [
                "Hi there! I'm the I-CPS lab assistant. I can explain how the lab network is "
                "wired, walk you through TIA Portal steps, tell you what device status bits "
                "mean, check the live status of the equipment, or look back through the "
                "recorded history. What would you like to know?",
                "Hello! Good to hear from you. Ask me about the lab network, the TIA Portal "
                "guide, maintenance checks, or how the devices are doing right now. What's on "
                "your mind?",
            ]
        )
    if _HOW_ARE_YOU.search(text):
        return (
            "I'm doing well, thanks for asking! All my specialists are ready to go. "
            "What can I help you with in the lab today?"
        )
    if _HELP.search(text):
        return (
            "I'm the voice assistant for the I-CPS lab at Polytechnique Montréal. Behind me "
            "there's a small team of specialists, and I'll pass your question to the right one:\n\n"
            "- **Network**: how the PLC, switch, access points and devices are connected\n"
            "- **Software**: TIA Portal steps, Workstation 2, Remote Desktop and test sequences\n"
            "- **Maintenance**: what the Cognex, RFID and CNC status bits mean\n"
            "- **Live status**: the latest readings from the RFID readers, sensors, robots and CNC\n"
            "- **History and charts**: how those readings changed over time\n\n"
            "Just ask naturally, and feel free to ask follow-up questions like "
            "*\"what about RFID 2?\"* or *\"tell me more\"*."
        )
    if _BYE.match(text):
        return random.choice(
            [
                "Sounds good! I'll be here whenever you need anything else in the lab.",
                "Okay, talk to you later. Just speak up if something else comes up.",
            ]
        )
    if _THANKS.match(text) and len(text.split()) <= 6:
        return random.choice(
            [
                "You're welcome! Is there anything else you'd like me to check?",
                "Happy to help. Anything else on your mind?",
                "Glad that helped! Let me know if you want to dig into anything else.",
            ]
        )
    return None


def _intent_words(topic: str) -> str:
    return " ".join(w for w in _normalise(topic).split() if w not in _SUBJECT_WORDS)


def _resolve(question: str, conversation: Conversation) -> tuple[str, str, bool]:
    """Return (agent_id, data_query, is_follow_up) for a question in its conversation."""
    agent, score = rank_agent(question)
    last = conversation.turns[-1] if conversation.turns else None
    if last is None or last.agent not in AGENT_BY_ID:
        return agent.agent_id, question, False

    text = _normalise(question)
    what_about = bool(_WHAT_ABOUT.match(text))
    pronoun = bool(_PRONOUN.search(text)) and len(text.split()) <= 10
    if score >= 4 and not (pronoun or what_about):
        return agent.agent_id, question, False

    if what_about:
        # Same kind of question about a different subject: keep the earlier intent.
        agent_id = agent.agent_id if score >= 4 else last.agent
        return agent_id, f"{question} {_intent_words(last.topic)}".strip(), True
    if pronoun or score == 0:
        agent_id = agent.agent_id if score > 0 else last.agent
        return agent_id, f"{last.topic} {question}", True
    return agent.agent_id, question, False


def _history_text(conversation: Conversation, turns: int = 3) -> str:
    lines = []
    for turn in conversation.turns[-turns:]:
        answer = re.sub(r"!\[[^\]]*\]\([^)]*\)", "[chart]", turn.answer)
        lines.append(f"Operator: {turn.question}\nAssistant: {answer[:400]}")
    return "\n".join(lines)


# ---- Turning specialist evidence into spoken-style replies ------------------------------------

_DOCUMENT_NAMES = {
    "connection": "the lab network document",
    "software": "the TIA Portal student guide",
    "maintenance": "the maintenance checklist",
}
_FIRST_SECTION = {
    "connection": [
        "Sure! The network document covers this under “{h}”.",
        "Good question. According to the lab network document, in the part about “{h}”:",
        "Here's how the network document describes it, in the “{h}” section.",
    ],
    "software": [
        "Sure! The TIA Portal guide walks through this in its “{h}” part.",
        "Okay, so the student guide explains this under “{h}”.",
        "Good one. The guide covers it in the “{h}” section.",
    ],
    "maintenance": [
        "Here's what the maintenance checklist says about {h}.",
        "Sure. The maintenance checklist has a note on {h}.",
    ],
}
_NEXT_SECTION = [
    "It also has a part on “{h}”.",
    "Related to that, there's “{h}”.",
    "Then there's the section on “{h}”.",
]
_CLOSERS = {
    "connection": [
        "Want me to check whether any of those devices are online right now?",
        "If it helps, I can check the live status of any of those devices.",
    ],
    "software": [
        "Let me know if you'd like the next step, or if anything's unclear.",
        "Shout if you get stuck on any of those steps.",
    ],
    "maintenance": [
        "If you like, I can pull the current status so we can check those bits together.",
        "Want me to check the current values of those bits?",
    ],
    "realtime": [
        "Anything else you'd like me to check?",
        "Want to see how that's changed over time?",
        "",
    ],
    "realtime_problem": [
        "Want me to look at how long it's been like that, or what the maintenance guide says?",
        "I can check the history to see when that started, if you'd like.",
    ],
    "historical": [
        "I can draw any of that as a chart if you'd like.",
        "Want me to plot that so you can see the pattern?",
    ],
    "visualization": [
        "Let me know if you'd like a different device or field plotted.",
        "Ask me about a specific field if you want a closer look.",
    ],
}


def _split_chart_lines(body: str) -> tuple[str, list[str]]:
    charts = re.findall(r"!\[[^\]]*\]\([^)]*\)", body)
    for chart in charts:
        body = body.replace(chart, "")
    return body.strip(), charts


def _clean_document(agent_id: str, body: str) -> str:
    title = ""
    agent = AGENT_BY_ID.get(agent_id)
    if agent:
        first = next((l.strip() for l in read_text(agent_id, agent.data_files[0]).splitlines() if l.strip()), "")
        title = first
    lines = []
    for raw in body.splitlines():
        line = raw.replace("\t", " ").rstrip()
        stripped = line.strip()
        if title and stripped == title:
            continue
        if re.match(r"^(By\s*[-–]|Date\s*[-–]|Fig(?:ure|\.)?\s*\d+)", stripped):
            continue
        heading = re.match(r"^\d+(?:\.\d+)*\.?\s+([A-Z][^.:]{0,70}):?$", stripped)
        if heading:
            line = f"\n**{heading.group(1).strip()}**"
        elif stripped[:1] in ("•", "", "", "▪", "◦"):
            line = "- " + stripped.lstrip("•▪◦ ").strip()
        else:
            line = re.sub(r" {2,}", " ", stripped)
        lines.append(line)
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _lead_index(question: str, blocks: list[str]) -> int:
    """Index of the section that best answers the question; rare words count most."""
    wanted = _tokens(question)
    block_tokens = [_tokens(block) for block in blocks]
    weight = {
        token: math.log(1 + len(blocks) / (1 + sum(token in tokens for tokens in block_tokens)))
        for token in wanted
    }

    def score(index: int) -> float:
        heading = _tokens(" ".join(re.findall(r"\*\*([^*]+)\*\*", blocks[index])))
        return sum(weight[t] for t in wanted if t in block_tokens[index]) + sum(
            weight[t] for t in wanted if t in heading
        )

    return max(range(len(blocks)), key=score) if blocks else 0


def _chunks(text: str, question: str = "") -> list[str]:
    """Split a long passage into speakable parts at section, then sentence, boundaries.

    With a question, the section that best answers it is moved to the front.
    """
    blocks: list[str] = []
    for block in re.split(r"\n\s*\n", text):
        block = block.strip()
        if not block:
            continue
        if len(block) <= CHUNK_CHARS * 1.5:
            blocks.append(block)
            continue
        current = ""
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", block):
            if current and len(current) + len(sentence) > CHUNK_CHARS:
                blocks.append(current.strip())
                current = ""
            current += sentence + " "
        if current.strip():
            blocks.append(current.strip())
    if question and blocks:
        # Best section first, then the sections that continue it, then the earlier ones.
        lead = _lead_index(question, blocks)
        blocks = blocks[lead:] + blocks[:lead]
    parts, current = [], ""
    for block in blocks:
        if current and len(current) + len(block) > CHUNK_CHARS:
            parts.append(current.strip())
            current = ""
        current += block + "\n\n"
    if current.strip():
        parts.append(current.strip())
    return parts


def _speak_part(agent_id: str, part: str, first: bool) -> str:
    """Retell one chunk of a document as conversation rather than a copy of the page."""
    paragraphs = []
    for index, block in enumerate(b for b in re.split(r"\n\s*\n", part) if b.strip()):
        heading, text = section_to_speech(block)
        if not text:
            continue
        if index == 0 and first:
            if heading:
                lead = random.choice(_FIRST_SECTION[agent_id]).format(
                    h=heading if agent_id != "maintenance" else decapitalise(heading)
                )
            else:
                lead = f"Sure! Here's what {_DOCUMENT_NAMES[agent_id]} says."
            paragraphs.append(f"{lead} {text}")
        elif heading:
            paragraphs.append(f"{random.choice(_NEXT_SECTION).format(h=heading)} {text}")
        else:
            paragraphs.append(text)
    return "\n\n".join(paragraphs)


def _humanise(
    agent_id: str, question: str, draft: str, conversation: Conversation, focus: str = ""
) -> tuple[str, list[str] | None]:
    """Spoken reply for a specialist's evidence: (text, sources to report or None to keep)."""
    body = re.sub(r"^\*\*[^*\n]+\*\*(?: \(UTC\))?\s*\n+", "", draft.strip())
    body, charts = _split_chart_lines(body)
    conversation.pending_more, conversation.pending_agent = [], ""
    focus = focus or question
    sources: list[str] | None = None
    closer = random.choice(_CLOSERS.get(agent_id, [""]))

    if agent_id == "realtime":
        text, sources, healthy = describe_status(focus, question)
        if not healthy:
            closer = random.choice(_CLOSERS["realtime_problem"])
    elif agent_id in ("historical", "visualization"):
        story, paths = describe_history(focus)
        if not paths:
            text = story
            if agent_id == "visualization":
                text = text.replace("summarise it.", "draw the chart for you.")
            closer = "In the meantime, I can check the current status if that's useful."
        elif agent_id == "visualization" and charts:
            text = "I've drawn that from the recorded history; the chart is just below.\n\n" + story
        else:
            text = random.choice(["I went back through the logs.", "Here's what the history shows."]) + " " + story
    elif agent_id in DOCUMENT_AGENTS:
        if "has no document in its data folder" in body:
            text = f"Sorry, I don't have the {AGENT_BY_ID[agent_id].role.lower()}'s document available right now."
            closer = ""
        else:
            parts = _chunks(_clean_document(agent_id, body), focus) or [body]
            text = _speak_part(agent_id, parts[0], first=True)
            if len(parts) > 1:
                conversation.pending_more, conversation.pending_agent = parts[1:], agent_id
                closer = random.choice(
                    [
                        "That's the main part. There's a bit more if you want it; just say *\"tell me more\"*.",
                        "There's more on this in the document, so just say *\"tell me more\"* if you want it.",
                    ]
                )
    else:
        text = body

    pieces = [text, *charts]
    if closer:
        pieces.append(closer)
    return "\n\n".join(pieces), sources


def _continue_reply(conversation: Conversation) -> tuple[str, str] | None:
    if not conversation.pending_more:
        return None
    agent_id = conversation.pending_agent
    part = _speak_part(agent_id, conversation.pending_more.pop(0), first=False)
    lead = random.choice(["Sure, picking up where I left off.", "Okay, here's the rest of it.", "Of course."])
    closer = (
        "There's still a little more. Just say *\"tell me more\"* to keep going."
        if conversation.pending_more
        else random.choice(_CLOSERS.get(agent_id, [""]) or [""])
    )
    if not conversation.pending_more:
        conversation.pending_agent = ""
    return f"{lead} {part}\n\n{closer}".strip(), agent_id


# ---- Entry point -------------------------------------------------------------------------------


def respond(question: str, conversation_id: str | None = None) -> Reply:
    """Answer one message in the context of its conversation."""
    question = question.strip()
    if not question:
        raise ValueError("Question is empty")
    conversation_id = conversation_id or str(uuid.uuid4())
    conversation = STORE.get(conversation_id)
    mode = selected_mode()

    with conversation.lock:
        reply = _respond(question, conversation, mode, conversation_id)
        conversation.turns.append(
            Turn(question=question, topic=reply[1], agent=reply[0].agent, answer=reply[0].answer)
        )
        del conversation.turns[:-MAX_TURNS]
        return reply[0]


def _respond(
    question: str, conversation: Conversation, mode: str, conversation_id: str
) -> tuple[Reply, str]:
    text = _normalise(question)
    last = conversation.turns[-1] if conversation.turns else None
    _, score = rank_agent(question)

    def simple(answer: str, agent: str = "assistant", topic: str = question) -> tuple[Reply, str]:
        role = AGENT_BY_ID[agent].role if agent in AGENT_BY_ID else ASSISTANT_ROLE
        return Reply(answer, agent, role, [], [], mode, conversation_id), topic

    if score == 0 or _GREETING.match(text):
        chat = _small_talk(text, bool(last))
        if chat:
            return simple(chat, topic=last.topic if last else question)

    if _MORE.match(text) and score < 4:
        continued = _continue_reply(conversation)
        if continued:
            answer, agent_id = continued
            return simple(answer, agent_id, last.topic if last else question)
        if last is None:
            return simple(
                "Happy to. What would you like to know more about? You could ask about the "
                "network, the TIA Portal guide, maintenance checks, or the live device status."
            )

    if mode == "crewai":
        history = _history_text(conversation)
        query = (
            f"Earlier in this conversation:\n{history}\n\nCurrent question: {question}"
            if history
            else question
        )
        result = run_query(query)
        return (
            Reply(result.answer, result.agent, result.role, result.sources, result.charts,
                  result.mode, conversation_id),
            question,
        )

    agent_id, data_query, _ = _resolve(question, conversation)
    agent = AGENT_BY_ID[agent_id]
    trace = QueryTrace()
    if has_openai_key():
        answer, _ = answer_for(agent, data_query, trace, history=_history_text(conversation))
    else:
        draft, _ = answer_for(agent, data_query, trace)
        answer, spoken_sources = _humanise(agent_id, question, draft, conversation, focus=data_query)
        if spoken_sources is not None:
            trace.sources[:] = spoken_sources
    return (
        Reply(answer, agent_id, agent.role, trace.sources, trace.charts, "offline", conversation_id),
        data_query,
    )
