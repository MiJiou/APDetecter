import logging
import sys

import pytest

from apdetecter.__main__ import AlreadyRunning, acquire_lock, main, setup_logging


def test_lock_prevents_second_instance(tmp_path):
    lock = acquire_lock(tmp_path / "apdetecter-config.lock")
    with pytest.raises(AlreadyRunning):
        acquire_lock(tmp_path / "apdetecter-config.lock")
    lock.close()
    acquire_lock(tmp_path / "apdetecter-config.lock").close()  # 第一個結束後就能再啟動


def test_logging_without_console(tmp_path, monkeypatch):
    """pythonw 沒有視窗（sys.stdout 是 None）時只寫檔案，不能出錯。"""
    root = logging.getLogger()
    saved = root.handlers[:]
    monkeypatch.setattr(sys, "stdout", None)
    try:
        root.handlers = []
        setup_logging(str(tmp_path), verbose=False)
        logging.getLogger("apdetecter").warning("測試訊息")
        for h in root.handlers:
            h.flush()
        assert "測試訊息" in (tmp_path / "apdetecter.log").read_text(encoding="utf-8")
    finally:
        for h in root.handlers:
            h.close()
        root.handlers = saved


def test_startup_error_written_to_log(tmp_path, monkeypatch):
    """沒有視窗時看不到錯誤，所以設定檔錯誤要寫進 log 檔。"""
    root = logging.getLogger()
    saved = root.handlers[:]
    cfg = tmp_path / "config.yaml"
    cfg.write_text("target: 不存在\n", encoding="utf-8")
    try:
        root.handlers = []
        assert main(["run", "-c", str(cfg), "--log-dir", str(tmp_path / "logs")]) == 1
        for h in root.handlers:
            h.flush()
        assert "啟動失敗" in (tmp_path / "logs" / "apdetecter.log").read_text(encoding="utf-8")
    finally:
        for h in root.handlers:
            h.close()
        root.handlers = saved


def test_third_party_debug_hidden(tmp_path):
    root = logging.getLogger()
    saved = root.handlers[:]
    try:
        root.handlers = []
        setup_logging(str(tmp_path), verbose=True)
        logging.getLogger("urllib3.connectionpool").debug("Starting new HTTP connection")
        logging.getLogger("apdetecter.runner").debug("每秒數值")
        for h in root.handlers:
            h.flush()
        text = (tmp_path / "apdetecter.log").read_text(encoding="utf-8")
        assert "每秒數值" in text and "Starting new HTTP connection" not in text
    finally:
        for h in root.handlers:
            h.close()
        root.handlers = saved
