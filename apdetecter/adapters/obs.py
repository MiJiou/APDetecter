"""OBS（obs-websocket v5，OBS 28 以後內建）。

需要在 OBS「工具 → WebSocket 伺服器設定」啟用伺服器。
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import threading
import time
import uuid
from typing import Any

import websocket

from ..analysis import Sample, decode_image
from ..config import OBSConfig
from .base import Adapter, Feed

log = logging.getLogger(__name__)

EVENT_SUB_GENERAL = (1 << 0) | (1 << 2) | (1 << 3)  # General、Scenes、Inputs（低流量）
EVENT_SUB_INPUT_VOLUME_METERS = 1 << 16


def auth_string(password: str, salt: str, challenge: str) -> str:
    secret = base64.b64encode(hashlib.sha256((password + salt).encode()).digest()).decode()
    return base64.b64encode(hashlib.sha256((secret + challenge).encode()).digest()).decode()


class OBSError(RuntimeError):
    pass


# 推流用的輸出類型（RTMP、SRT/RIST、WHIP…）；錄影、重播緩衝、虛擬攝影機不算
STREAM_OUTPUT_KINDS = {"rtmp_output", "ffmpeg_mpegts_muxer", "whip_output", "ftl_output"}  # ffmpeg_output 也可能是錄影，不算
MAIN_STREAM_OUTPUTS = {"simple_stream", "adv_stream"}  # 主串流用 StopStream 處理


def is_stream_output(name: str, kind: str) -> bool:
    return kind in STREAM_OUTPUT_KINDS and name not in MAIN_STREAM_OUTPUTS


class OBSClient:
    """極簡 obs-websocket v5 客戶端：同步 request + 背景接收音量事件。"""

    def __init__(self, host: str, port: int, password: str, timeout: float = 5.0):
        self.url = f"ws://{host}:{port}"
        self.password = password
        self.timeout = timeout
        self.ws: websocket.WebSocket | None = None
        self._send_lock = threading.Lock()
        self._pending: dict[str, tuple[threading.Event, list[Any]]] = {}
        self._reader: threading.Thread | None = None
        self.on_event = None  # callable(event_type, event_data)
        self.connected = False

    def connect(self) -> None:
        ws = websocket.create_connection(self.url, timeout=self.timeout)
        hello = json.loads(ws.recv())
        if hello.get("op") != 0:
            raise OBSError("OBS 沒有回傳 Hello")
        d = hello["d"]
        identify: dict[str, Any] = {
            "rpcVersion": 1,
            "eventSubscriptions": EVENT_SUB_GENERAL | EVENT_SUB_INPUT_VOLUME_METERS,
        }
        if d.get("authentication"):
            if not self.password:
                raise OBSError("OBS WebSocket 有設密碼，請在設定檔填 obs.password")
            a = d["authentication"]
            identify["authentication"] = auth_string(self.password, a["salt"], a["challenge"])
        ws.send(json.dumps({"op": 1, "d": identify}))
        msg = json.loads(ws.recv())
        if msg.get("op") != 2:
            raise OBSError("OBS 驗證失敗（密碼錯誤？）")
        ws.settimeout(None)
        self.ws = ws
        self.connected = True
        self._reader = threading.Thread(target=self._read_loop, name="obs-reader", daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        ws = self.ws
        try:
            while ws is not None:
                raw = ws.recv()
                if not raw:
                    break
                msg = json.loads(raw)
                op, d = msg.get("op"), msg.get("d", {})
                if op == 7:
                    slot = self._pending.get(d.get("requestId"))
                    if slot:
                        slot[1].append(d)
                        slot[0].set()
                elif op == 5 and self.on_event:
                    try:
                        self.on_event(d.get("eventType"), d.get("eventData") or {})
                    except Exception:  # noqa: BLE001
                        log.exception("處理 OBS 事件失敗")
        except Exception as exc:  # noqa: BLE001
            log.warning("OBS 連線中斷：%s", exc)
        finally:
            self.connected = False
            for ev, _ in list(self._pending.values()):
                ev.set()

    def request(self, request_type: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.connected or self.ws is None:
            raise OBSError("尚未連線到 OBS")
        rid = uuid.uuid4().hex
        ev: threading.Event = threading.Event()
        box: list[Any] = []
        self._pending[rid] = (ev, box)
        try:
            payload = {"op": 6, "d": {"requestType": request_type, "requestId": rid, "requestData": data or {}}}
            with self._send_lock:
                self.ws.send(json.dumps(payload))
            if not ev.wait(self.timeout) or not box:
                raise OBSError(f"{request_type} 沒有回應")
        finally:
            self._pending.pop(rid, None)
        resp = box[0]
        status = resp.get("requestStatus", {})
        if not status.get("result"):
            raise OBSError(f"{request_type} 失敗：{status.get('comment') or status.get('code')}")
        return resp.get("responseData") or {}

    def close(self) -> None:
        self.connected = False
        if self.ws is not None:
            try:
                self.ws.close()
            except Exception:  # noqa: BLE001
                pass
        self.ws = None


def peak_from_levels(levels: list[list[float]]) -> float:
    """inputLevelsMul：每個聲道 [magnitude, peak, input_peak]，取各聲道 peak 的最大值（0～1）。"""
    best = 0.0
    for ch in levels or []:
        if len(ch) >= 2:
            best = max(best, float(ch[1]))
    return best


class AudioWindow:
    """累積兩次取樣之間，每個來源的最大音量。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._peaks: dict[str, float] = {}
        self._seen_any: dict[str, bool] = {}  # 每個來源各自記錄「上次取樣後有沒有收到事件」

    def watch(self, name: str) -> None:
        with self._lock:
            self._seen_any.setdefault(name, False)

    def feed(self, inputs: list[dict[str, Any]]) -> None:
        with self._lock:
            for name in self._seen_any:
                self._seen_any[name] = True
            for item in inputs:
                name = item.get("inputName")
                if name in self._seen_any:
                    self._peaks[name] = max(self._peaks.get(name, 0.0), peak_from_levels(item.get("inputLevelsMul", [])))

    def take_dbfs(self, name: str, absent_is_silence: bool = True) -> float | None:
        with self._lock:
            seen_any = self._seen_any.get(name, False)
            present = name in self._peaks
            peak = self._peaks.pop(name, 0.0)
            self._seen_any[name] = False
        if not seen_any:
            return None  # 完全沒收到音量事件，無法判斷
        if not present:
            # 有收到事件但這個來源沒有聲音資料：在播時視為靜音；沒在播時 OBS 可能根本不回報，當成不知道
            return -math.inf if absent_is_silence else None
        if peak <= 0:
            return -math.inf
        return 20 * math.log10(peak)


