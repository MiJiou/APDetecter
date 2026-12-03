"""主迴圈：取樣 → 分析 → 決策 → 切換／通知。"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

import requests

from .adapters.base import Adapter
from .analysis import Analysis, Analyzer, Sample
from .config import Config
from .detector import Action, Detector, Event, State

log = logging.getLogger(__name__)


class Notifier:
    def __init__(self, webhook_url: str, prefix: str):
        self.url = webhook_url
        self.prefix = prefix

    def send(self, message: str) -> None:
        if not self.url:
            return
        text = f"{self.prefix} {message}"
        try:
            # 同時帶 text（Slack／Google Chat）與 content（Discord）
            requests.post(self.url, json={"text": text, "content": text}, timeout=5)
        except Exception as exc:  # noqa: BLE001
            log.warning("通知送出失敗：%s", exc)


def format_metrics(a: Analysis) -> str:
    flags = ",".join(sorted(a.active())) or "ok"
    parts = [f"{k}={v}" for k, v in a.metrics.items()]
    return f"[{flags}] " + " ".join(parts)


class Runner:
    def __init__(
        self,
        cfg: Config,
        adapter: Adapter,
        analyzer: Analyzer,
        notifier: Notifier | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        monitor_only: bool = False,
    ):
        self.cfg = cfg
        self.adapter = adapter
        self.analyzer = analyzer
        self.notifier = notifier or Notifier("", "")
        self.clock = clock
        self.sleep = sleep
        self.monitor_only = monitor_only
        self.detector = Detector(cfg.rules, cfg.behavior, adapter.ap_name, adapter.fallback_name)
        self.last_sample: Sample | None = None

    def _save_evidence(self, kind: str) -> None:
        d = self.cfg.behavior.evidence_dir
        img = self.last_sample.image if self.last_sample else None
        if not d or img is None:
            return
        try:
            Path(d).mkdir(parents=True, exist_ok=True)
            img.save(Path(d) / f"{datetime.now():%Y%m%d-%H%M%S}-{kind}.jpg", quality=85)
        except Exception as exc:  # noqa: BLE001
            log.warning("存證截圖失敗：%s", exc)

    def _handle(self, event: Event) -> None:
        dry = self.cfg.behavior.dry_run
        tag = "（演練模式，未實際切換）" if dry and event.action != Action.NONE else ""
        log.warning("%s%s", event.message, tag)
        self._save_evidence(event.kind)
        if event.action != Action.NONE and not dry:
            target = self.adapter.fallback_name if event.action == Action.TO_FALLBACK else self.adapter.ap_name
            try:
                self.adapter.switch_to(target)
            except Exception as exc:  # noqa: BLE001
                msg = f"切換到「{target}」失敗：{exc}"
                log.error(msg)
                self.notifier.send(msg)
                # 切換失敗就退回原狀態，下一輪會重試
                self.detector.state = State.NORMAL if event.action == Action.TO_FALLBACK else State.FALLBACK
                return
        self.notifier.send(event.message + tag)

    def tick(self) -> list[Event]:
        sample = self.adapter.sample()
        self.last_sample = sample
        analysis = self.analyzer.analyze(sample)
        log.info("%s %s", self.detector.state.value, format_metrics(analysis))
        if self.monitor_only:
            return []

        program = self.adapter.program()
        if self.cfg.behavior.dry_run:
            # 演練模式不會真的切換，用模擬的 Program 讓狀態機照常運作
            program = self.adapter.fallback_name if self.detector.state == State.FALLBACK else self.adapter.ap_name
        events = self.detector.step(self.clock(), analysis.active(), program)
        for ev in events:
            self._handle(ev)
        return events

    def run_forever(self) -> None:
        interval = self.cfg.behavior.poll_interval_s
        mode = "監看模式（只顯示數值）" if self.monitor_only else ("演練模式" if self.cfg.behavior.dry_run else "正式模式")
        log.info("APDetecter 啟動：%s，目標 %s，AP=%s，備援=%s", mode, self.cfg.target, self.adapter.ap_name, self.adapter.fallback_name)
        if not self.monitor_only:
            self.notifier.send(f"APDetecter 已啟動（{mode}）")
        try:
            while True:
                start = self.clock()
                try:
                    self.tick()
                except Exception:  # noqa: BLE001
                    log.exception("檢查時發生錯誤，下一輪繼續")
                self.sleep(max(0.0, interval - (self.clock() - start)))
        finally:
            self.adapter.close()
