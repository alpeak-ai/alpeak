"""A photo sent in chat: gym notes, a whiteboard, a machine's screen (switch "photo_log").

A model that sees pictures writes down what the photo says about training, as plain
lines, and those lines join the athlete's message. From there the coach logs it with its
usual tools, exactly as if they had typed it, and they can see in the thread what was
read. The photo itself is read once and never kept.
"""

from __future__ import annotations

from app import i18n
from app.coach.schemas import MESSAGE_MAX_CHARS
from app.llm.gateway import LLMGateway
from app.models.usage import Feature

FEATURE = "photo_log"

#: What starts the reply when the photo shows no training (the coach answers about it).
NOTHING = "NO_WORKOUT:"

PROMPT = """This photo was sent to a strength coach app. Write down what it says about \
training, one line per exercise, in the language written on the photo (if none, in \
the language with code "{language}"): the exercise, then sets, reps, weight or time as written, for example \
"Bench press: 3 x 8 at 60 kg" or "Rowing machine: 2000 m in 8:10". Keep numbers exactly \
as they are; mark anything you can't read with "?". No other words.
If the photo shows no training at all, reply "{nothing}" and what it shows in a few words."""

LABEL = i18n.N_("Read from the photo:")
NO_TRAINING = i18n.N_("No training on the photo ({what})")


def read(gateway: LLMGateway, photo: str) -> str:
    """The training lines on the photo, or "NO_WORKOUT: …" and what it shows."""
    result = gateway.complete(
        messages=[{"role": "user", "content": PROMPT.format(language=i18n.current(), nothing=NOTHING),
                   "images": [photo]}],
        feature=Feature.photo_reading,
        max_tokens=600,
    )
    return result.text.strip()


def with_photo(message: str, lines: str) -> str:
    """Their message with what the photo said, as they'll see it in the thread."""
    if lines.startswith(NOTHING) or not lines:
        said = i18n._(NO_TRAINING, what=lines.removeprefix(NOTHING).strip() or "?")
    else:
        said = f"{i18n._(LABEL)}\n{lines}"
    text = f"{message.strip()}\n\n{said}" if message.strip() else said
    return text[:MESSAGE_MAX_CHARS]
