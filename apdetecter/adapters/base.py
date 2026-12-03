from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from ..analysis import Sample


@dataclass(frozen=True)
class Feed:
    """一路 AP：name＝播出時 Program 上的場景／輸入名稱，source＝要檢查的 AP 來源／輸入。"""

    name: str
    source: str


class Adapter(ABC):
    """導播軟體介面：取得 AP 輸入的畫面與音量、讀取與切換 Program。"""

    feeds: list[Feed]
    fallback_name: str
    transition_s: float = 0.0  # 切換時的轉場時間（秒）

    @abstractmethod
    def sample(self, source: str, on_air: bool = True) -> Sample:
        """取得一次指定 AP 來源的畫面與音量。失敗時回傳帶 error 的 Sample，不要丟例外。

        on_air＝這一路目前是否在 Program 上（沒在播時，有些軟體不回報音量，要當成「不知道」）。
        """

    @abstractmethod
    def program(self) -> str | None:
        """目前 Program 上的場景／輸入名稱；讀不到回傳 None。"""

    @abstractmethod
    def switch_to(self, name: str) -> None:
        """把 Program 切到指定場景／輸入。失敗時丟例外。"""

    @abstractmethod
    def stop_streams(self) -> list[str]:
        """中斷所有串流（不含錄影），回傳被中斷的串流名稱。失敗時丟例外。"""

    def list_outputs(self) -> list[dict]:
        """列出所有輸出（診斷用）。"""
        return []

    def close(self) -> None:
        pass
