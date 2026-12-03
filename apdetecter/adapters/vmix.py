"""vMix（HTTP Web API，預設 http://127.0.0.1:8088/api）。

需要在 vMix「Settings → Web Controller」啟用。
"""

from __future__ import annotations

import logging
import math
import os
import time
import xml.etree.ElementTree as ET

import requests

from ..analysis import Sample, amplitude_to_dbfs, decode_image
from ..config import VMixConfig
from .base import Adapter, Feed

log = logging.getLogger(__name__)


class VMixError(RuntimeError):
    pass


def parse_state(xml_text: str | bytes, input_title: str) -> tuple[str | None, float | None, bool]:
    """回傳（Program 輸入標題, AP 音量 dBFS, 是否找到 AP 輸入）。"""
    root = ET.fromstring(xml_text)
    by_number: dict[str, str] = {}
    ap = None
    for inp in root.iter("input"):
        title = inp.get("title", "")
        by_number[inp.get("number", "")] = title
        if title == input_title:
            ap = inp
    active = root.findtext("active")
    program = by_number.get(active.strip()) if active else None
    if ap is None:
        return program, None, False
    meters = []
    for key in ("meterF1", "meterF2"):
        v = ap.get(key)
        if v is not None:
            try:
                meters.append(float(v))
            except ValueError:
                pass
    dbfs = amplitude_to_dbfs(max(meters)) if meters else None
    return program, dbfs, True


def parse_streaming(xml_text: str | bytes) -> dict[str, bool]:
    """解析 <streaming>：新版帶 channel1/2/3 屬性，舊版只有 True/False。"""
    root = ET.fromstring(xml_text)
    node = root.find("streaming")
    if node is None:
        return {}
    channels = {k: v for k, v in node.attrib.items() if k.lower().startswith("channel")}
    if channels:
        return {f"串流 {k[7:]}": v.strip().lower() == "true" for k, v in sorted(channels.items())}
    return {"串流": (node.text or "").strip().lower() == "true"}


class VMixAdapter(Adapter):
    def __init__(self, cfg: VMixConfig, session: requests.Session | None = None):
        self.cfg = cfg
        if cfg.feeds:
            self.feeds = [Feed(f.get("program_input") or f["input"], f["input"]) for f in cfg.feeds]
        else:
            self.feeds = [Feed(cfg.ap_program_input or cfg.ap_input, cfg.ap_input)]
        self.fallback_name = cfg.fallback_input
        cut = cfg.transition.lower() in ("cut", "cutdirect")
        self.transition_s = 0.0 if cut else cfg.transition_duration_ms / 1000
        self.http = session or requests.Session()
        self._program: str | None = None

    def _get(self, params: dict[str, str] | None = None) -> bytes:
        r = self.http.get(self.cfg.api_url, params=params, timeout=3)
        r.raise_for_status()
        # 用原始位元組交給 XML 解析器（UTF-8），避免 requests 猜錯編碼讓中文輸入名稱變亂碼
        return r.content

    def _snapshot(self, source: str) -> bytes:
        path = self.cfg.snapshot_path
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)  # vMix 不會自己建資料夾
        requested = time.time()
        self._get({"Function": "SnapshotInput", "Input": source, "Value": path})
        deadline = requested + max(1.0, self.cfg.snapshot_wait_ms / 1000 * 4)
        time.sleep(self.cfg.snapshot_wait_ms / 1000)
        last_err: Exception | None = None
        while True:
            try:
                # 容許 1 秒誤差（檔案系統時間精度）
                if os.path.getmtime(path) >= requested - 1.0:
                    with open(path, "rb") as fh:
                        data = fh.read()
                    decode_image(data)  # 確認不是寫到一半的檔案
                    return data
                last_err = VMixError("vMix 截圖沒有更新")
            except Exception as exc:  # noqa: BLE001
                last_err = exc
            if time.time() > deadline:
                raise VMixError(f"讀取 vMix 截圖失敗：{last_err}")
            time.sleep(0.1)

    def sample(self, source: str, on_air: bool = True) -> Sample:
        try:
            program, dbfs, found = parse_state(self._get(), source)
            self._program = program
        except Exception as exc:  # noqa: BLE001
            self._program = None
            return Sample(error=f"vMix API 讀取失敗：{exc}")
        if not found:
            return Sample(error=f"vMix 找不到輸入「{source}」")
        try:
            image = decode_image(self._snapshot(source))
        except Exception as exc:  # noqa: BLE001
            return Sample(audio_dbfs=dbfs, error=str(exc))
        return Sample(image=image, audio_dbfs=dbfs if dbfs is not None else -math.inf)

    def program(self) -> str | None:
        try:
            program, _, _ = parse_state(self._get(), "")
            self._program = program
        except Exception as exc:  # noqa: BLE001
            log.warning("讀取 vMix Program 失敗：%s", exc)
            self._program = None
        return self._program

    def streaming_status(self) -> dict[str, bool]:
        """各串流通道是否在推流，例如 {"串流 1": True, "串流 2": False}。"""
        return parse_streaming(self._get())

    def list_outputs(self) -> list[dict]:
        return [{"outputName": k, "outputKind": "vmix_stream", "outputActive": v} for k, v in self.streaming_status().items()]

    def stop_streams(self) -> list[str]:
        # 不帶參數的 StopStreaming 會停止所有串流通道
        self._get({"Function": "StopStreaming"})
        return ["vMix 全部串流"]

    def switch_to(self, name: str) -> None:
        params = {"Function": self.cfg.transition, "Input": name}
        if self.cfg.transition.lower() not in ("cut", "cutdirect"):
            params["Duration"] = str(self.cfg.transition_duration_ms)
        self._get(params)
        self._program = name
