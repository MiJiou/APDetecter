"""target: auto —— 自動找出 vMix／OBS、軟體關掉後重新尋找。"""

import socket

import pytest

from apdetecter.analysis import Analyzer
from apdetecter.adapters import make_adapter
from apdetecter.config import Config, OBSConfig, VMixConfig, load_config
from apdetecter.runner import Runner
from apdetecter.supervisor import Supervisor, detect_target

from .helpers import solid
from .test_adapters import FakeClock, FakeOBS, FakeVMix


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def auto_cfg(tmp_path, vmix_url=None, obs_port=None) -> Config:
    cfg = Config(
        target="auto",
        vmix=VMixConfig(api_url=vmix_url or f"http://127.0.0.1:{free_port()}/api",
                        snapshot_path=str(tmp_path / "snap.jpg"), snapshot_wait_ms=20),
        obs=OBSConfig(port=obs_port or free_port(), password=FakeOBS.PASSWORD,
                      ap_source="AP", ap_scene="AP", fallback_scene="備援"),
    )
    cfg.checks.slate_dir = str(tmp_path / "none")
    cfg.behavior.evidence_dir = ""
    return cfg


def test_detect_nothing_running(tmp_path):
    assert detect_target(auto_cfg(tmp_path)) is None


def test_detect_vmix(tmp_path):
    fake = FakeVMix()
    try:
        assert detect_target(auto_cfg(tmp_path, vmix_url=fake.url)) == "vmix"
    finally:
        fake.close()


def test_detect_obs(tmp_path):
    pytest.importorskip("websockets")
    fake = FakeOBS()
    try:
        assert detect_target(auto_cfg(tmp_path, obs_port=fake.port)) == "obs"
    finally:
        fake.close()


def test_detect_prefers_auto_order(tmp_path):
    pytest.importorskip("websockets")
    vmix, obs = FakeVMix(), FakeOBS()
    try:
        cfg = auto_cfg(tmp_path, vmix_url=vmix.url, obs_port=obs.port)
        assert detect_target(cfg) == "vmix"
        cfg.auto_order = ["obs", "vmix"]
        assert detect_target(cfg) == "obs"
    finally:
        vmix.close()
        obs.close()


def test_auto_config_loads(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("target: auto\nauto_order: [obs, vmix]\n", encoding="utf-8")
    cfg = load_config(p)
    assert cfg.target == "auto" and cfg.auto_order == ["obs", "vmix"]
    p.write_text("target: auto\nauto_order: [atem]\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(p)


def test_supervisor_switches_and_follows_software(tmp_path):
    """vMix 開著 → 用 vMix 切換；vMix 關掉 → 重新尋找 → 換成 OBS 開著 → 用 OBS 切換。"""
    pytest.importorskip("websockets")
    clock = FakeClock()
    vmix = FakeVMix()
    obs = None
    cfg = auto_cfg(tmp_path, vmix_url=vmix.url)
    cfg.behavior.software_lost_s = 5
    used = []
    state = {"ticks": 0, "on_tick": None}

    def sleep(s):
        # 假時鐘：每一輪前進 1 秒，並讓測試在第 N 輪改變狀況
        clock.t += max(s, 1.0)
        state["ticks"] += 1
        state["on_tick"](state["ticks"])

    def make_runner(c):
        used.append(c.target)
        return Runner(c, make_adapter(c), lambda: Analyzer(c.checks), clock=clock, sleep=sleep)

    sup = Supervisor(cfg, make_runner, clock=clock, sleep=sleep)
    try:
        # 第一輪：vMix。AP 黑掉 → 切備援；接著 vMix 被關掉
        def vmix_events(n):
            if n == 2:
                vmix.frame, vmix.meter = solid(0), 0
            if n == 8:
                assert vmix.active == 2  # 已切到備援
                vmix.close()
                vmix.server.server_close()

        state["on_tick"] = vmix_events
        assert sup.run_once() == "vmix"
        assert used == ["vmix"]

        # vMix 關掉、OBS 還沒開 → 找不到
        assert sup.run_once() is None

        # 換開 OBS
        obs = FakeOBS()
        cfg.obs.port = obs.port
        state["ticks"] = 0

        def obs_events(n):
            if n == 2:
                obs.frames["AP"], obs.levels["AP"] = solid(0), 0
            if n == 8:
                assert obs.program == "備援"
                obs.close()

        state["on_tick"] = obs_events
        assert sup.run_once() == "obs"
        assert used == ["vmix", "obs"]
        assert ("SetCurrentProgramScene", {"sceneName": "備援"}) in obs.requests
    finally:
        vmix.close()
        if obs is not None:
            obs.close()


def test_supervisor_waits_when_nothing_running(tmp_path):
    clock = FakeClock()
    sleeps = []
    sup = Supervisor(auto_cfg(tmp_path), lambda c: None, clock=clock, sleep=sleeps.append, detect=lambda c: None)
    sup.run_forever(max_rounds=3)
    assert sleeps == [5.0, 5.0, 5.0]
