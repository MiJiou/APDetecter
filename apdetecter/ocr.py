"""讀取畫面文字（Tesseract OCR），比對 AP 結束卡上的固定字樣。"""

from __future__ import annotations

import logging
import re
import time
from typing import Callable

from PIL import Image, ImageOps

from .analysis import crop_region

log = logging.getLogger(__name__)


class OCRUnavailable(RuntimeError):
    pass


def preprocess(img: Image.Image, width: int, threshold: int) -> Image.Image:
    """放大、只留白字、反相成黑字白底（Tesseract 對黑字白底最準）。"""
    g = img.convert("L")
    if g.width != width:
        g = g.resize((width, max(1, int(g.height * width / g.width))), Image.BICUBIC)
    g = g.point(lambda v: 255 if v > threshold else 0)
    return ImageOps.invert(g)


class TextDetector:
    def __init__(
        self,
        pattern: str,
        region: list[float],
        interval_s: float = 2.0,
        width: int = 1280,
        threshold: int = 110,
        tesseract_cmd: str = "",
        clock: Callable[[], float] = time.monotonic,
        reader: Callable[[Image.Image], str] | None = None,
    ):
        self.regex = re.compile(pattern, re.IGNORECASE)
        self.region = region
        self.interval_s = interval_s
        self.width = width
        self.threshold = threshold
        self.clock = clock
        self._last_t: float | None = None
        self.last_text = ""
        self.last_match = ""
        self._read = reader or self._tesseract_reader(tesseract_cmd)

    @staticmethod
    def _tesseract_reader(cmd: str) -> Callable[[Image.Image], str]:
        try:
            import pytesseract
        except ImportError as exc:
            raise OCRUnavailable("沒有安裝 pytesseract：請執行 pip install pytesseract") from exc
        if cmd:
            pytesseract.pytesseract.tesseract_cmd = cmd
        try:
            pytesseract.get_tesseract_version()
        except Exception as exc:  # noqa: BLE001
            raise OCRUnavailable(
                "找不到 Tesseract 程式：請安裝 Tesseract OCR，並在設定檔 checks.tesseract_cmd 填入 tesseract.exe 的完整路徑"
            ) from exc

        def read(img: Image.Image) -> str:
            # psm 11：零散文字（結束卡的字分散在畫面各處）
            return pytesseract.image_to_string(img, lang="eng", config="--psm 11")

        return read

    def detect(self, img: Image.Image) -> tuple[bool, str]:
        """回傳（是否找到結束卡字樣, 找到的字）。為了省 CPU，每 interval_s 秒才真的讀一次。"""
        now = self.clock()
        if self._last_t is None or now - self._last_t >= self.interval_s:
            self._last_t = now
            try:
                text = self._read(preprocess(crop_region(img, self.region), self.width, self.threshold))
            except Exception as exc:  # noqa: BLE001
                log.warning("OCR 失敗：%s", exc)
                text = ""
            self.last_text = " ".join(text.split())
            m = self.regex.search(self.last_text)
            self.last_match = m.group(0) if m else ""
        return bool(self.last_match), self.last_match