class OBSAdapter(Adapter):
    def __init__(self, cfg: OBSConfig):
        self.cfg = cfg
        if cfg.feeds:
            self.feeds = [Feed(f["scene"], f["source"]) for f in cfg.feeds]
        else:
            self.feeds = [Feed(cfg.ap_scene, cfg.ap_source)]
        self.fallback_name = cfg.fallback_scene
        self.client: OBSClient | None = None
        self.audio = AudioWindow()
        for f in self.feeds:
            self.audio.watch(f.source)
        self._next_connect = 0.0

    def _ensure(self) -> OBSClient:
        if self.client is not None and self.client.connected:
            return self.client
        if time.monotonic() < self._next_connect:
            raise OBSError("等待重新連線 OBS")
        self._next_connect = time.monotonic() + 3.0
        if self.client is not None:
            self.client.close()
        client = OBSClient(self.cfg.host, self.cfg.port, self.cfg.password)

        def on_event(kind: str, data: dict[str, Any]) -> None:
            if kind == "InputVolumeMeters":
                self.audio.feed(data.get("inputs", []))

        client.on_event = on_event
        client.connect()
        log.info("已連線到 OBS %s", client.url)
        self.client = client
        return client

    def sample(self, source: str, on_air: bool = True) -> Sample:
        try:
            client = self._ensure()
            resp = client.request("GetSourceScreenshot", {
                "sourceName": source,
                "imageFormat": "jpg",
                "imageWidth": self.cfg.screenshot_width,
                "imageCompressionQuality": 80,
            })
            data = resp["imageData"]
            image = decode_image(base64.b64decode(data.split(",", 1)[-1]))
            return Sample(image=image, audio_dbfs=self.audio.take_dbfs(source, absent_is_silence=on_air))
        except Exception as exc:  # noqa: BLE001
            return Sample(error=f"OBS 取樣失敗：{exc}")

    def program(self) -> str | None:
        try:
            resp = self._ensure().request("GetCurrentProgramScene")
            return resp.get("sceneName") or resp.get("currentProgramSceneName")
        except Exception as exc:  # noqa: BLE001
            log.warning("讀取 OBS Program 失敗：%s", exc)
            return None

    def switch_to(self, name: str) -> None:
        self._ensure().request("SetCurrentProgramScene", {"sceneName": name})

    def list_outputs(self) -> list[dict]:
        return list(self._ensure().request("GetOutputList").get("outputs", []))

    def stop_streams(self) -> list[str]:
        client = self._ensure()
        stopped: list[str] = []
        errors: list[str] = []
        # 1. OBS 本身的「開始串流」
        try:
            if client.request("GetStreamStatus").get("outputActive"):
                client.request("StopStream")
                stopped.append("OBS 主串流")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"OBS 主串流：{exc}")
        # 2. 其他正在推流的輸出（例如「多路串流」外掛的每個目標）
        try:
            outputs = self.list_outputs()
        except Exception as exc:  # noqa: BLE001
            outputs = []
            errors.append(f"讀取輸出清單：{exc}")
        for out in outputs:
            name, kind = out.get("outputName", ""), out.get("outputKind", "")
            if not out.get("outputActive") or not is_stream_output(name, kind):
                continue
            try:
                client.request("StopOutput", {"outputName": name})
                stopped.append(name)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}：{exc}")
        if errors and not stopped:
            raise OBSError("；".join(errors))
        if errors:
            log.error("部分串流中斷失敗：%s", "；".join(errors))
        return stopped

    def close(self) -> None:
        if self.client is not None:
            self.client.close()
