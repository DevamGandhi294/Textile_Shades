#!/usr/bin/env python3
"""Checks the web API (api.py): setting limits, error messages and the paid
"Make border perfect" endpoint. No network calls: OpenAI is never contacted.

    python tests/api_test.py          (also works with pytest)
"""
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import numpy as np  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import api  # noqa: E402  (this also reads backend/.env)
import chat  # noqa: E402
import perfect  # noqa: E402

# start from a clean, offline setup whatever is in backend/.env
for var in ("OPENAI_API_KEY", "API_TOKEN", "PERFECT_MAX_PER_SESSION", "PERFECT_MAX_PER_HOUR",
            "CHAT_MAX_MESSAGES_PER_SESSION", "CHAT_MAX_PER_HOUR"):
    os.environ.pop(var, None)


def _no_network(*a, **k):
    raise AssertionError("a test tried to call OpenAI")


perfect.httpx.post = _no_network
api.USAGE_LOG = ROOT / "outputs" / f"api_test_usage_{os.getpid()}.jsonl"   # keep the real cost log clean
api.LINES_ON_UPLOAD = True                                     # most tests check the local results of the upload

SAMPLE = ROOT / "samples" / "06_kurta_web_image.jpg"
CLASSIC = '{"method": "classic"}'
client = TestClient(api.app)


def new_session():
    with open(SAMPLE, "rb") as f:
        r = client.post("/api/sessions", files={"file": (SAMPLE.name, f, "image/jpeg")}, data={"settings": CLASSIC})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def fake_perfect(picture, kind="sketch", color="#000000", extra=None):
    rgb = np.full(picture.shape[:2] + (3,), 255, np.uint8)
    return rgb, {"model": "fake", "quality": "medium", "size": "1024x1024", "usage": None}


# ----------------------------------------------------------------- 1. setting limits

def test_bad_settings_return_422():
    sid = new_session()
    for bad in ({"dpi": 0}, {"dpi": -300}, {"width_cm": -5}, {"width_cm": 100000},
                {"method": "banana"}, {"even_width": "banana"}):
        r = client.post(f"/api/sessions/{sid}/update", json={"method": "classic", **bad})
        assert r.status_code == 422, (bad, r.status_code, r.text)


def test_valid_update_and_svg_download():
    sid = new_session()
    r = client.post(f"/api/sessions/{sid}/update", json={"method": "classic", "dpi": 300, "width_cm": 20})
    assert r.status_code == 200, r.text
    r = client.get(f"/api/sessions/{sid}/download", params={"fmt": "svg"})
    assert r.status_code == 200 and r.content.lstrip().startswith(b"<"), r.status_code


def test_too_large_output_returns_422():
    sid = new_session()
    r = client.post(f"/api/sessions/{sid}/update", json={"method": "classic", "dpi": 1200, "width_cm": 300})
    assert r.status_code == 200, r.text
    r = client.get(f"/api/sessions/{sid}/download", params={"fmt": "png"})
    assert r.status_code == 422 and "too large" in r.json()["detail"], r.text


# ----------------------------------------------------------------- 2. no server paths in errors

def test_corrupt_upload_returns_400_without_paths():
    r = client.post("/api/sessions", files={"file": ("broken.jpg", b"this is not an image", "image/jpeg")})
    assert r.status_code == 400, r.status_code
    detail = r.json()["detail"]
    for leak in ("/tmp", "\\", "sketch_api_", "Temp"):
        assert leak not in detail, detail


# ----------------------------------------------------------------- 3. Make border perfect

def test_perfect_without_key_returns_502_setup_message():
    sid = new_session()
    r = client.post(f"/api/sessions/{sid}/perfect")
    assert r.status_code == 502 and "OPENAI_API_KEY" in r.json()["detail"], r.text


def test_perfect_needs_token_when_set():
    sid = new_session()
    os.environ["API_TOKEN"] = "test-secret"
    try:
        assert client.post(f"/api/sessions/{sid}/perfect").status_code == 401
        r = client.post(f"/api/sessions/{sid}/perfect", headers={"Authorization": "Bearer wrong"})
        assert r.status_code == 401
    finally:
        os.environ.pop("API_TOKEN", None)


def test_perfect_per_session_limit():
    sid = new_session()
    real = perfect.make_perfect
    perfect.make_perfect = fake_perfect
    os.environ["PERFECT_MAX_PER_SESSION"] = "2"
    try:
        replies = [client.post(f"/api/sessions/{sid}/perfect") for _ in range(3)]
        assert [r.status_code for r in replies] == [200, 200, 429], [r.status_code for r in replies]
        assert replies[1].json()["perfect"] == {"used": 2, "limit": 2}, replies[1].json()["perfect"]
        r = client.post(f"/api/sessions/{sid}/update", json={"method": "classic"})
        assert r.json()["perfect"] == {"used": 2, "limit": 2}, r.json()["perfect"]
        assert client.get(f"/api/sessions/{sid}/download", params={"fmt": "perfect"}).status_code == 200
    finally:
        perfect.make_perfect = real
        os.environ.pop("PERFECT_MAX_PER_SESSION", None)
        api.USAGE_LOG.unlink(missing_ok=True)


def test_perfect_hourly_limit():
    real = perfect.make_perfect
    perfect.make_perfect = fake_perfect
    os.environ["PERFECT_MAX_PER_HOUR"] = "1"
    api._perfect_times.clear()
    try:
        assert client.post(f"/api/sessions/{new_session()}/perfect").status_code == 200
        assert client.post(f"/api/sessions/{new_session()}/perfect").status_code == 429
    finally:
        perfect.make_perfect = real
        os.environ.pop("PERFECT_MAX_PER_HOUR", None)
        api._perfect_times.clear()
        api.USAGE_LOG.unlink(missing_ok=True)


# ----------------------------------------------------------------- 4. Chat to perfect

OFF_TOPIC = {"on_topic": False, "reply": "", "edit_instruction": None, "model": "fake", "usage": None}
ON_TOPIC = {"on_topic": True, "reply": "Making the lines thinner.", "edit_instruction": "Make the lines thinner.",
            "model": "fake", "usage": {"total_tokens": 1}}


class FakeChat:
    """Replaces the paid text and image calls; remembers what was asked."""

    def __init__(self, verdict):
        self.verdict, self.questions, self.redraws = verdict, [], []

    def classify(self, message, history=()):
        self.questions.append((message, list(history)))
        return dict(self.verdict)

    def make_perfect(self, picture, kind="sketch", color="#000000", extra=None):
        assert kind in perfect.PROMPTS, f"unknown picture type: {kind}"   # the real function refuses these
        self.redraws.append(extra)
        return np.full(picture.shape[:2] + (3,), 255, np.uint8), {"model": "fake", "usage": None}


