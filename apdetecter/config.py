"""設定檔載入。所有欄位都有預設值，YAML 只需要寫要改的部分。"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass
class OBSConfig:
    host: str = "127.0.0.1"
    port: int = 4455
    password: str = ""
    # 要監看的 AP 來源名稱（DeckLink 來源本身，不是疊了 LOGO 的場景）
    ap_source: str = "AP"
    # 正常播出 AP 的場景
    ap_scene: str = "AP"
    # 多路 AP：每一路是 {scene: 場景名稱, source: DeckLink 來源名稱}。
    # 有填 feeds 時會忽略上面的 ap_source / ap_scene。程式只檢查「節目正在播的那一路」。
    feeds: list[dict[str, str]] = field(default_factory=list)
    # 異常時要切過去的備援場景
    fallback_scene: str = "備援"
    # 截圖寬度（讀字需要夠清楚，1280 是畫質與負擔的平衡點）
    screenshot_width: int = 1280


@dataclass
class VMixConfig:
    api_url: str = "http://127.0.0.1:8088/api"
    # 要監看的 AP 輸入標題（與 XML 的 title 完全一致）
    ap_input: str = "AP"
    # 正常播出時 Program 上的輸入（通常就是 AP 輸入本身）
    ap_program_input: str = ""
    # 多路 AP：每一路是 {input: 輸入標題, program_input: Program 上的輸入（可省略，預設同 input）}
    feeds: list[dict[str, str]] = field(default_factory=list)
    # 異常時要切過去的備援輸入
    fallback_input: str = "備援"
    # 切換方式：CutDirect、Cut、Fade、Merge…（vMix Shortcut Function 名稱）
    transition: str = "Fade"
    transition_duration_ms: int = 500
    # vMix 截圖暫存檔（必須是 vMix 那台電腦上的路徑；本程式需能讀到）
    snapshot_path: str = r"C:\APDetecter\ap_snapshot.jpg"
    # 請 vMix 截圖後等多久再讀檔
    snapshot_wait_ms: int = 300


@dataclass
class ChecksConfig:
    # 全黑：平均亮度（0–255）低於此值
    black_luma: float = 16.0
    # 全黑時，亮度的標準差也要低於此值（避免把「暗但有內容」的畫面當黑畫面）
    black_max_stddev: float = 8.0
    # 凍結：連續兩張畫面的平均差異（0–255）低於此值
    freeze_diff: float = 0.2
    # 靜音：音量低於此 dBFS
    silence_dbfs: float = -60.0
    # 結束卡／彩條比對：參考圖資料夾，與相似度門檻（漢明距離比例，越小越嚴格）
    slate_dir: str = "references/slates"
    slate_max_distance: float = 0.12
    # 標誌偵測（選用）：參考圖與所在區域（以畫面比例表示 x, y, w, h）
    # AP 正常畫面沒有標誌、結束卡左上角才有，所以預設規則用 logo_present（出現標誌就切）
    logo_template: str = ""
    logo_region: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.25, 0.3])  # 搜尋範圍：左上角
    logo_min_score: float = 0.6
    # 驗證：標誌本身要接近黑白（彩度 0～255），周圍要是黑底（亮度 0～255）；設 255 等於不驗證
    logo_max_saturation: float = 40.0
    logo_max_surround_luma: float = 50.0
    # 讀字（OCR，需要安裝 Tesseract）：畫面上出現 AP 結束卡的固定字樣就判定
    ocr_enabled: bool = False
    ocr_pattern: str = r"LIVE\s*CHOICE|COMING\s*UP|PLEASE\s*MONITOR|UPCOMING\s*LIVE|AP\.ORG/LIVE"
    ocr_region: list[float] = field(default_factory=lambda: [0.0, 0.0, 1.0, 1.0])
    ocr_interval_s: float = 2.0   # 每幾秒讀一次（讀一次約 0.2～0.4 秒 CPU）
    ocr_width: int = 1280         # 讀字前把畫面縮放成這個寬度
    ocr_text_threshold: int = 110 # 亮度高於此值視為白字
    tesseract_cmd: str = ""       # Windows 例：C:\Program Files\Tesseract-OCR\tesseract.exe


@dataclass
class Rule:
    name: str
    # 這些檢查「同時成立」才算這條規則成立
    all_of: list[str]
    # 持續多少秒才觸發切換
    seconds: float


def _default_rules() -> list[Rule]:
    return [
        Rule("訊號全黑", ["black"], 3),
        Rule("畫面凍結且靜音", ["frozen", "silent"], 8),
        Rule("出現結束卡／彩條", ["slate"], 2),
        Rule("出現 AP 標誌（結束卡）", ["logo_present"], 2),
        Rule("出現 AP 結束卡文字", ["text"], 2),
        Rule("畫面長時間凍結", ["frozen"], 30),
        Rule("讀不到 AP 輸入", ["source_error"], 5),
    ]


@dataclass
class BehaviorConfig:
    # 每秒檢查幾次
    poll_interval_s: float = 1.0
    # 訊號恢復正常後，要穩定多久才切回 AP
    recover_seconds: float = 10.0
    # 是否自動切回 AP（False＝只通知，由人決定）
    auto_return: bool = True
    # 只有 Program 正在播 AP 時才自動切走（避免干擾導播手動操作）
    only_when_on_ap: bool = True
    # 只有 Program 還停在備援時才自動切回（導播已手動切走就不動）
    only_return_from_fallback: bool = True
    # 演練模式：只記錄與通知，不真的切換
    dry_run: bool = False
    # 觸發時存證截圖的資料夾（留空＝不存）
    evidence_dir: str = "logs/evidence"
    # 程式送出切換後，給轉場多久的緩衝（秒，另加 vMix 的轉場時間）。
    # 這段時間內 Program 還沒變過去不算「導播手動切走」（vMix 轉場結束前會回報舊畫面）。
    switch_grace_s: float = 3.0
    # 切到備援後自動中斷所有串流（OBS 主串流＋多路串流外掛等；不含錄影）
    stop_streams: bool = False
    # 切到備援後，AP 持續沒恢復多少秒才中斷串流（0＝切換後立刻中斷）。
    # 這段時間內 AP 恢復就會切回、不中斷，避免短暫斷訊就把直播停掉。
    stop_streams_after_s: float = 30.0
    # target: auto 時，連續幾秒讀不到 Program 就當作軟體關掉了，重新尋找 vMix／OBS
    software_lost_s: float = 15.0


@dataclass
class NotifyConfig:
    # 通用 webhook（Slack／Google Chat／Discord 等），留空＝不通知
    webhook_url: str = ""
    # 訊息前綴，例如「[導播機A]」
    prefix: str = "[APDetecter]"


@dataclass
class Config:
    # "obs"、"vmix"，或 "auto"＝自動找出目前開著的是哪一套
    target: str = "obs"
    # auto 時兩套都開著的話，優先用哪一套
    auto_order: list[str] = field(default_factory=lambda: ["vmix", "obs"])
    obs: OBSConfig = field(default_factory=OBSConfig)
    vmix: VMixConfig = field(default_factory=VMixConfig)
    checks: ChecksConfig = field(default_factory=ChecksConfig)
    rules: list[Rule] = field(default_factory=_default_rules)
    behavior: BehaviorConfig = field(default_factory=BehaviorConfig)
    notify: NotifyConfig = field(default_factory=NotifyConfig)


KNOWN_CHECKS = {"black", "frozen", "silent", "slate", "logo_present", "logo_missing", "text", "source_error"}


def _build(cls: type, data: dict[str, Any] | None, path: str) -> Any:
    data = data or {}
    if not isinstance(data, dict):
        raise ValueError(f"設定 {path} 應該是一個區塊（key: value）")
    known = {f.name: f for f in fields(cls)}
    unknown = set(data) - set(known)
    if unknown:
        raise ValueError(f"設定 {path} 有不認得的欄位：{', '.join(sorted(unknown))}")
    kwargs = {}
    for name, value in data.items():
        f = known[name]
        default = f.default_factory() if callable(f.default_factory) else f.default  # type: ignore[misc]
        if is_dataclass(default):
            kwargs[name] = _build(type(default), value, f"{path}.{name}")
        else:
            kwargs[name] = value
    return cls(**kwargs)


def load_config(path: str | Path | None) -> Config:
    raw: dict[str, Any] = {}
    if path:
        with open(path, encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
    rules_raw = raw.pop("rules", None)
    cfg: Config = _build(Config, raw, "config")
    if rules_raw is not None:
        cfg.rules = [Rule(name=r["name"], all_of=list(r["all_of"]), seconds=float(r["seconds"])) for r in rules_raw]
    validate(cfg)
    return cfg


def validate(cfg: Config) -> None:
    if cfg.target not in ("obs", "vmix", "auto"):
        raise ValueError("target 只能是 obs、vmix 或 auto")
    if not cfg.auto_order or set(cfg.auto_order) - {"obs", "vmix"}:
        raise ValueError("auto_order 只能列 vmix、obs，例如 [vmix, obs]")
    if cfg.behavior.software_lost_s <= 0:
        raise ValueError("behavior.software_lost_s 必須大於 0")
    for rule in cfg.rules:
        bad = set(rule.all_of) - KNOWN_CHECKS
        if bad:
            raise ValueError(f"規則「{rule.name}」用了不存在的檢查：{', '.join(sorted(bad))}")
        if not rule.all_of:
            raise ValueError(f"規則「{rule.name}」至少要有一個檢查")
        if rule.seconds < 0:
            raise ValueError(f"規則「{rule.name}」的秒數不能是負的")
    if cfg.behavior.stop_streams_after_s < 0:
        raise ValueError("behavior.stop_streams_after_s 不能是負的")
    if cfg.behavior.poll_interval_s <= 0:
        raise ValueError("behavior.poll_interval_s 必須大於 0")
    for i, f in enumerate(cfg.obs.feeds):
        if not isinstance(f, dict) or not f.get("scene") or not f.get("source"):
            raise ValueError(f"obs.feeds 第 {i + 1} 路要有 scene 和 source，例如 {{ scene: \"場景\", source: \"Blackmagic 裝置\" }}")
    for i, f in enumerate(cfg.vmix.feeds):
        if not isinstance(f, dict) or not f.get("input"):
            raise ValueError(f"vmix.feeds 第 {i + 1} 路要有 input")
    if len(cfg.checks.ocr_region) != 4:
        raise ValueError("checks.ocr_region 必須是 [x, y, w, h] 四個數字")
    if cfg.checks.ocr_enabled:
        import re

        try:
            re.compile(cfg.checks.ocr_pattern)
        except re.error as exc:
            raise ValueError(f"checks.ocr_pattern 不是正確的正規表示式：{exc}") from exc
    if len(cfg.checks.logo_region) != 4:
        raise ValueError("checks.logo_region 必須是 [x, y, w, h] 四個數字")
