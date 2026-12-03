"""target: auto —— 自動找出目前開著的是 vMix 還是 OBS，軟體關掉或換一套時自動重新偵測。

同一台機器一次只開一套軟體，所以：
  * 看得到 vMix Web API（http://127.0.0.1:8088/api 回 <vmix> XML）→ 用 vMix
  * OBS WebSocket 連接埠有在聽 → 用 OBS
  * 都沒開 → 每幾秒再找一次
"""

from __future__ import annotations

import dataclasses
import logging
import socket
import time
from typing import Callable

import requests

from .config import Config

log = logging.getLogger(__name__)

NAMES = {"vmix": "vMix", "obs": "OBS"}


def vmix_running(cfg: Config, timeout: float = 1.0) -> bool:
    try:
        r = requests.get(cfg.vmix.api_url, timeout=timeout)
        return r.ok and b"<vmix" in r.content[:200].lower()
    except Exception:  # noqa: BLE001
        return False


def obs_running(cfg: Config, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((cfg.obs.host, int(cfg.obs.port)), timeout=timeout):
            return True
    except OSError:
        return False


PROBES: dict[str, Callable[[Config], bool]] = {"vmix": vmix_running, "obs": obs_running}


def detect_target(cfg: Config) -> str | None:
    """回傳 "vmix"、"obs"，都沒開回傳 None。兩套都開著時依 auto_order 的順序。"""
    for name in cfg.auto_order:
        if PROBES[name](cfg):
            return name
    return None


def resolve(cfg: Config, target: str) -> Config:
    """複製一份設定，把 target 換成實際的軟體。"""
    return dataclasses.replace(cfg, target=target)


def resolve_once(cfg: Config) -> Config | None:
    """給 capture、outputs、stop-streams 這類一次性指令用。"""
    if cfg.target != "auto":
        return cfg
    target = detect_target(cfg)
    if target is None:
        print("找不到正在執行的 vMix 或 OBS：請先開啟其中一套（vMix 要啟用 Web Controller，OBS 要啟用 WebSocket 伺服器）")
        return None
    print(f"偵測到 {NAMES[target]}")
    return resolve(cfg, target)


class Supervisor:
    """反覆執行：偵測軟體 → 建立 Runner 監看 → 軟體關掉（讀不到 Program）一段時間 → 重新偵測。"""

    def __init__(
        self,
        cfg: Config,
        make_runner: Callable[[Config], "object"],
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        detect: Callable[[Config], str | None] = detect_target,
        notifier=None,
    ):
        self.cfg = cfg
        self.make_runner = make_runner
        self.clock = clock
        self.sleep = sleep
        self.detect = detect
        self.notifier = notifier
        self.rescan_s = 5.0  # 都沒開時，多久再找一次
        self.lost_after_s = cfg.behavior.software_lost_s  # 讀不到 Program 多久就當作軟體關掉了

    def _notify(self, msg: str) -> None:
        if self.notifier is not None:
            self.notifier.send(msg)

    def run_once(self) -> str | None:
        """找一次軟體並監看到它關掉為止。回傳這次用的軟體；都沒開回傳 None。"""
        target = self.detect(self.cfg)
        if target is None:
            return None
        log.info("偵測到 %s，開始監看", NAMES[target])
        runner = self.make_runner(resolve(self.cfg, target))
        # run_forever 結束時會自己關閉連線
        runner.run_forever(should_stop=lambda: self.clock() - runner.last_program_ok > self.lost_after_s)
        msg = f"{NAMES[target]} 已關閉或連不上（{self.lost_after_s:g} 秒讀不到 Program），重新尋找 vMix／OBS"
        log.warning(msg)
        self._notify(msg)
        return target

    def run_forever(self, max_rounds: int | None = None) -> None:
        waiting_logged = False
        rounds = 0
        while max_rounds is None or rounds < max_rounds:
            rounds += 1
            target = self.run_once()
            if target is None:
                if not waiting_logged:
                    log.info("vMix、OBS 都還沒開，每 %g 秒檢查一次", self.rescan_s)
                    waiting_logged = True
                self.sleep(self.rescan_s)
            else:
                waiting_logged = False
