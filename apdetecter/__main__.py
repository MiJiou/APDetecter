"""命令列入口。

  python -m apdetecter run -c config.yaml          正式執行
  python -m apdetecter run -c config.yaml --dry-run  演練（只記錄不切換）
  python -m apdetecter monitor -c config.yaml      只顯示即時數值，用來校正門檻
  python -m apdetecter capture -c config.yaml slate 結束卡1.png
  python -m apdetecter capture -c config.yaml logo  ap_logo.png   （結束卡出現時執行）
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import sys
from datetime import datetime
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from .adapters import make_adapter
from .analysis import Analyzer, crop_region, trim_logo
from .config import load_config
from .runner import Notifier, Runner
from .supervisor import Supervisor, resolve_once


log = logging.getLogger("apdetecter")


def setup_logging(log_dir: str | None, verbose: bool, console_level: int | None = None) -> None:
    """verbose：每秒的檢查數值也記錄（DEBUG）。沒有視窗（pythonw）時只寫檔案。"""
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    # 第三方套件（網路連線、Tesseract、WebSocket、圖片）的內部訊息對使用者沒用，只顯示警告以上
    for noisy in ("urllib3", "requests", "pytesseract", "websocket", "PIL"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    if sys.stdout is not None:  # pythonw 沒有視窗，sys.stdout 是 None
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        sh.setLevel(console_level if console_level is not None else (logging.DEBUG if verbose else logging.INFO))
        root.addHandler(sh)
    if log_dir:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        fh = TimedRotatingFileHandler(Path(log_dir) / "apdetecter.log", when="midnight", backupCount=30, encoding="utf-8")
        fh.setFormatter(fmt)
        fh.setLevel(logging.DEBUG if verbose else logging.INFO)
        root.addHandler(fh)


class AlreadyRunning(RuntimeError):
    pass


def acquire_lock(path: Path):
    """同一份設定檔只能有一個程式在切換場景，避免兩個程式搶著切。程式結束時自動解鎖。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a+")
    try:
        if sys.platform == "win32":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        fh.close()
        raise AlreadyRunning(f"已經有一個 APDetecter 在使用 {path.stem.replace('apdetecter-', '')} 執行中（請先用 stop.bat 停止）") from exc
    return fh


def cmd_capture(args: argparse.Namespace) -> int:
    cfg = resolve_once(load_config(args.config))
    if cfg is None:
        return 1
    adapter = make_adapter(cfg)
    try:
        feed = None
        if args.source:
            feed = next((f for f in adapter.feeds if args.source in (f.source, f.name)), None)
            if feed is None:
                print(f"設定檔裡沒有「{args.source}」這一路，可用的有：" + "、".join(f.source for f in adapter.feeds))
                return 1
        else:
            program = adapter.program()
            feed = next((f for f in adapter.feeds if f.name == program), adapter.feeds[0])
        print(f"從「{feed.source}」擷取畫面")
        sample = adapter.sample(feed.source)
    finally:
        adapter.close()
    if sample.image is None:
        print(f"取不到畫面：{sample.error}")
        return 1
    if args.kind == "slate":
        out = Path(args.output) if args.output else Path(cfg.checks.slate_dir) / f"slate-{datetime.now():%Y%m%d-%H%M%S}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        sample.image.save(out)
        print(f"已存結束卡參考圖：{out}")
    else:
        out = Path(args.output or "references/ap_logo.png")
        out.parent.mkdir(parents=True, exist_ok=True)
        logo = trim_logo(crop_region(sample.image, cfg.checks.logo_region))
        if logo is None:
            print("左上角找不到標誌（整塊都是黑的），請在結束卡出現時再試，或調整 checks.logo_region")
            return 1
        logo.save(out)
        print(f"已存 AP 標誌參考圖：{out}（區域 {cfg.checks.logo_region}）")
        print(f"請在設定檔填 checks.logo_template: {out.as_posix()}")
    return 0


def cmd_outputs(args: argparse.Namespace) -> int:
    cfg = resolve_once(load_config(args.config))
    if cfg is None:
        return 1
    if cfg.target != "obs":
        adapter = make_adapter(cfg)
        try:
            for name, on in adapter.streaming_status().items():
                print(f"{name}：{'推流中' if on else '未推流'}（中斷時會一起停）")
        except Exception as exc:  # noqa: BLE001
            print(f"讀取失敗：{exc}")
            return 1
        finally:
            adapter.close()
        return 0
    from .adapters.obs import MAIN_STREAM_OUTPUTS, is_stream_output

    adapter = make_adapter(cfg)
    try:
        outputs = adapter.list_outputs()
    except Exception as exc:  # noqa: BLE001
        print(f"讀取失敗：{exc}")
        return 1
    finally:
        adapter.close()
    print(f"{'名稱':<28}{'類型':<24}{'進行中':<8}會不會被中斷")
    for o in outputs:
        name, kind = o.get("outputName", ""), o.get("outputKind", "")
        stop = "會（主串流）" if name in MAIN_STREAM_OUTPUTS else ("會" if is_stream_output(name, kind) else "不會")
        print(f"{name:<28}{kind:<24}{'是' if o.get('outputActive') else '否':<8}{stop}")
    return 0


