"""A photo sent in chat (app/coach/photo_log.py, switch "photo_log"): it reaches a model
that sees pictures in each provider's own shape, holds a fixed price against the allowance
(not its base64 length), and what was read joins the athlete's message in their language.
Reading a real photo needs a model key: the live evals do that."""

from __future__ import annotations

import base64

import pytest

from app import features, i18n
from app.coach import photo_log
from app.llm import messages as wire
from app.llm.gateway import IMAGE_TOKENS, prompt_tokens
from app.llm.routing import ModelTier, model_for
from app.models import Feature
from tests.test_chat_api import client_factory  # noqa: F401 - the keyless client fixture

# A 1x1 white JPEG is enough for the wire shapes; the size check uses a big one.
PIXEL = base64.b64encode(bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc4001f0000010501010101010100000000000000000102030405060708090a0bffc400b5100002010303020403050504040000017d01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a25262728292a3435363738393a434445464748494a535455565758595a636465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffda0008010100003f00fbd3ffd9"
)).decode()
PHOTO = f"data:image/jpeg;base64,{PIXEL}"
SENT = [{"role": "user", "content": "Read this", "images": [PHOTO]}]


def test_mistral_and_compatible_services_get_an_image_part_their_sdk_accepts():
    out = wire.to_mistral(SENT)
    assert out[0]["content"][1] == {"type": "image_url", "image_url": {"url": PHOTO}}
    models = pytest.importorskip("mistralai.client.models")
    models.ChatCompletionRequest(model="mistral-large-latest", messages=out)


def test_claude_gets_a_base64_image_block_before_the_text():
    _, out = wire.to_anthropic(SENT)
    image, text = out[0]["content"]
    assert image == {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                 "data": PIXEL}}
    assert text == {"type": "text", "text": "Read this"}


def test_a_photo_holds_a_fixed_price_not_its_size():
    big = [{"role": "user", "content": "Read this", "images": ["data:image/jpeg;base64," + "A" * 900_000]}]
    plain = [{"role": "user", "content": "Read this"}]
    assert prompt_tokens(None, big, None) == prompt_tokens(None, plain, None) + IMAGE_TOKENS


def test_photos_go_to_the_model_that_sees_pictures():
    # On Mistral the chat model (DeepSeek) is text only: photos go to Large.
    assert model_for(Feature.photo_reading, "mistral") == model_for(Feature.chat, "mistral", ModelTier.mid)


def test_what_was_read_joins_their_message():
    assert photo_log.with_photo("Today's session", "Bench press: 3 x 8 at 60 kg") == (
        "Today's session\n\nRead from the photo:\nBench press: 3 x 8 at 60 kg")
    assert photo_log.with_photo("", "Squat: 5 x 5 at 100 kg") == "Read from the photo:\nSquat: 5 x 5 at 100 kg"
    assert photo_log.with_photo("", "NO_WORKOUT: a dog on a sofa") == (
        "No training on the photo (a dog on a sofa)")
    with i18n.use("fr"):
        assert photo_log.with_photo("", "Squat : 5 x 5 à 100 kg").startswith("Lu sur la photo\u00a0:")


def test_chat_takes_a_photo_only_with_the_switch(client_factory):  # noqa: F811 - the fixture above
    from app.container import get_container

    c = client_factory()
    features.set_everyone(get_container().repo, photo_log.FEATURE, "off")
    assert c.post("/chat", json={"photo": PHOTO}).status_code == 404
    features.set_everyone(get_container().repo, photo_log.FEATURE, "on")
    # Keyless: accepted, then refused like any message without a model.
    r = c.post("/chat", json={"photo": PHOTO})
    assert r.status_code == 503 and r.json()["detail"]["reason"] == "no_llm_key"
    assert c.post("/chat", json={"photo": "data:text/html;base64,PGI+"}).status_code == 422
    assert c.post("/chat", json={}).status_code == 422
