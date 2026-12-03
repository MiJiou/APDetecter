"""主迴圈：取樣 → 分析 → 決策 → 切換／通知。"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

import requests

from .adapters.base import Adapter, Feed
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
    """每一輪：看 Program 正在播哪一路 AP → 只檢查那一路 → 異常就切備援，恢復就切回那一路。"""

    def __init__(
        self,
        cfg: Config,
        adapter: Adapter,
        analyzer: Analyzer | Callable[[], Analyzer],
        notifier: Notifier | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        monitor_only: bool = False,
    ):
        self.cfg = cfg
        self.adapter = adapter
        self.feeds: list[Feed] = list(adapter.feeds)
        self._by_name = {f.name: f for f in self.feeds}
        # 每一路各自一個分析器（凍結比對、讀字快取都要分開，不然切換路時會互相干擾）
        if isinstance(analyzer, Analyzer):
            self.analyzers = {f.name: analyzer for f in self.feeds}
        else:
            self.analyzers = {f.name: analyzer() for f in self.feeds}
        self.notifier = notifier or Notifier("", "")
        self.clock = clock
        self.sleep = sleep
        self.monitor_only = monitor_only
        self.current: Feed = self.feeds[0]
        self.detector = Detector(cfg.rules, cfg.behavior, self.current.name, adapter.fallback_name)
        self.last_sample: Sample | None = None
        self._idle_logged = False
        self._fallback_since: float | None = None  # 切到備援的時間（中斷串流倒數用）
        self._pending_target: str | None = None  # 剛送出切換、還在轉場中的目標
        self._grace_until = 0.0
        self._streams_stopped = False
        self.heartbeat_s = 600.0  # 每 10 分鐘在 log 寫一行「運作中」，方便確認程式還活著
        self._next_heartbeat = 0.0
        self.last_program_ok = clock()  # 最後一次讀到 Program 的時間（判斷軟體是否關掉）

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
            target = self.adapter.fallback_name if event.action == Action.TO_FALLBACK else self.current.name
            try:
                self.adapter.switch_to(target)
                self._pending_target = target
                self._grace_until = self.clock() + self.cfg.behavior.switch_grace_s + getattr(self.adapter, "transition_s", 0.0)
            except Exception as exc:  # noqa: BLE001
                msg = f"切換到「{target}」失敗：{exc}"
                log.error(msg)
                self.notifier.send(msg)
                # 切換失敗就退回原狀態，下一輪會重試
                self.detector.state = State.NORMAL if event.action == Action.TO_FALLBACK else State.FALLBACK
                return
        self.notifier.send(event.message + tag)

    def _pick_feed(self, program: str | None) -> Feed | None:
        """決定這一輪要檢查哪一路。"""
        if self.detector.state == State.FALLBACK:
            return self.current  # 已切到備援：繼續盯著原本那一路，等它恢復
        feed = self._by_name.get(program) if program is not None else None
        if feed is None and len(self.feeds) == 1 and not self.cfg.behavior.only_when_on_ap:
            feed = self.feeds[0]
        return feed

    def _read_program(self) -> str | None:
        program = self.adapter.program()
        if program is not None:
            self.last_program_ok = self.clock()
        return program

    def _monitor_tick(self) -> None:
        program = self._read_program()
        for feed in self.feeds:
            on_air = feed.name == program
            sample = self.adapter.sample(feed.source, on_air=on_air)
            analysis = self.analyzers[feed.name].analyze(sample)
            mark = "▶播出中" if on_air else "　待命　"
            log.info("%s %s｜%s %s", mark, feed.name, feed.source, format_metrics(analysis))

    def tick(self) -> list[Event]:
        if self.monitor_only:
            self._monitor_tick()
            return []

        program = self._read_program()
        if self._pending_target is not None:
            if program == self._pending_target or self.clock() >= self._grace_until:
                if program != self._pending_target:
                    log.warning("送出切換到「%s」後，Program 仍是「%s」", self._pending_target, program)
                self._pending_target = None
            else:
                # 轉場中：軟體可能還回報舊畫面，先當作已經切過去，避免誤判成導播手動切走
                program = self._pending_target
        if self.cfg.behavior.dry_run and self.detector.state == State.FALLBACK:
            # 演練模式不會真的切換，假裝 Program 已經在備援，讓狀態機照常運作
            program = self.adapter.fallback_name

        feed = self._pick_feed(program)
        if feed is None:
            # 節目不是任何一路 AP（例如導播切到別的畫面）：暫停偵測
            if not self._idle_logged:
                log.info("Program 是「%s」，不是 AP 場景，暫停偵測", program if program is not None else "未知")
                self._idle_logged = True
            self.detector.reset_timers()
            return []
        self._idle_logged = False

        if feed != self.current:
            log.info("節目切到另一路 AP：%s（檢查來源 %s）", feed.name, feed.source)
            self.current = feed
            self.detector.ap_name = feed.name
            self.detector.reset_timers()

        on_air = program == feed.name
        sample = self.adapter.sample(feed.source, on_air=on_air)
        self.last_sample = sample
        analysis = self.analyzers[feed.name].analyze(sample)
        line = f"{self.detector.state.value} {feed.name} {format_metrics(analysis)}"
        log.debug("%s", line)
        now = self.clock()
        if now >= self._next_heartbeat:
            self._next_heartbeat = now + self.heartbeat_s
            log.info("運作中：%s", line)

        events = self.detector.step(self.clock(), analysis.active(), program)
        for ev in events:
            self._handle(ev)
        self._maybe_stop_streams()
        return events

    def _maybe_stop_streams(self) -> None:
        b = self.cfg.behavior
        if self.detector.state != State.FALLBACK:
            self._fallback_since = None
            self._streams_stopped = False
            return
        if not b.stop_streams or self._streams_stopped:
            return
        now = self.clock()
        if self._fallback_since is None:
            self._fallback_since = now
            if b.stop_streams_after_s > 0:
                msg = f"已切到備援，AP 若 {b.stop_streams_after_s:g} 秒內沒恢復就會中斷所有串流"
                log.warning(msg)
                self.notifier.send(msg)
        if now - self._fallback_since < b.stop_streams_after_s:
            return
        self._streams_stopped = True
        reason = self.detector.last_reason or "AP 異常"
        if b.dry_run:
            msg = f"「{reason}」持續中，中斷所有串流（演練模式，未實際中斷）"
            log.warning(msg)
            self.notifier.send(msg)
            return
        try:
            stopped = self.adapter.stop_streams()
        except Exception as exc:  # noqa: BLE001
            self._streams_stopped = False  # 下一輪再試
            msg = f"中斷串流失敗：{exc}"
            log.error(msg)
            self.notifier.send(msg)
            return
        msg = f"「{reason}」持續中，已中斷串流：{'、'.join(stopped)}" if stopped else "要中斷串流時，沒有正在進行的串流"
        log.warning(msg)
        self.notifier.send(msg)

    def run_forever(self, should_stop: Callable[[], bool] | None = None) -> None:
        """一直執行；給了 should_stop 的話，每一輪檢查完它回傳 True 就結束。"""
        interval = self.cfg.behavior.poll_interval_s
        mode = "監看模式（只顯示數值）" if self.monitor_only else ("演練模式" if self.cfg.behavior.dry_run else "正式模式")
        feeds = "、".join(f"{f.name}（{f.source}）" for f in self.feeds)
        log.info("APDetecter 啟動：%s，控制 %s，AP=%s，備援=%s", mode, {"obs": "OBS", "vmix": "vMix"}.get(self.cfg.target, self.cfg.target), feeds, self.adapter.fallback_name)
        if not self.monitor_only:
            self.notifier.send(f"APDetecter 已啟動（{mode}，控制 {'OBS' if self.cfg.target == 'obs' else 'vMix'}）")
        try:
            while True:
                start = self.clock()
                try:
                    self.tick()
                except Exception:  # noqa: BLE001
                    log.exception("檢查時發生錯誤，下一輪繼續")
                if should_stop is not None and should_stop():
                    return
                self.sleep(max(0.0, interval - (self.clock() - start)))
        finally:
            self.adapter.close()