def _print_active_streams(adapter) -> list[str]:
    from .adapters.obs import MAIN_STREAM_OUTPUTS, is_stream_output

    names = []
    for o in adapter.list_outputs():
        name, kind = o.get("outputName", ""), o.get("outputKind", "")
        if o.get("outputActive") and (kind == "vmix_stream" or name in MAIN_STREAM_OUTPUTS or is_stream_output(name, kind)):
            names.append(name)
    print("  正在推流：" + ("、".join(names) if names else "（沒有）"))
    return names


def cmd_stop_streams(args: argparse.Namespace) -> int:
    import time

    cfg = resolve_once(load_config(args.config))
    if cfg is None:
        return 1
    adapter = make_adapter(cfg)
    try:
        print("中斷前：")
        if not _print_active_streams(adapter):
            print("目前沒有正在推流的串流，請先開始一個測試串流再執行。")
            return 1
        print("  （錄影、虛擬攝影機不會被停）" if cfg.target == "obs" else "  （vMix 會停止所有串流通道；錄影、外部輸出不會停）")
        if not args.yes:
            ans = input("⚠️ 確定要中斷上面這些串流嗎？串流停掉就接不回來。輸入 yes 確認：").strip().lower()
            if ans != "yes":
                print("已取消，沒有中斷任何串流。")
                return 1
        stopped = adapter.stop_streams()
        print("已送出中斷：" + ("、".join(stopped) if stopped else "（沒有）"))
        time.sleep(2)
        print("中斷後（2 秒後檢查）：")
        remaining = _print_active_streams(adapter)
        if remaining:
            print("⚠️ 上面這些還在推流，程式停不掉，請截圖回報。")
            return 1
        print("✅ 全部串流都已中斷。")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"中斷失敗：{exc}")
        return 1
    finally:
        adapter.close()


def _ocr_selftest(cfg) -> bool:
    """畫一張有 AP 結束卡字樣的圖，確認 Tesseract 讀得到。"""
    import re

    from PIL import Image, ImageDraw, ImageFont

    from .ocr import OCRUnavailable, TextDetector, find_tesseract

    path = find_tesseract(cfg.checks.tesseract_cmd)
    print(f"  Tesseract：{path or '（從 PATH 找）'}")
    try:
        td = TextDetector(cfg.checks.ocr_pattern, [0, 0, 1, 1], 0, cfg.checks.ocr_width, cfg.checks.ocr_text_threshold,
                          cfg.checks.tesseract_cmd)
    except OCRUnavailable as exc:
        print(f"  ❌ {exc}")
        return False
    img = Image.new("RGB", (1280, 720))
    try:
        font = ImageFont.load_default(size=72)
    except TypeError:  # 舊版 Pillow
        font = ImageFont.load_default()
    ImageDraw.Draw(img).text((80, 300), "COMING UP: LIVE CHOICE 2", fill=(255, 255, 255), font=font)
    found, match = td.detect(img)
    text = re.sub(r"\s+", " ", td.last_text).strip()
    if found:
        print(f"  ✅ 讀字正常（讀到「{text}」）")
    else:
        print(f"  ❌ 讀字測試失敗（讀到「{text}」）")
    return found


def cmd_check(args: argparse.Namespace) -> int:
    """檢查環境：設定檔、參考圖、Tesseract、vMix／OBS 有沒有開。不會切換任何東西。"""
    from .supervisor import NAMES, PROBES

    ok = True
    print(f"設定檔：{args.config}")
    try:
        cfg = load_config(args.config)
        print(f"  ✅ 讀取正常（target: {cfg.target}）")
    except Exception as exc:  # noqa: BLE001
        print(f"  ❌ {exc}")
        return 1
    print("參考圖：")
    try:
        a = Analyzer(dataclasses.replace(cfg.checks, ocr_enabled=False))
        print(f"  ✅ 結束卡參考圖 {len(a.slates)} 張；AP 標誌：{cfg.checks.logo_template or '（未設定）'}")
    except Exception as exc:  # noqa: BLE001
        print(f"  ❌ {exc}")
        ok = False
    print("讀字（OCR）：")
    if cfg.checks.ocr_enabled:
        ok = _ocr_selftest(cfg) and ok
    else:
        print("  （沒有開啟 ocr_enabled）")
    print("導播軟體：")
    targets = cfg.auto_order if cfg.target == "auto" else [cfg.target]
    for t in targets:
        running = PROBES[t](cfg)
        where = cfg.vmix.api_url if t == "vmix" else f"{cfg.obs.host}:{cfg.obs.port}"
        print(f"  {'● 開著' if running else '○ 沒開'}　{NAMES[t]}（{where}）")
    print("\n✅ 檢查通過" if ok else "\n❌ 有項目沒通過，請看上面的說明")
    return 0 if ok else 1


