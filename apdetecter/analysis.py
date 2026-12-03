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


LOGO_FRAME_W = 480  # 標誌搜尋時，把整張畫面視為這個寬度（16:9）
LOGO_MIN_FRAC, LOGO_MAX_FRAC, LOGO_SCALES = 0.025, 0.20, 16  # 標誌寬度佔畫面寬度的範圍


def _largest_component(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    """回傳最大連通區塊的外框 (x0, y0, x1, y1)。"""
    from collections import deque

    h, w = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    best: tuple[int, tuple[int, int, int, int]] | None = None
    for sy, sx in zip(*np.nonzero(mask)):
        if seen[sy, sx]:
            continue
        q = deque([(sy, sx)])
        seen[sy, sx] = True
        n, x0, y0, x1, y1 = 0, sx, sy, sx, sy
        while q:
            y, x = q.popleft()
            n += 1
            x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    q.append((ny, nx))
        if best is None or n > best[0]:
            best = (n, (int(x0), int(y0), int(x1) + 1, int(y1) + 1))
    return best[1] if best else None


def trim_logo(img: Image.Image, threshold: int = 128, pad: int = 1) -> Image.Image | None:
    """只留下最大的那塊亮色區域（AP 標誌的白底），裁掉黑邊與旁邊的文字、時鐘。"""
    small = img
    scale = 1.0
    if img.width > 400:  # 大圖先縮小再找連通區塊，速度快很多
        scale = img.width / 400
        small = img.resize((400, max(1, int(img.height / scale))), Image.BILINEAR)
    g = np.asarray(small.convert("L"))
    box = _largest_component(g > threshold)
    if box is None:
        return None
    x0, y0, x1, y1 = (int(round(v * scale)) for v in box)
    x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
    x1, y1 = min(img.width, x1 + pad), min(img.height, y1 + pad)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    return img.crop((x0, y0, x1, y1))


def _box_sum(ii: np.ndarray, h: int, w: int) -> np.ndarray:
    return ii[h:, w:] - ii[:-h, w:] - ii[h:, :-w] + ii[:-h, :-w]


@dataclass
class LogoMatch:
    score: float       # 通過驗證的最高相關係數（沒有通過驗證＝0）
    raw: float         # 不看驗證的最高相關係數
    saturation: float  # 最佳位置的平均彩度（0～255，黑白標誌很低）
    surround: float    # 最佳位置周圍一圈的平均亮度（AP 卡是黑底，很低）


def logo_match(
    img: Image.Image,
    template: Image.Image,
    region: list[float],
    max_saturation: float = 255.0,
    max_surround: float = 255.0,
) -> LogoMatch:
    """在指定區域內用多種大小搜尋標誌。

    AP 不同版型的卡，標誌大小與位置不同，所以不假設固定尺寸。
    單看形狀，有紋理的畫面（例如地圖）偶爾會湊巧很像，所以再驗證兩件事：
    標誌本身是黑白的（彩度低）、周圍是黑底（亮度低）。
    """
    frame_h = LOGO_FRAME_W * 9 // 16
    _, _, w, h = region
    aw, ah = max(8, int(w * LOGO_FRAME_W)), max(8, int(h * frame_h))
    rgb = np.asarray(crop_region(img, region).convert("RGB").resize((aw, ah), Image.BILINEAR), dtype=np.float32)
    area = rgb.mean(axis=2)
    sat_map = rgb.max(axis=2) - rgb.min(axis=2)
    a64 = area.astype(np.float64)
    ii = np.pad(a64.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    ii2 = np.pad((a64 * a64).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    iis = np.pad(sat_map.astype(np.float64).cumsum(0).cumsum(1), ((1, 0), (1, 0)))

    tg = np.asarray(template.convert("RGB"), dtype=np.float32).mean(axis=2)
    timg = Image.fromarray(tg.astype(np.uint8))
    aspect = timg.height / max(1, timg.width)
    best = LogoMatch(0.0, -1.0, 0.0, 0.0)
    best_raw_info: tuple[float, float, float] | None = None
    for frac in np.geomspace(LOGO_MIN_FRAC, LOGO_MAX_FRAC, LOGO_SCALES):
        tw = int(round(frac * LOGO_FRAME_W))
        th = int(round(tw * aspect))
        if tw < 8 or th < 6 or tw > aw or th > ah:
            continue
        t = np.asarray(timg.resize((tw, th), Image.BILINEAR), dtype=np.float32)
        t0 = t - t.mean()
        tnorm = float(np.sqrt((t0 * t0).sum()))
        if tnorm < 1e-6:
            continue
        win = np.lib.stride_tricks.sliding_window_view(area, (th, tw))
        num = np.einsum("yxij,ij->yx", win, t0, optimize=True)
        n = th * tw
        s, s2 = _box_sum(ii, th, tw), _box_sum(ii2, th, tw)
        var = np.maximum(s2 - s * s / n, 0.0)
        # 幾乎沒有明暗變化的區塊（純黑、純色）不可能是標誌
        ncc = np.where(var / n > 25.0, num / (np.sqrt(var) * tnorm + 1e-9), -1.0)
        sat = _box_sum(iis, th, tw) / n
        # 周圍一圈：往外擴 pad 的框減掉標誌本身
        pad = max(2, tw // 4)
        ap = np.pad(a64, pad, mode="constant")  # 畫面外當黑色（標誌貼邊時周圍才不會被誤算成亮的）
        iip = np.pad(ap.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        outer = _box_sum(iip, th + 2 * pad, tw + 2 * pad)
        surround = (outer - s) / ((th + 2 * pad) * (tw + 2 * pad) - n)

        y, x = np.unravel_index(int(ncc.argmax()), ncc.shape)
        if ncc[y, x] > best.raw:
            best.raw = float(ncc[y, x])
            best_raw_info = (float(sat[y, x]), float(surround[y, x]), 0.0)
        ok = (sat <= max_saturation) & (surround <= max_surround)
        if ok.any():
            v = np.where(ok, ncc, -1.0)
            y, x = np.unravel_index(int(v.argmax()), v.shape)
            if v[y, x] > best.score:
                best.score = float(v[y, x])
                best.saturation, best.surround = float(sat[y, x]), float(surround[y, x])
    if best.score <= 0 and best_raw_info is not None:
        best.saturation, best.surround = best_raw_info[0], best_raw_info[1]
    best.score = max(best.score, 0.0)
    return best


def logo_score(img: Image.Image, template: Image.Image, region: list[float]) -> float:
    """只看形狀的相似度（不做顏色與背景驗證）。"""
    return logo_match(img, template, region).raw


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
    def __init__(self, cfg: ChecksConfig, base_dir: Path | None = None, text_detector=None):
        self.cfg = cfg
        self.text = text_detector
        if self.text is None and cfg.ocr_enabled:
            from .ocr import TextDetector

            self.text = TextDetector(cfg.ocr_pattern, cfg.ocr_region, cfg.ocr_interval_s, cfg.ocr_width,
                                     cfg.ocr_text_threshold, cfg.tesseract_cmd)
        base = base_dir or Path.cwd()
        slate_dir = Path(cfg.slate_dir)
        self.slates = load_slates(slate_dir if slate_dir.is_absolute() else base / slate_dir)
        self.logo: Image.Image | None = None
        if cfg.logo_template:
            p = Path(cfg.logo_template)
            p = p if p.is_absolute() else base / p
            if not p.is_file():
                raise FileNotFoundError(
                    f"找不到 AP 標誌參考圖 {p}（設定檔 checks.logo_template）：請在結束卡出現時用 capture logo 擷取，"
                    "或把舊資料夾的 references\\ap_logo.png 複製過來"
                )
            with Image.open(p) as img:
                full = img.convert("RGB")
            self.logo = trim_logo(full) or full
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
            m = logo_match(sample.image, self.logo, c.logo_region, c.logo_max_saturation, c.logo_max_surround_luma)
            res.metrics["logo_score"] = round(m.score, 3)
            res.metrics["logo_raw"] = round(m.raw, 3)
            res.checks["logo_present"] = m.score >= c.logo_min_score
            res.checks["logo_missing"] = not res.checks["logo_present"]
        else:
            res.checks["logo_present"] = False
            res.checks["logo_missing"] = False

        if self.text is not None:
            found, matched = self.text.detect(sample.image)
            res.checks["text"] = found
            if matched:
                res.metrics["text"] = matched
        else:
            res.checks["text"] = False

        return res
