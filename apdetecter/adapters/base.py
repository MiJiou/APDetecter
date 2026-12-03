from __future__ import annotations

from abc import ABC, abstractmethod

from ..analysis import Sample


class Adapter(ABC):
    """導播軟體介面：取得 AP 輸入的畫面與音量、讀取與切換 Program。"""

    ap_name: str
    fallback_name: str

    @abstractmethod
    def sample(self) -> Sample:
        """取得一次 AP 輸入的畫面與音量。失敗時回傳帶 error 的 Sample，不要丟例外。"""

    @abstractmethod
    def program(self) -> str | None:
        """目前 Program 上的場景／輸入名稱；讀不到回傳 None。"""

    @abstractmethod
    def switch_to(self, name: str) -> None:
        """把 Program 切到指定場景／輸入。失敗時丟例外。"""

    def close(self) -> None:
        pass