def _utf8_stdio() -> None:
    """Windows 上輸出被導向（不是主控台視窗）時預設用 cp1252，印中文會當掉，一律改成 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass


def main(argv: list[str] | None = None) -> int:
    _utf8_stdio()
    p = argparse.ArgumentParser(prog="apdetecter", description="AP 訊號異常自動切換場景")
    sub = p.add_subparsers(dest="cmd", required=True)

    pr = sub.add_parser("run", help="開始監看並自動切換")
    pr.add_argument("-c", "--config", default="config.yaml")
    pr.add_argument("--dry-run", action="store_true", help="演練模式：只記錄與通知，不實際切換")
    pr.add_argument("-v", "--verbose", action="store_true", help="每次檢查都顯示數值")
    pr.add_argument("--log-dir", default="logs")

    pm = sub.add_parser("monitor", help="只顯示即時數值（校正門檻用），不切換")
    pm.add_argument("-c", "--config", default="config.yaml")

    pc = sub.add_parser("capture", help="從目前 AP 畫面擷取參考圖")
    pc.add_argument("-c", "--config", default="config.yaml")
    pc.add_argument("kind", choices=["slate", "logo"], help="slate＝結束卡／彩條整張畫面；logo＝結束卡左上角的 AP 標誌（請在結束卡出現時擷取）")
    pc.add_argument("output", nargs="?", help="輸出檔名（可省略）")
    pc.add_argument("--source", help="要從哪一路擷取（來源名稱或場景名稱）；省略＝節目正在播的那一路")

    po = sub.add_parser("outputs", help="列出 OBS 所有輸出與是否會被「中斷串流」停止（診斷用，不會停止任何東西）")
    po.add_argument("-c", "--config", default="config.yaml")

    ps = sub.add_parser("stop-streams", help="立刻中斷所有串流一次（測試用，會先列出並要求確認）")
    ps.add_argument("-c", "--config", default="config.yaml")
    ps.add_argument("--yes", action="store_true", help="不詢問直接中斷")

    pk = sub.add_parser("check", help="檢查環境（設定檔、參考圖、Tesseract、vMix／OBS 是否開著），不會切換")
    pk.add_argument("-c", "--config", default="config.yaml")

    args = p.parse_args(argv)

    if args.cmd == "check":
        return cmd_check(args)

    if args.cmd == "stop-streams":
        return cmd_stop_streams(args)
    if args.cmd == "capture":
        return cmd_capture(args)
    if args.cmd == "outputs":
        return cmd_outputs(args)

    if args.cmd == "monitor":
        setup_logging(None, verbose=True)
    else:
        setup_logging(args.log_dir, verbose=args.verbose)

    lock = None
    try:
        if args.cmd == "run":
            lock = acquire_lock(Path(args.log_dir) / f"apdetecter-{Path(args.config).stem}.lock")
        cfg = load_config(args.config)
        Analyzer(cfg.checks)  # 先檢查參考圖、OCR 是否就緒，有問題就在啟動時講清楚
    except Exception as exc:  # noqa: BLE001
        # 沒有視窗時看不到 print，所以也寫進 log 檔
        log.error("啟動失敗：%s", exc)
        return 1

    monitor_only = args.cmd == "monitor"
    if not monitor_only and args.dry_run:
        cfg.behavior.dry_run = True
    notifier = None if monitor_only else Notifier(cfg.notify.webhook_url, cfg.notify.prefix)

    def make_runner(c):
        return Runner(c, make_adapter(c), lambda: Analyzer(c.checks), notifier, monitor_only=monitor_only)

    try:
        if cfg.target == "auto":
            log.info("自動模式：會自動找出開著的是 vMix 還是 OBS（優先順序 %s）", "、".join(cfg.auto_order))
            Supervisor(cfg, make_runner, notifier=notifier).run_forever()
        else:
            make_runner(cfg).run_forever()
    except KeyboardInterrupt:
        log.info("已停止")
    finally:
        if lock is not None:
            lock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
