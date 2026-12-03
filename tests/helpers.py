from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw


def solid(value: int, size=(320, 180)) -> Image.Image:
    return Image.new("RGB", size, (value, value, value))


def scene(seed: int, size=(320, 180)) -> Image.Image:
    """模擬正常的會議畫面：有內容、有細節。"""
    rng = np.random.default_rng(seed)
    arr = rng.integers(40, 220, size=(size[1] // 10, size[0] // 10, 3), dtype=np.uint8)
    img = Image.fromarray(arr).resize(size, Image.NEAREST)
    d = ImageDraw.Draw(img)
    d.rectangle([20 + seed % 30, 40, 120 + seed % 30, 150], fill=(200, 160, 120))
    return img


def bars(size=(320, 180)) -> Image.Image:
    colors = [(192, 192, 192), (192, 192, 0), (0, 192, 192), (0, 192, 0), (192, 0, 192), (192, 0, 0), (0, 0, 192)]
    img = Image.new("RGB", size)
    d = ImageDraw.Draw(img)
    w = size[0] / len(colors)
    for i, c in enumerate(colors):
        d.rectangle([int(i * w), 0, int((i + 1) * w), size[1]], fill=c)
    return img


def with_logo(img: Image.Image) -> Image.Image:
    img = img.copy()
    d = ImageDraw.Draw(img)
    W, H = img.size
    # 在右上角 logo_region 預設區域內畫一個「AP」標誌
    x0, y0 = int(0.83 * W), int(0.05 * H)
    d.rectangle([x0, y0, x0 + 36, y0 + 14], fill=(230, 20, 20))
    d.rectangle([x0 + 6, y0 + 3, x0 + 14, y0 + 11], fill=(255, 255, 255))
    d.rectangle([x0 + 20, y0 + 3, x0 + 30, y0 + 11], fill=(255, 255, 255))
    return img