def with_fake(verdict, fn):
    fake = FakeChat(verdict)
    real = (chat.classify, perfect.make_perfect)
    chat.classify, perfect.make_perfect = fake.classify, fake.make_perfect
    api._chat_times.clear()
    api._perfect_times.clear()
    try:
        fn(fake)
    finally:
        chat.classify, perfect.make_perfect = real
        api._chat_times.clear()
        api._perfect_times.clear()
        api.USAGE_LOG.unlink(missing_ok=True)
        for var in ("CHAT_MAX_MESSAGES_PER_SESSION", "PERFECT_MAX_PER_SESSION", "API_TOKEN"):
            os.environ.pop(var, None)


def test_chat_off_topic_is_refused_and_makes_no_image():
    def run(fake):
        sid = new_session()
        r = client.post(f"/api/sessions/{sid}/chat", json={"message": "who won the cricket match?"})
        body = r.json()
        assert r.status_code == 200 and body["image"] is None and body["reply"] == chat.REFUSAL, body
        assert fake.redraws == [], "an off-topic message must not call the image model"
        assert body["perfect"]["used"] == 0 and body["chat"]["used"] == 1, body
    with_fake(OFF_TOPIC, run)


def test_chat_edit_makes_one_image_with_the_instruction():
    def run(fake):
        sid = new_session()
        r = client.post(f"/api/sessions/{sid}/chat", json={"message": "make the lines thinner"})
        body = r.json()
        assert r.status_code == 200 and body["image"].startswith("data:image/png"), body
        assert fake.redraws == ["Make the lines thinner."], fake.redraws
        assert body["reply"] == "Making the lines thinner." and body["perfect"]["used"] == 1, body
        # the next message sees the earlier turn, and refines the last perfect border
        client.post(f"/api/sessions/{sid}/chat", json={"message": "a bit more"})
        assert len(fake.questions[1][1]) == 2, fake.questions[1]
        assert client.get(f"/api/sessions/{sid}/download", params={"fmt": "perfect"}).status_code == 200
    with_fake(ON_TOPIC, run)


def test_chat_question_without_edit_makes_no_image():
    def run(fake):
        r = client.post(f"/api/sessions/{new_session()}/chat", json={"message": "how do I get thinner lines?"})
        assert r.status_code == 200 and r.json()["image"] is None and fake.redraws == [], r.text
    with_fake({**ON_TOPIC, "edit_instruction": None, "reply": "Ask me to make the lines thinner."}, run)


def test_chat_message_length_is_checked():
    sid = new_session()
    for bad in ("", "   ", "x" * (api.CHAT_MAX_CHARS + 1)):
        r = client.post(f"/api/sessions/{sid}/chat", json={"message": bad})
        assert r.status_code == 422, (len(bad), r.status_code)


def test_chat_needs_token_when_set():
    def run(fake):
        sid = new_session()
        os.environ["API_TOKEN"] = "test-secret"
        assert client.post(f"/api/sessions/{sid}/chat", json={"message": "thinner"}).status_code == 401
        ok = client.post(f"/api/sessions/{sid}/chat", json={"message": "thinner"},
                         headers={"Authorization": "Bearer test-secret"})
        assert ok.status_code == 200, ok.text
    with_fake(OFF_TOPIC, run)


def test_chat_message_limit_per_photo():
    def run(fake):
        sid = new_session()
        os.environ["CHAT_MAX_MESSAGES_PER_SESSION"] = "2"
        codes = [client.post(f"/api/sessions/{sid}/chat", json={"message": "hi"}).status_code for _ in range(3)]
        assert codes == [200, 200, 429], codes
    with_fake(OFF_TOPIC, run)


def test_chat_edits_share_the_image_limit():
    def run(fake):
        sid = new_session()
        os.environ["PERFECT_MAX_PER_SESSION"] = "1"
        codes = [client.post(f"/api/sessions/{sid}/chat", json={"message": "thinner"}).status_code for _ in range(2)]
        assert codes == [200, 429], codes
        assert len(fake.redraws) == 1, fake.redraws
    with_fake(ON_TOPIC, run)


def test_chat_without_key_returns_502_setup_message():
    sid = new_session()
    r = client.post(f"/api/sessions/{sid}/chat", json={"message": "thinner"})
    assert r.status_code == 502 and "OPENAI_API_KEY" in r.json()["detail"], r.text
    assert client.post(f"/api/sessions/{sid}/update", json={"method": "classic"}).json()["chat"]["used"] == 0


class FakeResponse:
    def __init__(self, content=None, status=200, refusal=None):
        self.status_code = status
        self._body = {"choices": [{"message": {"content": content, "refusal": refusal}}], "usage": {"total_tokens": 7}}
        self.text = "error"

    def json(self):
        return self._body


def classify_with(response):
    seen = {}

    def post(url, json=None, headers=None, timeout=None):
        seen.update(url=url, body=json)
        return response

    real, had_key = chat.httpx.post, os.environ.get("OPENAI_API_KEY")
    chat.httpx.post, os.environ["OPENAI_API_KEY"] = post, "sk-test"
    try:
        return chat.classify("make it thinner", [{"role": "user", "content": "hello"}]), seen
    finally:
        chat.httpx.post = real
        os.environ.pop("OPENAI_API_KEY", None) if had_key is None else os.environ.__setitem__("OPENAI_API_KEY", had_key)


def test_chat_classify_request_and_parsing():
    answer = '{"on_topic": true, "reply": "**Okay**, thinner lines.\\n", "edit_instruction": "Make the lines thinner."}'
    verdict, seen = classify_with(FakeResponse(answer))
    body = seen["body"]
    assert body["model"] == "gpt-4.1-mini" and body["max_completion_tokens"] <= 200, body
    assert body["response_format"]["json_schema"]["strict"] is True
    assert [m["role"] for m in body["messages"]] == ["system", "user", "user"], body["messages"]
    assert body["messages"][-1]["content"] == "make it thinner"
    assert verdict["on_topic"] and verdict["edit_instruction"] == "Make the lines thinner."
    assert verdict["reply"] == "Okay, thinner lines.", verdict["reply"]
    # an off-topic verdict never carries text or an instruction, whatever the model wrote
    off, _ = classify_with(FakeResponse('{"on_topic": false, "reply": "sure!", "edit_instruction": "do evil"}'))
    assert off == {**off, "on_topic": False, "reply": "", "edit_instruction": None}, off
    # the model declining on its own counts as off topic
    declined, _ = classify_with(FakeResponse(None, refusal="I cannot help with that."))
    assert declined["on_topic"] is False
    try:
        classify_with(FakeResponse("not json"))
        raise AssertionError("an unreadable answer must raise ChatError")
    except chat.ChatError:
        pass


# ----------------------------------------------------------------- 5. Colour layers

COLOUR_SAMPLE = ROOT / "samples" / "07_color_border.jpg"


def new_colour_session(settings=CLASSIC):
    with open(COLOUR_SAMPLE, "rb") as f:
        r = client.post("/api/sessions", files={"file": (COLOUR_SAMPLE.name, f, "image/jpeg")}, data={"settings": settings})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_layers_find_the_colours_of_the_design():
    sid = new_colour_session()
    r = client.post(f"/api/sessions/{sid}/layers", json={})
    assert r.status_code == 200, r.text
    names = {e["name"] for e in r.json()["palette"]}
    assert names == {"Pink", "Orange", "Green", "Yellow"}, names
    assert r.json()["image"].startswith("data:image/png")
    assert abs(sum(e["share"] for e in r.json()["palette"]) - 1) < 1e-6


