"""畫面與聲音分析（純函式，不依賴 vMix / OBS，方便測試）。"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from .config import ChecksConfig

ANALYSIS_SIZE = (160, 90)  # 統一縮小後再分析，速度快、也能濾掉雜訊


def decode_image(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img.load()
    return img.convert("RGB")


def to_gray(img: Image.Image, size: tuple[int, int] = ANALYSIS_SIZE) -> np.ndarray:
    return np.asarray(img.convert("L").resize(size, Image.BILINEAR), dtype=np.float32)


def luma_stats(gray: np.ndarray) -> tuple[float, float]:
    return float(gray.mean()), float(gray.std())


def frame_diff(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(a - b).mean())


def dhash(img: Image.Image, size: int = 16) -> np.ndarray:
    """差異雜湊：對亮度、輕微縮放、壓縮不敏感，適合比對固定的結束卡／彩條。"""
    g = np.asarray(img.convert("L").resize((size + 1, size), Image.BILINEAR), dtype=np.float32)
    return (g[:, 1:] > g[:, :-1]).flatten()


def hash_distance(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.count_nonzero(a != b)) / a.size


def amplitude_to_dbfs(amp: float) -> float:
    if amp <= 0:
        return -math.inf
    return 20.0 * math.log10(amp)


def crop_region(img: Image.Image, region: list[float]) -> Image.Image:
    x, y, w, h = region
    W, H = img.size
    box = (int(x * W), int(y * H), int(round((x + w) * W)), int(round((y + h) * H)))
    return img.crop(box)


def _ncc(a: np.ndarray, b: np.ndarray) -> float:
    a = a - a.mean()
    b = b - b.mean()
    denom = math.sqrt(float((a * a).sum()) * float((b * b).sum()))
    if denom < 1e-6:
        return 0.0
    return float((a * b).sum()) / denom


def logo_score(img: Image.Image, template: Image.Image, region: list[float], shift: int = 3) -> float:
    """在指定區域內找標誌，回傳最高的正規化相關係數（-1～1，越接近 1 越像）。

    參考圖本身就是從同一區域截下來的，所以只需要在 ±shift 像素內微調位置。
    """
    tw, th = 96, max(8, int(96 * template.height / max(1, template.width)))
    t = np.asarray(template.convert("L").resize((tw, th), Image.BILINEAR), dtype=np.float32)
    area = crop_region(img, region).convert("L").resize((tw + 2 * shift, th + 2 * shift), Image.BILINEAR)
    a = np.asarray(area, dtype=np.float32)
    best = -1.0
    for dy in range(0, 2 * shift + 1):
        for dx in range(0, 2 * shift + 1):
            best = max(best, _ncc(a[dy:dy + th, dx:dx + tw], t))
    return best


@dataclass
class Reference:
    name: str
    hash: np.ndarray


def load_slates(directory: str | Path) -> list[Reference]:
    refs: list[Reference] = []
    d = Path(directory)
    if not d.is_dir():
        return refs
    for p in sorted(d.iterdir()):
        if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp"):
            with Image.open(p) as img:
                refs.append(Reference(p.name, dhash(img.convert("RGB"))))
    return refs


@dataclass
class Sample:
    """一次取樣的結果。"""

    image: Image.Image | None = None
    audio_dbfs: float | None = None  # None＝這次取不到音量
    error: str | None = None


@dataclass
class Analysis:
    checks: dict[str, bool] = field(default_factory=dict)
    metrics: dict[str, float | str] = field(default_factory=dict)

    def active(self) -> set[str]:
        return {k for k, v in self.checks.items() if v}


class Analyzer:
    def __init__(self, cfg: ChecksConfig, base_dir: Path | None = None):
        self.cfg = cfg
        base = base_dir or Path.cwd()
        slate_dir = Path(cfg.slate_dir)
        self.slates = load_slates(slate_dir if slate_dir.is_absolute() else base / slate_dir)
        self.logo: Image.Image | None = None
        if cfg.logo_template:
            p = Path(cfg.logo_template)
            p = p if p.is_absolute() else base / p
            with Image.open(p) as img:
                self.logo = img.convert("RGB")
        self._prev: np.ndarray | None = None

    def analyze(self, sample: Sample) -> Analysis:
        res = Analysis()
        c = self.cfg

        if sample.error or sample.image is None:
            res.checks["source_error"] = True
            res.metrics["error"] = sample.error or "沒有畫面"
            self._prev = None
            # 讀不到畫面時，其他畫面檢查一律視為「不知道」（False），只靠 source_error 規則
            if sample.audio_dbfs is not None:
                res.checks["silent"] = sample.audio_dbfs <= c.silence_dbfs
            return res

        res.checks["source_error"] = False
        gray = to_gray(sample.image)
        mean, std = luma_stats(gray)
        res.metrics["luma"] = round(mean, 1)
        res.metrics["luma_std"] = round(std, 1)
        res.checks["black"] = mean <= c.black_luma and std <= c.black_max_stddev

        if self._prev is not None:
            diff = frame_diff(gray, self._prev)
            res.metrics["diff"] = round(diff, 3)
            res.checks["frozen"] = diff <= c.freeze_diff
        else:
            res.checks["frozen"] = False
        self._prev = gray

        if sample.audio_dbfs is not None:
            res.metrics["audio_dbfs"] = round(sample.audio_dbfs, 1) if math.isfinite(sample.audio_dbfs) else "-inf"
            res.checks["silent"] = sample.audio_dbfs <= c.silence_dbfs
        else:
            res.checks["silent"] = False

        if self.slates:
            h = dhash(sample.image)
            best = min(self.slates, key=lambda r: hash_distance(h, r.hash))
            dist = hash_distance(h, best.hash)
            res.metrics["slate_dist"] = round(dist, 3)
            res.metrics["slate_ref"] = best.name
            # 全黑畫面的雜湊不穩定，交給 black 檢查處理
            res.checks["slate"] = dist <= c.slate_max_distance and not res.checks["black"]
        else:
            res.checks["slate"] = False

        if self.logo is not None:
            score = logo_score(sample.image, self.logo, c.logo_region)
            res.metrics["logo_score"] = round(score, 3)
            res.checks["logo_present"] = score >= c.logo_min_score
            res.checks["logo_missing"] = not res.checks["logo_present"]
        else:
            res.checks["logo_present"] = False
            res.checks["logo_missing"] = False

        return res
