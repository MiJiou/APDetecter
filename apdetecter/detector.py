"""決策狀態機：根據每次的分析結果決定要不要切換。

切出去要快（規則各自設定秒數），切回來要慢（recover_seconds），
避免 AP 訊號不穩時畫面來回跳。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .config import BehaviorConfig, Rule


class State(str, Enum):
    NORMAL = "NORMAL"      # 正常播 AP（或不在 AP 上，但沒有異常）
    FALLBACK = "FALLBACK"  # 已切到備援


class Action(str, Enum):
    NONE = "none"
    TO_FALLBACK = "to_fallback"
    TO_AP = "to_ap"


@dataclass
class Event:
    kind: str
    message: str
    action: Action = Action.NONE


@dataclass
class Detector:
    rules: list[Rule]
    behavior: BehaviorConfig
    ap_name: str
    fallback_name: str
    state: State = State.NORMAL
    _since: dict[str, float] = field(default_factory=dict)
    _healthy_since: float | None = None
    _notified_off_ap: bool = False
    _notified_waiting: bool = False
    last_reason: str = ""

    def _update_rules(self, now: float, active: set[str]) -> tuple[Rule | None, bool]:
        """回傳（已達秒數的規則, 是否有任何規則正在成立）。"""
        fired: Rule | None = None
        any_active = False
        for rule in self.rules:
            if set(rule.all_of) <= active:
                any_active = True
                start = self._since.setdefault(rule.name, now)
                if fired is None and now - start >= rule.seconds:
                    fired = rule
            else:
                self._since.pop(rule.name, None)
        return fired, any_active

    def reset_timers(self) -> None:
        self._since.clear()
        self._healthy_since = None

    def step(self, now: float, active: set[str], program: str | None) -> list[Event]:
        events: list[Event] = []
        fired, any_active = self._update_rules(now, active)

        if self.state == State.NORMAL:
            self._healthy_since = None
            self._notified_waiting = False
            if fired is None:
                if not any_active:
                    self._notified_off_ap = False
                return events
            on_ap = program == self.ap_name
            if self.behavior.only_when_on_ap and not on_ap:
                if not self._notified_off_ap:
                    self._notified_off_ap = True
                    where = program if program is not None else "未知"
                    events.append(Event("fault_off_air", f"偵測到「{fired.name}」，但 Program 目前是「{where}」不是 AP，不自動切換"))
                return events
            self.state = State.FALLBACK
            self.last_reason = fired.name
            events.append(Event("switch_fallback", f"「{self.ap_name}」偵測到「{fired.name}」，切換到備援「{self.fallback_name}」", Action.TO_FALLBACK))
            return events

        # FALLBACK
        if self.behavior.only_return_from_fallback and program is not None and program != self.fallback_name:
            # 導播已經手動切走，交還控制權，計時重新開始
            self.state = State.NORMAL
            self.reset_timers()
            events.append(Event("manual_override", f"Program 已被手動切到「{program}」，停止自動接管"))
            return events

        if any_active:
            self._healthy_since = None
            return events

        if self._healthy_since is None:
            self._healthy_since = now
        if now - self._healthy_since < self.behavior.recover_seconds:
            return events

        if not self.behavior.auto_return:
            if not self._notified_waiting:
                self._notified_waiting = True
                events.append(Event("recovered_waiting", "AP 訊號已恢復穩定，請手動切回（auto_return 已關閉）"))
            return events

        if self.behavior.only_return_from_fallback and program is None:
            return events  # 讀不到 Program，先不動，下次再試

        self.state = State.NORMAL
        self.reset_timers()
        events.append(Event("switch_ap", f"AP 訊號已恢復穩定 {self.behavior.recover_seconds:g} 秒，切回「{self.ap_name}」", Action.TO_AP))
        return events