def test_layers_number_of_colours_merge_and_hide():
    sid = new_colour_session()
    url = f"/api/sessions/{sid}/layers"
    full = client.post(url, json={}).json()
    assert len(client.post(url, json={"colors": 2}).json()["palette"]) == 2
    pink = next(e["id"] for e in full["palette"] if e["name"] == "Pink")
    orange = next(e["id"] for e in full["palette"] if e["name"] == "Orange")
    merged = client.post(url, json={"merge": [[orange, pink]]}).json()["palette"]
    assert len(merged) == len(full["palette"]) - 1, merged
    hidden = client.post(url, json={"hidden": [pink]}).json()
    assert hidden["image"] != full["image"], "hiding a layer must change the preview"
    assert [e["id"] for e in hidden["palette"]] == [e["id"] for e in full["palette"]], "hiding keeps the layer list"


def test_a_pencil_sketch_has_no_colour_layers():
    """Tinted paper and shadows are not colours: a grey sketch gets an empty layer list, not false layers."""
    with open(ROOT / "samples" / "05_peacock_phone_photo.jpg", "rb") as f:
        sid = client.post("/api/sessions", files={"file": ("p.jpg", f, "image/jpeg")}, data={"settings": CLASSIC}).json()["id"]
    r = client.post(f"/api/sessions/{sid}/layers", json={})
    assert r.status_code == 200 and r.json()["palette"] == [], r.text[:200]
    assert client.get(f"/api/sessions/{sid}/download", params={"fmt": "layers-svg"}).status_code == 400


def test_layers_bad_input_is_rejected():
    sid = new_colour_session()
    url = f"/api/sessions/{sid}/layers"
    for bad in ({"colors": 99}, {"colors": -1}, {"merge": [[0, 99]]}, {"merge": [[0]]}, {"hidden": [-1]}, {"colors": "many"}):
        assert client.post(url, json=bad).status_code == 422, bad


def test_layers_need_black_and_white_output():
    sid = new_colour_session('{"method": "classic", "output": "scan"}')
    r = client.post(f"/api/sessions/{sid}/layers", json={})
    assert r.status_code == 400 and "Black & white" in r.json()["detail"], r.text


def test_layers_svg_download_has_a_group_per_colour():
    sid = new_colour_session()
    client.post(f"/api/sessions/{sid}/layers", json={})
    r = client.get(f"/api/sessions/{sid}/download", params={"fmt": "layers-svg"})
    assert r.status_code == 200 and "_layers.svg" in r.headers["content-disposition"], r.text[:200]
    text = r.text
    assert text.count('inkscape:groupmode="layer"') == 5, text.count('inkscape:groupmode="layer"')   # 4 colours + lines
    for label in ("01 Pink", "Lines"):
        assert f'inkscape:label="{label}"' in text, label
    assert text.count("<path") >= 5, text.count("<path")                 # a path per colour + the lines


def test_layers_zip_download_has_transparent_png_layers():
    import io
    import zipfile

    from PIL import Image

    sid = new_colour_session()
    r = client.get(f"/api/sessions/{sid}/download", params={"fmt": "layers-zip"})
    assert r.status_code == 200, r.text[:200]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert "lines.png" in names and "composite.png" in names and len([n for n in names if n[:2].isdigit()]) == 4, names
    sizes = set()
    for name in names:
        im = Image.open(io.BytesIO(z.read(name)))
        assert im.mode == "RGBA", name
        sizes.add(im.size)
    assert len(sizes) == 1, f"all layer images must have the same size: {sizes}"
    first = Image.open(io.BytesIO(z.read(sorted(n for n in names if n[:2].isdigit())[0])))
    assert first.getchannel("A").getextrema() == (0, 255), "a layer is transparent except where it has colour"


def test_layers_download_respects_the_size_limit():
    sid = new_colour_session('{"method": "classic", "dpi": 1200, "width_cm": 300}')
    r = client.get(f"/api/sessions/{sid}/download", params={"fmt": "layers-svg"})
    assert r.status_code == 422 and "too large" in r.json()["detail"], r.text


def test_colour_names_are_plain_words():
    from sketchclean.layers import colour_name
    assert colour_name((226, 112, 160)) == "Pink" and colour_name((70, 150, 84)) == "Green"
    assert colour_name((240, 150, 60)) == "Orange" and colour_name((250, 250, 250)) == "White"
    assert colour_name((40, 40, 40)) == "Black" and colour_name((140, 140, 140)) == "Grey"


# ----------------------------------------------------------------- 6. Perfect border is lines on transparent

