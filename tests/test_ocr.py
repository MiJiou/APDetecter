import shutil

import pytest
from PIL import Image, ImageDraw, ImageFont

from apdetecter.analysis import Analyzer, Sample
from apdetecter.config import ChecksConfig
from apdetecter.ocr import TextDetector

from .helpers import scene

PATTERN = ChecksConfig().ocr_pattern


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_pattern_tolerates_ocr_variants():
    td = TextDetector(PATTERN, [0, 0, 1, 1], reader=lambda img: "")
    for text in ("LIVE CHOICE 2", "Live Choice", "LIVECHOICE", "Coming Up: CHINA", "PLEASE MONITOR WEBSITE",
                 "FOR DETAILS OF UPCOMING LIVE EVENTS", "newsroom.ap.org/live"):
        assert td.regex.search(text), text
    for text in ("Strait of Hormuz", "LIVE", "Senate hearing", "CHOICE"):
        assert not td.regex.search(text), text


def test_reads_only_every_interval():
    calls = []
    clock = FakeClock()
    texts = iter(["LIVE CHOICE 1", "nothing"])
    td = TextDetector(PATTERN, [0, 0, 1, 1], interval_s=2, clock=clock, reader=lambda img: calls.append(1) or next(texts))
    img = Image.new("RGB", (320, 180))
    assert td.detect(img) == (True, "LIVE CHOICE")
    clock.t = 1
    assert td.detect(img) == (True, "LIVE CHOICE")  # 沿用上次結果
    assert len(calls) == 1
    clock.t = 2
    assert td.detect(img) == (False, "")
    assert len(calls) == 2


def test_reader_error_counts_as_no_text():
    def boom(img):
        raise RuntimeError("tesseract crashed")

    td = TextDetector(PATTERN, [0, 0, 1, 1], reader=boom)
    assert td.detect(Image.new("RGB", (64, 36))) == (False, "")


def test_analyzer_text_check(tmp_path):
    td = TextDetector(PATTERN, [0, 0, 1, 1], interval_s=0, reader=lambda img: "Coming Up: US BRIEFING")
    a = Analyzer(ChecksConfig(slate_dir=str(tmp_path)), text_detector=td)
    r = a.analyze(Sample(image=scene(1), audio_dbfs=-30))
    assert r.checks["text"] and r.metrics["text"] == "Coming Up"


def make_slate(lines, size=(1920, 1080)):
    img = Image.new("RGB", size, (0, 0, 0))
    d = ImageDraw.Draw(img)
    for text, (x, y), px in lines:
        d.text((x, y), text, fill=(255, 255, 255), font=ImageFont.load_default(size=px))
    return img


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="沒有安裝 Tesseract")
def test_real_tesseract_reads_ap_slate():
    td = TextDetector(PATTERN, [0, 0, 1, 1], interval_s=0)
    slate = make_slate([
        ("05:20 GMT", (1650, 60), 28),
        ("Coming Up: CHINA: COMMERCE BRIEFING", (90, 560), 48),
        ("LIVE CHOICE 2", (90, 950), 36),
        ("apvideohub.ap.org/live", (1500, 950), 28),
    ])
    found, matched = td.detect(slate)
    assert found, td.last_text
    td2 = TextDetector(PATTERN, [0, 0, 1, 1], interval_s=0)
    assert not td2.detect(scene(3, size=(1920, 1080)))[0], td2.last_text