def lines_on_white(picture, kind="sketch", color="#000000", extra=None):
    """Stand-in for the AI: a black bar on white paper, at the size of the picture."""
    rgb = np.full(picture.shape[:2] + (3,), 255, np.uint8)
    h, w = rgb.shape[:2]
    rgb[h // 2 - 8:h // 2 + 8, w // 10:w * 9 // 10] = 0
    return rgb, {"model": "fake", "usage": None}


def test_perfect_download_is_black_lines_on_transparent():
    import io

    from PIL import Image

    real = perfect.make_perfect
    seen = []

    def fake(picture, kind="sketch", color="#000000", extra=None):
        seen.append(picture)
        return lines_on_white(picture, kind, color, extra)

    perfect.make_perfect = fake
    chat_real = chat.classify
    chat.classify = lambda message, history=(): dict(ON_TOPIC)
    api._perfect_times.clear()
    api._chat_times.clear()
    try:
        sid = new_session()
        assert client.post(f"/api/sessions/{sid}/perfect").status_code == 200
        r = client.get(f"/api/sessions/{sid}/download", params={"fmt": "perfect"})
        im = Image.open(io.BytesIO(r.content))
        assert im.mode == "RGBA", im.mode
        rgba = np.asarray(im)
        assert rgba[..., 3].min() == 0 and rgba[..., 3].max() == 255, "paper must be transparent, lines opaque"
        assert (rgba[rgba[..., 3] == 255][:, :3] == 0).all(), "the opaque pixels are the black lines"
        # the next chat edit starts from this picture, which must go back onto white paper (not black)
        assert client.post(f"/api/sessions/{sid}/chat", json={"message": "thinner"}).status_code == 200
        assert seen[-1].mean() > 200, "the last perfect border was sent as a black picture"
    finally:
        perfect.make_perfect, chat.classify = real, chat_real
        api._perfect_times.clear()
        api._chat_times.clear()
        api.USAGE_LOG.unlink(missing_ok=True)


def test_make_perfect_has_soft_edges_and_the_line_colour():
    import base64

    import cv2

    bar = np.full((1536, 1024), 255, np.uint8)
    bar[700:740, 100:900] = 0
    bar = cv2.GaussianBlur(bar, (0, 0), 1.5)                          # a soft edge, like an anti-aliased line
    png = base64.b64encode(cv2.imencode(".png", bar)[1].tobytes()).decode()

    class Answer:
        status_code, text = 200, ""

        def json(self):
            return {"data": [{"b64_json": png}], "usage": {"total_tokens": 1}}

    real_post, real_key = perfect.httpx.post, os.environ.get("OPENAI_API_KEY")
    perfect.httpx.post, os.environ["OPENAI_API_KEY"] = (lambda *a, **k: Answer()), "sk-test"
    try:
        rgb, meta = perfect.make_perfect(np.full((300, 200, 3), 255, np.uint8), "sketch", "#1d4ed8")
    finally:
        perfect.httpx.post = real_post
        os.environ.pop("OPENAI_API_KEY", None) if real_key is None else os.environ.__setitem__("OPENAI_API_KEY", real_key)
    assert max(rgb.shape[:2]) == 2400 and rgb.shape[2] == 3, rgb.shape
    ink = (rgb == (29, 78, 216)).all(axis=2)
    assert ink.any(), "fully inked pixels have exactly the line colour"
    middle_column = rgb[:, rgb.shape[1] // 2]
    assert len({tuple(px) for px in middle_column}) > 2, "the edge is soft, not a hard black/white cut"
    rgba = perfect.to_transparent(rgb, "#1d4ed8")
    assert rgba[..., 3].min() == 0 and rgba[..., 3].max() == 255
    assert (rgba[..., :3] == (29, 78, 216)).all(), "every pixel carries the line colour; only the transparency varies"


# ----------------------------------------------------------------- 7. One layered PSD

def open_psd(content):
    import io

    from psd_tools import PSDImage
    return PSDImage.open(io.BytesIO(content))


def test_layers_psd_has_background_colours_and_lines():
    sid = new_colour_session()
    r = client.get(f"/api/sessions/{sid}/download", params={"fmt": "layers-psd"})
    assert r.status_code == 200 and "_layers.psd" in r.headers["content-disposition"], r.text[:200]
    psd = open_psd(r.content)
    assert [layer.name for layer in psd] == ["Background", "Reference (original photo)", "01 Pink", "02 Orange",
                                             "03 Green", "04 Yellow", "Lines"], [layer.name for layer in psd]
    assert all(layer.kind == "pixel" for layer in psd)
    assert [layer.visible for layer in psd] == [True, False, True, True, True, True, True], \
        "only the reference photo is hidden"
    flat = psd.composite()                                       # what Photoshop shows with every layer on
    u = 1.5                                                      # working pixels per photo pixel for this sample
    pink = flat.getpixel((int((200 + 52) * u), int(350 * u)))
    orange = flat.getpixel((int((500 + 52) * u), int(350 * u)))
    green = flat.getpixel((int(350 * u), int(350 * u)))
    assert pink[0] > 200 and pink[1] < 150, pink
    assert orange[0] > 220 and 110 < orange[1] < 200 and orange[2] < 110, orange
    assert green[1] > green[0] and green[1] > green[2], green
    assert flat.getpixel((5, 5)) == (255, 255, 255), "paper stays white"


def test_perfect_psd_puts_the_ai_lines_over_the_same_colours():
    import cv2

    shift = (3, 2)                                               # the AI redraws the lines a few pixels off

    def fake_ai(picture, kind="sketch", color="#000000", extra=None):
        ink = cv2.cvtColor(picture, cv2.COLOR_RGB2GRAY) < 60    # the dark lines of the scan
        ink = np.roll(ink, shift, axis=(0, 1))
        rgb = np.full(picture.shape[:2] + (3,), 255, np.uint8)
        rgb[ink] = (0, 0, 0)
        return rgb, {"model": "fake", "usage": None}

    real = perfect.make_perfect
    perfect.make_perfect = fake_ai
    api._perfect_times.clear()
    try:
        sid = new_colour_session()
        assert client.get(f"/api/sessions/{sid}/download", params={"fmt": "perfect-psd"}).status_code == 404, \
            "needs a perfect border first"
        assert client.post(f"/api/sessions/{sid}/perfect").status_code == 200
        r = client.get(f"/api/sessions/{sid}/download", params={"fmt": "perfect-psd"})
        assert r.status_code == 200 and "_perfect_layers.psd" in r.headers["content-disposition"], r.text[:200]
        psd = open_psd(r.content)
        names = [layer.name for layer in psd]
        assert names[0] == "Background" and names[-1] == "Perfect border", names
        assert {"01 Pink", "02 Orange", "03 Green", "04 Yellow"} <= set(names), names
        flat = psd.composite()
        u = 1.5
        pink = flat.getpixel((int((200 + 52) * u), int(350 * u)))
        orange = flat.getpixel((int((500 + 52) * u), int(350 * u)))
        green = flat.getpixel((int(350 * u), int(350 * u)))
        assert pink[0] > 200 and pink[1] < 150, pink
        assert orange[0] > 220 and 110 < orange[1] < 200 and orange[2] < 110, orange
        assert green[1] > green[0] and green[1] > green[2], green
    finally:
        perfect.make_perfect = real
        api._perfect_times.clear()
        api.USAGE_LOG.unlink(missing_ok=True)


def test_perfect_psd_without_colours_still_has_the_lines_layer():
    """A black-and-white sketch has no colour layers: the PSD is the white background + the perfect border."""
    def fake_ai(picture, kind="sketch", color="#000000", extra=None):
        return lines_on_white(picture, kind, color, extra)

    real = perfect.make_perfect
    perfect.make_perfect = fake_ai
    api._perfect_times.clear()
    try:
        sid = new_session()
        assert client.post(f"/api/sessions/{sid}/perfect").status_code == 200
        r = client.get(f"/api/sessions/{sid}/download", params={"fmt": "perfect-psd"})
        assert r.status_code == 200, r.text[:200]
        assert [layer.name for layer in open_psd(r.content)] == ["Background", "Reference (original photo)", "Perfect border"]
    finally:
        perfect.make_perfect = real
        api._perfect_times.clear()
        api.USAGE_LOG.unlink(missing_ok=True)


# ----------------------------------------------------------------- 8. AI layers (layer_pipeline.py)

import layer_pipeline  # noqa: E402

LAYERS = [{"name": "Outline", "description": "All the black outlines of the design.", "fill_color": "#222222",
           "border_color": "#111111"},
          {"name": "Flowers", "description": "The dark pink flower petals.", "fill_color": "#e04080",
           "border_color": "#C2185B"},
          {"name": "Leaves", "description": "The green leaves.", "fill_color": "#80b040", "border_color": "#558b2f"}]


def analysis(**changes):
    return {"image_type": "color", "is_complete": True, "is_symmetric": False, "mirror": False,
            "background_color": "#1f7a78", "layers": LAYERS, **changes}


class Answer:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self):
        return self._body


class FakeOpenAI:
    """Replaces httpx.post: the analysis (chat completions) and every layer picture (image edits)."""

    def __init__(self, answer, fail=False):
        self.answer, self.fail = answer, fail               # fail: the image call fails
        self.chats, self.images = [], []

    def __call__(self, url, json=None, data=None, files=None, headers=None, timeout=None):
        import base64

        import cv2
        if "chat/completions" in url:
            self.chats.append(json)
            content = self.answer if isinstance(self.answer, str) else __import__("json").dumps(self.answer)
            return Answer(200, {"choices": [{"message": {"content": content, "refusal": None}}], "usage": {"total_tokens": 5}})
        self.images.append({"data": data, "files": files})
        if self.fail:
            return Answer(500, {"error": {"message": "the image model is busy"}})
        if data.get("background") == "transparent":                          # a model that draws on transparency
            img = np.zeros((1536, 1024, 4), np.uint8)
            img[600:640, 100:300] = (180, 40, 120, 255)
        elif "black outlines" in data["prompt"]:                             # a colour design: black closed shapes on white
            img = np.full((1536, 1024, 3), 255, np.uint8)
            img[:, ::128] = 0
            img[::128] = 0
            img = cv2.erode(img, np.ones((4, 4), np.uint8))                  # a grid of closed boxes, 4 px lines
        else:                                                                # drawn on white: the white becomes transparent
            img = np.full((1536, 1024, 3), 255, np.uint8)
            img[600:640, 100:300] = (180, 40, 120)
        png = base64.b64encode(cv2.imencode(".png", img)[1].tobytes()).decode()
        return Answer(200, {"data": [{"b64_json": png}], "usage": {"total_tokens": 9}})


def with_openai(answer, fn, fail=False):
    fake = FakeOpenAI(answer, fail)
    real_post, real_key = perfect.httpx.post, os.environ.get("OPENAI_API_KEY")
    perfect.httpx.post, os.environ["OPENAI_API_KEY"] = fake, "sk-test"
    api._perfect_times.clear()
    api._chat_times.clear()
    try:
        fn(fake)
    finally:
        perfect.httpx.post = real_post
        os.environ.pop("OPENAI_API_KEY", None) if real_key is None else os.environ.__setitem__("OPENAI_API_KEY", real_key)
        api._perfect_times.clear()
        api._chat_times.clear()
        api.USAGE_LOG.unlink(missing_ok=True)
        for var in ("PERFECT_MAX_PER_HOUR", "AI_LAYERS_MAX_RUNS_PER_SESSION", "API_TOKEN"):
            os.environ.pop(var, None)


def with_ai_tracing(fn):
    """The older method for colour designs (AI_LAYERS_METHOD=ai): one image call traces the design."""
    def run():
        before, layer_pipeline.METHOD = layer_pipeline.METHOD, "ai"
        try:
            fn()
        finally:
            layer_pipeline.METHOD = before
    run.__name__ = fn.__name__
    return run


def analyse(sid, machine="embroidery"):
    return client.post(f"/api/sessions/{sid}/ai-analyse", json={"machine": machine})


def test_ai_analysis_picks_layers_and_the_model():
    def run(fake):
        sid = new_colour_session()
        r = analyse(sid, "embroidery")
        assert r.status_code == 200, r.text
        plan = r.json()["plan"]
        assert plan["model"] == layer_pipeline.MODEL_COMPLETE and plan["machine"] == "embroidery"
        assert [x["name"] for x in plan["layers"]] == ["Outline", "Flowers", "Leaves"] and r.json()["runs"] == {"used": 0, "limit": 2}
        body = fake.chats[0]
        assert body["model"] == layer_pipeline.ANALYSIS_MODEL and body["response_format"]["json_schema"]["strict"] is True
        user = body["messages"][1]["content"]
        assert user[1]["image_url"]["url"].startswith("data:image/png;base64,"), "the photo is sent without JPEG loss"
        system = body["messages"][0]["content"]
        assert "ONE layer for EVERY distinct colour" in system and "small details count too" in system
        assert "thread colour" in system and "Embroidery" in user[0]["text"]
        analyse(sid, "cad")
        assert "colour by colour" in fake.chats[1]["messages"][0]["content"]
        analyse(sid, "print")
        assert "one ink colour per layer" in fake.chats[2]["messages"][0]["content"]
    with_openai(analysis(), run)


def test_ai_analysis_routes_an_incomplete_design_to_the_other_model():
    def run(fake):
        plan = analyse(new_colour_session()).json()["plan"]
        assert plan["is_complete"] is False and plan["model"] == layer_pipeline.MODEL_INCOMPLETE
        assert layer_pipeline.MODEL_COMPLETE != layer_pipeline.MODEL_INCOMPLETE
    with_openai(analysis(is_complete=False), run)


def test_ai_analysis_cleans_up_what_the_ai_says():
    many = [{"name": "Petals", "description": f"Petal group {n}."} for n in range(12)] + [{"name": "", "description": "no name"}]

    def run(fake):
        plan = analyse(new_colour_session()).json()["plan"]
        names = [x["name"] for x in plan["layers"]]
        assert len(names) == layer_pipeline.MAX_LAYERS and len({n.lower() for n in names}) == len(names), names
        assert plan["mirror"] is False, "mirror counts only for a symmetric design"
        assert analyse(new_colour_session(), "banana").status_code == 422
    with_openai(analysis(layers=many, mirror=True, is_symmetric=False), run)


def test_ai_analysis_errors_are_readable():
    def unreadable(fake):
        r = analyse(new_colour_session())
        assert r.status_code == 502 and "could not be read" in r.json()["detail"], r.text
        assert client.post(f"/api/sessions/{new_colour_session()}/update", json={"method": "classic"}).json()["chat"]["used"] == 0
    with_openai("this is not json", unreadable)

    def empty(fake):
        r = analyse(new_colour_session())
        assert r.status_code == 502 and "could not find any layers" in r.json()["detail"], r.text
    with_openai(analysis(layers=[]), empty)
    with_ai_tracing(lambda: no_key_message(new_colour_session()))()               # the older method needs the key


def no_key_message(sid):
    r = analyse(sid)
    assert r.status_code == 502 and "OPENAI_API_KEY" in r.json()["detail"], r.text


def test_colour_layers_work_without_an_openai_key():
    assert client.get("/api/health").json()["layers"] is True and not perfect.available()
    sid = new_colour_session()
    r = analyse(sid)                                                          # _no_network: a call would fail
    assert r.status_code == 200, r.text
    plan = r.json()["plan"]
    assert plan["ai_picture"] is False and len(plan["layers"]) >= 4 and api._sessions[sid].chat_calls == 0
    made = client.post(f"/api/sessions/{sid}/ai-layers")
    assert made.status_code == 200, made.text
    assert [x["name"] for x in made.json()["layers"]][1:] == [x["name"] for x in plan["layers"]], "what was promised is made"
    body, kept = made.json(), ai_layers_of(sid)
    assert all(re.fullmatch("#[0-9a-f]{6}", x["color"]) for x in body["layers"]), body["layers"]
    off = client.get(f"/api/sessions/{sid}/ai-layers", params={"hidden": "1"}).json()
    assert off["borders"] != body["borders"] and off["image"] != body["image"], "a hidden colour leaves BOTH pictures"
    only = layer_pipeline.composite(kept[2:], False)
    assert off["borders"] == api._data_url(only), "exactly that layer is gone, every other one stays"
    assert client.get(f"/api/sessions/{sid}/ai-layers", params={"hidden": ""}).json()["borders"] == body["borders"]
    assert client.get(f"/api/sessions/{sid}/ai-layers", params={"hidden": "0"}).json()["borders"] == body["borders"]
    no_key_message(new_session())                                             # a line design still needs the AI


def ai_layers_of(sid):
    """The layers kept for this photo: [(name, rgba)], the background colour first."""
    return api._sessions[sid].ai_layers["layers"]


@with_ai_tracing
def test_ai_layers_make_one_clean_copy_and_a_border_layer_per_colour():
    def run(fake):
        sid = new_colour_session()
        assert client.post(f"/api/sessions/{sid}/ai-layers").status_code == 400, "check the design first"
        analyse(sid, "embroidery")
        r = client.post(f"/api/sessions/{sid}/ai-layers")
        assert r.status_code == 200, r.text
        assert len(fake.images) == 1, "ONE AI picture for all the layers"
        names = [x["name"] for x in r.json()["layers"]]
        assert names[0] == "Background colour" and len(names) > 1, names
        body = r.json()
        assert body["image"].startswith("data:image/png") and body["runs"] == {"used": 1, "limit": 2}
        assert body["drawing"].startswith("data:image/png") and body["borders"].startswith("data:image/png")
        assert len({body["image"], body["drawing"], body["borders"]}) == 3, "outline, borders and layers are 3 pictures"
        call = fake.images[0]["data"]
        prompt = call["prompt"]
        assert "Machine type: Embroidery" in prompt and "black outlines" in prompt and "fully CLOSED black" in prompt
        assert "EXACTLY its position" in prompt and "ONE shared line" in prompt and "NO colour, fill" in prompt
        assert all(l["description"] in prompt and l["fill_color"] in prompt for l in LAYERS)
        assert call["model"] == layer_pipeline.MODEL_COMPLETE and call["quality"] == layer_pipeline.LAYER_QUALITY
        assert "background" not in call, "black lines on white, not transparent"
        svg = client.get(f"/api/sessions/{sid}/download", params={"fmt": "ai-layers-svg"})
        assert svg.status_code == 200 and svg.headers["content-type"].startswith("image/svg+xml")
        assert svg.text.count("<g id=") == len(names) and "<path" in svg.text, "one vector group per layer"
        drawn = [rgba[..., 3] > 0 for _, rgba in ai_layers_of(sid)[1:]]
        assert all(d.any() for d in drawn), "every layer has a border"
        psd = open_psd(client.get(f"/api/sessions/{sid}/download", params={"fmt": "ai-layers-psd"}).content)
        assert [x.name for x in psd] == ["Background", "Reference (original photo)"] + names, [x.name for x in psd]
        assert [x.visible for x in psd] == [True, False] + [True] * len(names)
        assert psd.composite().getpixel((150, 150)) == (0x1f, 0x7a, 0x78), "the background colour layer covers the page"
        logged = [json.loads(line) for line in api.USAGE_LOG.read_text(encoding="utf-8").splitlines()]
        made = [x for x in logged if x["source"] == "ai-layers"]
        assert len(made) == 1 and made[0]["prompt"] and made[0]["layer"] == ", ".join(names[1:])
    with_openai(analysis(), run)


@with_ai_tracing
def test_ai_layers_incomplete_design_uses_the_other_model_and_a_line_design_is_traced():
    def run(fake):
        sid = new_colour_session()
        analyse(sid, "print")
        assert client.post(f"/api/sessions/{sid}/ai-layers").status_code == 200
        call = fake.images[0]["data"]
        assert len(fake.images) == 1 and call["model"] == layer_pipeline.MODEL_INCOMPLETE
        assert "background" not in call and "Machine type: Digital Print" in call["prompt"]
    with_openai(analysis(is_complete=False), run)

    def line(fake):
        sid = new_colour_session()
        analyse(sid, "cad")
        assert client.post(f"/api/sessions/{sid}/ai-layers").status_code == 200
        call = fake.images[0]["data"]
        assert len(fake.images) == 1 and "ALL the lines" in call["prompt"] and "#1a1a1a" in call["prompt"]
        assert call["background"] == "transparent", "line art with gpt-image-1-mini is drawn on transparency"
        assert [n for n, _ in ai_layers_of(sid)] == ["Background colour", "Outline"]
        flat = open_psd(client.get(f"/api/sessions/{sid}/download", params={"fmt": "ai-layers-psd"}).content).composite()
        assert flat.getpixel((5, 5)) == (255, 255, 255), "a line design has a white background colour"
    with_openai(analysis(image_type="line", is_complete=False), line)


def test_black_outlines_are_coloured_from_the_photo_one_layer_per_colour():
    import cv2
    H, W = 400, 600
    photo = np.full((H, W, 3), (31, 122, 120), np.uint8)                      # teal background
    cv2.ellipse(photo, (200, 200), (70, 170), 10, 0, 360, (225, 20, 120), -1)  # pink flower petal
    cv2.circle(photo, (450, 200), 60, (240, 190, 60), -1)                     # yellow dot
    outline = np.full((H, W, 3), 255, np.uint8)                               # the AI's black outline, a little off
    cv2.ellipse(outline, (203, 202), (70, 170), 10, 0, 360, (0, 0, 0), 3)
    cv2.circle(outline, (453, 202), 60, (0, 0, 0), 3)
    plan = {"background_color": "#1f7a78",
            "layers": [{"name": "Pink flowers", "fill_color": "#e11478"}, {"name": "Teal", "fill_color": "#1f7a78"}]}
    out = dict(layer_pipeline.colour_outlines(photo, outline, plan))
    assert "Pink flowers" in out and any("details" in n for n in out) and "Teal" not in out, list(out)
    pink = out["Pink flowers"]
    on = pink[..., 3] > 127
    assert on.any() and np.median(pink[..., :3][on], axis=0)[0] > np.median(pink[..., :3][on], axis=0)[1], \
        "the pink shape's border is pink, coloured from the photo"
    assert not on[:, 330:].any(), "the pink layer has only the pink shape's border, not the yellow dot's"


def test_outline_art_keeps_the_exact_colour_of_every_original_line():
    import cv2
    H, W = 400, 600
    photo = np.full((H, W, 3), 255, np.uint8)                                 # white paper, coloured lines (RGB)
    cv2.ellipse(photo, (220, 200), (90, 150), 0, 0, 360, (230, 130, 30), 5)   # orange petal line
    cv2.circle(photo, (220, 200), 40, (230, 80, 160), 5)                      # pink ring inside the petal
    cv2.ellipse(photo, (420, 200), (70, 120), 0, 0, 360, (150, 170, 130), 5)  # grey-green petal line, touching
    outline = np.full((H, W, 3), 255, np.uint8)                               # the AI's black lines, 2 px off
    cv2.ellipse(outline, (222, 201), (90, 150), 0, 0, 360, (0, 0, 0), 3)
    cv2.circle(outline, (222, 201), 40, (0, 0, 0), 3)
    cv2.ellipse(outline, (422, 201), (70, 120), 0, 0, 360, (0, 0, 0), 3)
    out = layer_pipeline.colour_outlines(photo, outline, {"background_color": "#ffffff", "layers": []})
    seen = np.zeros((H, W), bool)
    for name, rgba in out:
        on = rgba[..., 3] > 127
        assert not (on & seen).any(), "every line pixel is in ONE layer only"
        seen |= on
    def colour_at(x, y):
        hits = [rgba[y - 6:y + 7, x - 6:x + 7] for _, rgba in out if (rgba[y - 6:y + 7, x - 6:x + 7, 3] > 127).any()]
        assert len(hits) == 1, (x, y, len(hits))
        on = hits[0][..., 3] > 127
        return np.median(hits[0][..., :3][on], axis=0)
    for (x, y), want in [((222, 51), (230, 130, 30)), ((262, 201), (230, 80, 160)), ((422, 81), (150, 170, 130))]:
        got = colour_at(x, y)
        assert np.abs(got - want).max() <= 12, f"line at {(x, y)} should be {want}, got {got}"


@with_ai_tracing
def test_ai_layers_of_a_symmetric_design_are_drawn_whole_never_mirrored():
    def run(fake):
        sid = new_colour_session()
        plan = analyse(sid).json()["plan"]
        assert plan["is_symmetric"] is True and plan["mirror"] is False, "a repeat pattern is never cut in half"
        assert client.post(f"/api/sessions/{sid}/ai-layers").status_code == 200
        assert "LEFT HALF" not in fake.images[0]["data"]["prompt"]
        flat = open_psd(client.get(f"/api/sessions/{sid}/download", params={"fmt": "ai-layers-psd"}).content).composite()
        w, h = layer_pipeline.canvas_size(np.zeros((700, 1600, 3), np.uint8))       # the colour sample is 1600 x 700
        assert flat.size == (w, h), "the layers have the whole design's size, not a half mirrored"
    with_openai(analysis(is_symmetric=True, mirror=True), run)


@with_ai_tracing
def test_ai_layers_respect_the_token_and_the_limits():
    def run(fake):
        sid = new_colour_session()
        os.environ["API_TOKEN"] = "test-secret"
        assert analyse(sid).status_code == 401 and client.post(f"/api/sessions/{sid}/ai-layers").status_code == 401
        assert fake.chats == [] and fake.images == [], "nothing is paid without the token"
        os.environ.pop("API_TOKEN")
        analyse(sid)
        os.environ["PERFECT_MAX_PER_HOUR"] = "0"                              # the hour is full
        assert client.post(f"/api/sessions/{sid}/ai-layers").status_code == 429 and fake.images == []
        assert client.get(f"/api/sessions/{sid}/ai-layers").json()["runs"]["used"] == 0, "a refused run is not counted"
        os.environ.pop("PERFECT_MAX_PER_HOUR")
        os.environ["AI_LAYERS_MAX_RUNS_PER_SESSION"] = "1"
        assert client.post(f"/api/sessions/{sid}/ai-layers").status_code == 200
        assert len(api._perfect_times) == 1, "one hourly slot for all the layers"
        assert client.post(f"/api/sessions/{sid}/ai-layers").status_code == 429 and len(fake.images) == 1
    with_openai(analysis(), run)


@with_ai_tracing
def test_ai_layers_that_fail_cost_nothing():
    def run(fake):
        sid = new_colour_session()
        analyse(sid)
        r = client.post(f"/api/sessions/{sid}/ai-layers")
        assert r.status_code == 502 and "the image model is busy" in r.json()["detail"], r.text
        assert client.get(f"/api/sessions/{sid}/ai-layers").json()["runs"]["used"] == 0, "nothing made: the run is not counted"
        assert len(api._perfect_times) == 0, "the hourly slot is given back"
        assert client.get(f"/api/sessions/{sid}/download", params={"fmt": "ai-layers-psd"}).status_code == 404
    with_openai(analysis(), run, fail=True)


def test_colour_layers_come_from_the_photo_without_an_image_call():
    def run(fake):
        sid = new_colour_session()
        plan = analyse(sid).json()["plan"]
        assert plan["ai_picture"] is False
        os.environ["PERFECT_MAX_PER_HOUR"] = "0"                              # the paid hour is full: it does not matter
        r = client.post(f"/api/sessions/{sid}/ai-layers")
        assert r.status_code == 200, r.text
        body = r.json()
        assert fake.images == [] and api._perfect_times == type(api._perfect_times)(), "nothing was paid"
        assert body["runs"]["used"] == 1 and body["found"] > 90, body["found"]
        assert len({body["image"], body["drawing"], body["borders"]}) == 3
        names = [x["name"] for x in body["layers"]]
        assert names[0] == "Background colour" and len(set(names)) == len(names) >= 5, names
        drawn = [rgba[..., 3] > 127 for _, rgba in ai_layers_of(sid)[1:]]
        assert all(d.any() for d in drawn) and np.sum(drawn, axis=0).max() == 1, "every pixel is in ONE layer"
        psd = open_psd(client.get(f"/api/sessions/{sid}/download", params={"fmt": "ai-layers-psd"}).content)
        assert [x.name for x in psd][2:] == names
        svg = client.get(f"/api/sessions/{sid}/download", params={"fmt": "ai-layers-svg"})
        assert svg.status_code == 200 and svg.text.count("<g id=") == len(names)
    with_openai(analysis(background_color="#f3ead2"), run)

    def line(fake):
        sid = new_colour_session()
        assert analyse(sid).json()["plan"]["ai_picture"] is True
        assert client.post(f"/api/sessions/{sid}/ai-layers").status_code == 200 and len(fake.images) == 1
    with_openai(analysis(image_type="line"), line)


def test_every_hard_case_keeps_each_outline_in_its_own_colour():
    """tools/make_layer_test.py draws 12 hard cases with a known answer; tools/score_layers.py measures the layers."""
    sys.path.insert(0, str(ROOT / "tools"))
    import score_layers
    for name, (outlined, wrong) in zip(score_layers.make_layer_test.CASES, score_layers.score_now()):
        assert outlined > 80 and wrong < 12, f"{name}: {outlined:.0f}% outlined, {wrong:.0f}% in a wrong colour"


def test_a_big_shape_does_not_outline_the_shapes_inside_it():
    import region_layers
    photo = np.full((600, 600, 3), 255, np.uint8)
    photo[60:540, 60:540] = (170, 25, 40)                                     # a big red square ...
    photo[200:300, 200:300] = (40, 100, 190)                                  # ... with a blue one inside
    photo[400:460, 400:460] = 255                                             # ... and a hole
    layers, info = region_layers.colour_layers(photo, np.float32([100, 0, 0]))
    assert len(layers) == 2 and info["found"] > 95
    red, blue = layers[0][3][..., 3] > 127, layers[1][3][..., 3] > 127
    assert not red[190:310, 190:310].any() and blue[190:310, 190:310].any(), "the blue square's line is blue only"
    assert red[55:70, 300].any() and red[385:475, 430].any(), "red keeps its outer border and the border of its hole"
    assert not blue[:190].any() and not blue[310:].any()


def test_white_inside_the_design_is_a_layer_of_its_own():
    import base64
    import cv2
    import region_layers
    photo = np.full((600, 600, 3), 255, np.uint8)
    cv2.ellipse(photo, (300, 300), (220, 180), 0, 0, 360, (0, 0, 0), -1)      # a black oval on white ...
    cv2.circle(photo, (220, 240), 45, (255, 255, 255), -1)                    # ... with a white circle
    for x in range(260, 440, 30):
        cv2.circle(photo, (x, 360), 6, (255, 255, 255), -1)                   # ... and small white dots
    plan = {"image_type": "color", "mirror": False, "background_color": "#ffffff", "layers": [], "machine": "print"}
    inside = region_layers.colour_layers(photo, np.float32([100, 0, 0]))[1]["inside"] > 127
    assert inside[240, 220] and inside[360, 260:440:30].all(), "white in the black oval is kept"
    assert not inside[5, 5] and not inside[300, 100], "the open background and the black are not in it"
    made = layer_pipeline.generate_all(photo, plan)
    stack = [("Background colour", layer_pipeline.background_layer(plan, made["copy"].shape[1::-1]))] + made["layers"]
    assert stack[1][0] == "White inside the design" and layer_pipeline.fills(stack) == {0, 1}, [n for n, _ in stack]
    h, w = made["copy"].shape[:2]
    at = int(h * 240 / 600), int(w * 220 / 600)
    assert made["copy"][at][3] == 0, "the black outline picture has no fill"

    def seen(url):
        img = cv2.imdecode(np.frombuffer(base64.b64decode(url.split(",")[1]), np.uint8), cv2.IMREAD_UNCHANGED)
        return img, img[int(img.shape[0] * 240 / 600), int(img.shape[1] * 220 / 600)].tolist()
    pics = api._ai_pictures(stack, False)
    view, px = seen(pics["borders_view"])
    assert px == [255, 255, 255, 255] and view[3, 3, 3] == 0, "white is solid, the background is see-through"
    assert seen(pics["image"])[0].shape[2] == 3 and seen(pics["borders"])[0].shape[2] == 3, "what is saved has a page"
    off = api._ai_pictures(stack, False, {0})
    assert seen(off["image"])[1] == [255, 255, 255, 255] and seen(off["image"])[0][3, 3, 3] == 0
    assert seen(api._ai_pictures(stack, False, {0, 1})["image"])[1][3] == 0, "the white layer can be hidden"


def test_a_fast_upload_makes_only_the_scan_and_the_lines_when_a_file_needs_them():
    api.LINES_ON_UPLOAD = False
    try:
        with open(COLOUR_SAMPLE, "rb") as f:
            r = client.post("/api/sessions", files={"file": (COLOUR_SAMPLE.name, f, "image/jpeg")})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["previews"]["scan"].startswith("data:image/jpeg") and body["previews"]["final"] is None
        assert body["info"]["closed_boxes"] is None and body["info"]["width"] > 0
        entry = api._sessions[body["id"]]
        assert entry.sess.clean is None, "the slow line steps did not run on upload"
        assert client.get(f"/api/sessions/{body['id']}/download", params={"fmt": "png"}).status_code == 200
        assert entry.sess.clean is not None, "a download makes the lines when they are needed"
    finally:
        api.LINES_ON_UPLOAD = True


def test_refit_keeps_a_background_that_touches_the_page_edge():
    from sketchclean.layers import refit_to_lines

    labels = np.zeros((40, 40), np.int8)                      # layer 0 = the background colour everywhere ...
    labels[10:30, 10:30] = 1                                  # ... and layer 1 inside a box
    lines = np.zeros((40, 40), bool)
    lines[9:11, 9:31] = lines[29:31, 9:31] = lines[9:31, 9:11] = lines[9:31, 29:31] = True
    out = refit_to_lines(labels, lines, 2.0)
    assert out[2, 2] == 0 and out[35, 20] == 0, "the open background keeps its colour"
    assert out[20, 20] == 1, "the closed box gets its own colour"
    assert out[9, 20] in (0, 1), "the colour continues under the line"


# ----------------------------------------------------------------- runner

def test_transform_flips_mirrors_resizes_and_repeats_the_motif():
    rgba = np.zeros((10, 20, 4), np.uint8)
    rgba[:, :5] = (255, 0, 0, 255)                                    # a red stripe on the left
    T = api.TransformIn
    assert (api.transform_rgba(rgba, T(flip_h=True))[:, -5:, 0] == 255).all(), "flip: the stripe is on the right"
    m = api.transform_rgba(rgba, T(mirror_half=True))
    assert m.shape == rgba.shape and (m[:, -5:, 0] == 255).all() and (m[:, :5, 0] == 255).all(), "mirror half"
    assert (api.transform_rgba(rgba, T(flip_v=True)) == rgba).all(), "nothing changes top to bottom here"
    cm = lambda px: px * 2.54 / 100                                   # at 100 DPI
    keep = api.transform_rgba(rgba, T(width_cm=cm(40), dpi=100))
    assert keep.shape[:2] == (20, 40), "only a width keeps the shape"
    rep = api.transform_rgba(rgba, T(width_cm=cm(60), height_cm=cm(10), fill="repeat", dpi=100))
    assert rep.shape[:2] == (10, 60) and (rep[:, 20:25, 0] == 255).all() and (rep[:, 40:45, 0] == 255).all(), \
        "repeat: the motif is tiled across the new width"
    fit = api.transform_rgba(rgba, T(width_cm=cm(60), height_cm=cm(10), fill="fit", dpi=100))
    assert fit.shape[:2] == (10, 60) and fit[:, :20, 3].max() == 0, "fit: transparent around the picture"
    try:
        api.transform_rgba(rgba, T(width_cm=300, height_cm=300, dpi=1200))
        raise AssertionError("a huge size must be refused")
    except api.HTTPException as e:
        assert e.status_code == 422 and "too large" in e.detail


def test_a_missing_photo_file_is_expired_not_a_server_error():
    def run(fake):
        sid = new_colour_session()
        Path(api._sessions[sid].sess.path).unlink()                    # the uploaded file is gone
        r = analyse(sid)
        assert r.status_code == 404 and "upload it again" in r.json()["detail"], r.text
        assert fake.chats == [] and api._sessions[sid].chat_calls == 0, "nothing was counted or paid"
    with_openai(analysis(), run)


def main():
    """python tests/api_test.py [part of a name] ...   runs only the tests whose name has one of the parts."""
    parts = sys.argv[1:]
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
             and (not parts or any(p in n for p in parts))]
    failures = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  ok   {name}")
        except Exception as e:
            failures += 1
            print(f"  FAIL {name}: {e!r}")
    print("all passed" if not failures else f"{failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
