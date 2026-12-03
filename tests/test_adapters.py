"""用假的 vMix HTTP 伺服器、假的 OBS WebSocket 伺服器，端到端測試切換流程。"""

import asyncio
import base64
import io
import json
import math
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from apdetecter.adapters.obs import AudioWindow, OBSAdapter, auth_string
from apdetecter.adapters.vmix import VMixAdapter, parse_state
from apdetecter.analysis import Analyzer
from apdetecter.config import Config, OBSConfig, VMixConfig
from apdetecter.runner import Runner

from .helpers import scene, solid

# ---------------------------------------------------------------- vMix

VMIX_XML = """<vmix><version>27.0.0.49</version>
<inputs>
<input key="a" number="1" type="Capture" title="AP" state="Running" meterF1="{m1}" meterF2="{m2}">AP</input>
<input key="b" number="2" type="Image" title="備援" state="Paused">備援</input>
</inputs>
<active>{active}</active><preview>2</preview>
<streaming channel1="{s1}" channel2="False" channel3="False">{s1}</streaming>
</vmix>"""


def test_parse_state():
    prog, db, found = parse_state(VMIX_XML.format(m1="0.001", m2="0.0005", active=1, s1="True"), "AP")
    assert prog == "AP" and found
    assert abs(db - (-60)) < 1e-6
    prog, db, found = parse_state(VMIX_XML.format(m1="0", m2="0", active=2, s1="True"), "AP")
    assert prog == "備援" and db == -math.inf
    _, _, found = parse_state(VMIX_XML.format(m1="0", m2="0", active=1, s1="True"), "不存在")
    assert not found


class FakeVMix:
    def __init__(self):
        self.active = 1
        self.meter = 0.1
        self.streaming = True
        self.lag_reads = 0  # 模擬轉場：切換後前幾次讀取 XML 仍回報舊的 active
        self._pending = None
        self.frame = scene(1)
        self.calls = []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
                fn = q.get("Function")
                if fn:
                    fake.calls.append(q)
                if fn == "SnapshotInput":
                    fake.frame.save(q["Value"], "JPEG")
                elif fn in ("Fade", "CutDirect"):
                    new = 1 if q["Input"] == "AP" else 2
                    if fake.lag_reads:
                        fake._pending = [new, fake.lag_reads]
                    else:
                        fake.active = new
                if not fn and fake._pending:
                    fake._pending[1] -= 1
                    if fake._pending[1] < 0:
                        fake.active, fake._pending = fake._pending[0], None
                elif fn == "StopStreaming":
                    fake.streaming = False
                body = VMIX_XML.format(m1=fake.meter, m2=fake.meter, active=fake.active, s1=fake.streaming).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/xml")
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/api"

    def close(self):
        self.server.shutdown()


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_vmix_end_to_end(tmp_path):
    fake = FakeVMix()
    try:
        cfg = Config(target="vmix", vmix=VMixConfig(api_url=fake.url, snapshot_path=str(tmp_path / "snap.jpg"), snapshot_wait_ms=20))
        cfg.behavior.recover_seconds = 3
        cfg.behavior.evidence_dir = str(tmp_path / "evidence")
        cfg.checks.slate_dir = str(tmp_path / "none")
        clock = FakeClock()
        runner = Runner(cfg, VMixAdapter(cfg.vmix), Analyzer(cfg.checks), clock=clock)

        def tick():
            evs = runner.tick()
            clock.t += 1
            return [e.kind for e in evs]

        for i in range(3):
            fake.frame = scene(i)
            assert tick() == []
        # AP 斷訊：黑畫面＋沒聲音
        fake.frame, fake.meter = solid(0), 0
        kinds = sum((tick() for _ in range(5)), [])
        assert kinds == ["switch_fallback"]
        assert fake.active == 2
        switches = [c for c in fake.calls if c["Function"] != "SnapshotInput"]
        assert switches == [{"Function": "Fade", "Input": "備援", "Duration": "500"}]
        assert list((tmp_path / "evidence").iterdir())
        # 恢復
        fake.meter = 0.1
        kinds = []
        for i in range(6):
            fake.frame = scene(10 + i)
            kinds += tick()
        assert kinds == ["switch_ap"]
        assert fake.active == 1
    finally:
        fake.close()


def test_vmix_unreachable_is_source_error(tmp_path):
    cfg = VMixConfig(api_url="http://127.0.0.1:1/api", snapshot_path=str(tmp_path / "x.jpg"))
    s = VMixAdapter(cfg).sample("AP")
    assert s.error and s.image is None


# ---------------------------------------------------------------- OBS


def test_auth_string_matches_protocol_example():
    # obs-websocket protocol.md 的範例
    assert auth_string(
        "supersecretpassword",
        "lM1GncleQOaCu9lT1yeUZhFYnqhsLLP1G5lAGo3ixaI=",
        "+IxH4CnCiqpX1rM9scsNynZzbOe4KhDeYcTNS3PDaeY=",
    ) == "1Ct943GAT+6YQUUX47Ia/ncufilbe6+oD6lY+5kaCu4="


def test_audio_window():
    w = AudioWindow()
    w.watch("AP")
    w.watch("AP2")
    assert w.take_dbfs("AP") is None
    w.feed([{"inputName": "AP", "inputLevelsMul": [[0.0005, 0.001, 0.001], [0.0001, 0.0002, 0.0002]]}])
    assert abs(w.take_dbfs("AP") - (-60)) < 1e-6
    # AP2 沒出現在事件裡：在播時算靜音，沒在播時算不知道
    assert w.take_dbfs("AP2", absent_is_silence=False) is None
    w.feed([{"inputName": "麥克風", "inputLevelsMul": [[0.5, 0.5, 0.5]]}])
    assert w.take_dbfs("AP") == -math.inf


class FakeOBS:
    """實作 obs-websocket v5 的最小子集。"""

    PASSWORD = "secret"

    def __init__(self):
        import websockets.asyncio.server as wss

        self.program = "AP"
        self.frames = {"AP": scene(1)}
        self.levels = {"AP": 0.1}
        self.requests = []
        self.outputs = {  # 模擬：主串流、多路串流外掛的兩個目標、錄影、虛擬攝影機
            "adv_stream": ("rtmp_output", True),
            "客訴": ("rtmp_output", True),
            "備用平台": ("rtmp_output", False),
            "adv_file_output": ("ffmpeg_muxer", True),
            "virtualcam_output": ("virtualcam_output", True),
        }
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        async def handler(ws):
            salt, challenge = "c2FsdA==", "Y2hhbGxlbmdl"
            await ws.send(json.dumps({"op": 0, "d": {"rpcVersion": 1, "authentication": {"salt": salt, "challenge": challenge}}}))
            ident = json.loads(await ws.recv())
            if ident["d"].get("authentication") != auth_string(self.PASSWORD, salt, challenge):
                await ws.close(4009)
                return
            await ws.send(json.dumps({"op": 2, "d": {"negotiatedRpcVersion": 1}}))

            async def meters():
                while True:
                    await ws.send(json.dumps({"op": 5, "d": {"eventType": "InputVolumeMeters", "eventData": {
                        "inputs": [{"inputName": n, "inputLevelsMul": [[v, v, v]] if v else []} for n, v in self.levels.items()]}}}))
                    await asyncio.sleep(0.02)

            task = asyncio.ensure_future(meters())
            try:
                async for raw in ws:
                    d = json.loads(raw)["d"]
                    rt, data = d["requestType"], d.get("requestData", {})
                    self.requests.append((rt, data))
                    resp = {}
                    if rt == "GetSourceScreenshot":
                        buf = io.BytesIO()
                        self.frames[data["sourceName"]].resize((data["imageWidth"], 180)).save(buf, "JPEG")
                        resp = {"imageData": "data:image/jpg;base64," + base64.b64encode(buf.getvalue()).decode()}
                    elif rt == "GetCurrentProgramScene":
                        resp = {"sceneName": self.program, "currentProgramSceneName": self.program}
                    elif rt == "SetCurrentProgramScene":
                        self.program = data["sceneName"]
                    elif rt == "GetStreamStatus":
                        resp = {"outputActive": self.outputs["adv_stream"][1]}
                    elif rt == "StopStream":
                        self.outputs["adv_stream"] = (self.outputs["adv_stream"][0], False)
                    elif rt == "GetOutputList":
                        resp = {"outputs": [{"outputName": n, "outputKind": k, "outputActive": a} for n, (k, a) in self.outputs.items()]}
                    elif rt == "StopOutput":
                        n = data["outputName"]
                        self.outputs[n] = (self.outputs[n][0], False)
                    await ws.send(json.dumps({"op": 7, "d": {"requestType": rt, "requestId": d["requestId"],
                                                             "requestStatus": {"result": True, "code": 100}, "responseData": resp}}))
            finally:
                task.cancel()

        async def main():
            self.server = await wss.serve(handler, "127.0.0.1", 0)
            self.port = self.server.sockets[0].getsockname()[1]
            ready.set()
            await self.server.serve_forever()

        self.thread = threading.Thread(target=lambda: self.loop.run_until_complete(main()), daemon=True)
        self.thread.start()
        ready.wait(5)

    def close(self):
        self.loop.call_soon_threadsafe(self.server.close)


@pytest.fixture
def fake_obs():
    pytest.importorskip("websockets")
    f = FakeOBS()
    yield f
    f.close()


def test_obs_end_to_end(fake_obs, tmp_path):
    cfg = Config(target="obs", obs=OBSConfig(port=fake_obs.port, password=FakeOBS.PASSWORD, ap_source="AP", ap_scene="AP", fallback_scene="備援"))
    cfg.behavior.recover_seconds = 3
    cfg.behavior.evidence_dir = ""
    cfg.checks.slate_dir = str(tmp_path / "none")
    clock = FakeClock()
    adapter = OBSAdapter(cfg.obs)
    runner = Runner(cfg, adapter, Analyzer(cfg.checks), clock=clock)

    def tick():
        time.sleep(0.08)  # 讓音量事件進來
        evs = runner.tick()
        clock.t += 1
        return [e.kind for e in evs]

    try:
        for i in range(3):
            fake_obs.frames["AP"] = scene(i)
            assert tick() == []
        # 畫面凍結在最後一格＋沒有聲音（SDI 斷線常見情況）
        fake_obs.levels["AP"] = 0
        kinds = sum((tick() for _ in range(10)), [])
        assert kinds == ["switch_fallback"]
        assert fake_obs.program == "備援"
        # 恢復
        fake_obs.levels["AP"] = 0.1
        kinds = []
        for i in range(6):
            fake_obs.frames["AP"] = scene(20 + i)
            kinds += tick()
        assert kinds == ["switch_ap"]
        assert fake_obs.program == "AP"
    finally:
        adapter.close()


def test_obs_wrong_password(fake_obs):
    a = OBSAdapter(OBSConfig(port=fake_obs.port, password="wrong"))
    s = a.sample("AP")
    assert s.error
    a.close()


def test_obs_two_feeds(fake_obs, tmp_path):
    """兩路 AP：只檢查節目正在播的那一路；異常切備援後，恢復要切回「原本那一路」。"""
    fake_obs.frames = {"Blackmagic 裝置": scene(1), "Blackmagic 裝置 2": scene(2)}
    fake_obs.levels = {"Blackmagic 裝置": 0.1, "Blackmagic 裝置 2": 0.1}
    fake_obs.program = "場景 2"
    cfg = Config(target="obs", obs=OBSConfig(
        port=fake_obs.port, password=FakeOBS.PASSWORD, fallback_scene="備援",
        feeds=[{"scene": "場景", "source": "Blackmagic 裝置 2"}, {"scene": "場景 2", "source": "Blackmagic 裝置"}]))
    cfg.behavior.recover_seconds = 3
    cfg.behavior.evidence_dir = ""
    cfg.checks.slate_dir = str(tmp_path / "none")
    clock = FakeClock()
    adapter = OBSAdapter(cfg.obs)
    runner = Runner(cfg, adapter, lambda: Analyzer(cfg.checks), clock=clock)

    def tick():
        time.sleep(0.05)
        evs = runner.tick()
        clock.t += 1
        return [e.kind for e in evs]

    try:
        # 沒在播的「裝置 2」變黑：不能切
        fake_obs.frames["Blackmagic 裝置 2"] = solid(0)
        assert sum((tick() for _ in range(6)), []) == []
        assert fake_obs.program == "場景 2"
        # 正在播的「裝置」變黑：切備援
        fake_obs.frames["Blackmagic 裝置"] = solid(0)
        assert sum((tick() for _ in range(5)), []) == ["switch_fallback"]
        assert fake_obs.program == "備援"
        # 恢復：要切回「場景 2」，不是「場景」
        fake_obs.frames["Blackmagic 裝置"] = scene(7)
        kinds = []
        for i in range(5):
            fake_obs.frames["Blackmagic 裝置"] = scene(30 + i)
            kinds += tick()
        assert kinds == ["switch_ap"]
        assert fake_obs.program == "場景 2"
        # 導播切到「場景」（裝置 2，目前是黑的）→ 換盯這一路，3 秒後切備援，恢復後切回「場景」
        fake_obs.program = "場景"
        assert sum((tick() for _ in range(5)), []) == ["switch_fallback"]
        fake_obs.frames["Blackmagic 裝置 2"] = scene(8)
        kinds = []
        for i in range(5):
            fake_obs.frames["Blackmagic 裝置 2"] = scene(40 + i)
            kinds += tick()
        assert kinds == ["switch_ap"]
        assert fake_obs.program == "場景"
        # 導播切到不是 AP 的場景：暫停偵測，不切
        fake_obs.program = "其他"
        fake_obs.frames["Blackmagic 裝置 2"] = solid(0)
        assert sum((tick() for _ in range(6)), []) == []
        assert fake_obs.program == "其他"
    finally:
        adapter.close()


def _stream_runner(fake_obs, tmp_path, after_s, dry=False):
    fake_obs.frames = {"AP": scene(1)}
    fake_obs.levels = {"AP": 0.1}
    fake_obs.program = "AP"
    cfg = Config(target="obs", obs=OBSConfig(port=fake_obs.port, password=FakeOBS.PASSWORD, ap_source="AP", ap_scene="AP", fallback_scene="備援"))
    cfg.behavior.recover_seconds = 3
    cfg.behavior.evidence_dir = ""
    cfg.behavior.stop_streams = True
    cfg.behavior.stop_streams_after_s = after_s
    cfg.behavior.dry_run = dry
    cfg.checks.slate_dir = str(tmp_path / "none")
    clock = FakeClock()
    adapter = OBSAdapter(cfg.obs)
    runner = Runner(cfg, adapter, lambda: Analyzer(cfg.checks), clock=clock)

    def tick():
        time.sleep(0.03)
        runner.tick()
        clock.t += 1

    return runner, adapter, tick


def active_outputs(fake_obs):
    return {n for n, (_, a) in fake_obs.outputs.items() if a}


def test_stop_streams_after_delay(fake_obs, tmp_path):
    runner, adapter, tick = _stream_runner(fake_obs, tmp_path, after_s=5)
    try:
        tick()
        fake_obs.frames["AP"] = solid(0)
        for _ in range(4):  # 3 秒後切備援
            tick()
        assert fake_obs.program == "備援"
        for _ in range(4):  # 還沒滿 5 秒：串流還在
            tick()
        assert "客訴" in active_outputs(fake_obs) and "adv_stream" in active_outputs(fake_obs)
        for _ in range(2):
            tick()
        # 主串流、多路串流的目標都停了；錄影、虛擬攝影機不動
        assert active_outputs(fake_obs) == {"adv_file_output", "virtualcam_output"}
        stops = [d["outputName"] for rt, d in fake_obs.requests if rt == "StopOutput"]
        assert stops == ["客訴"]
    finally:
        adapter.close()


def test_recover_before_delay_keeps_streams(fake_obs, tmp_path):
    runner, adapter, tick = _stream_runner(fake_obs, tmp_path, after_s=30)
    try:
        tick()
        fake_obs.frames["AP"] = solid(0)
        for _ in range(4):
            tick()
        assert fake_obs.program == "備援"
        for i in range(5):  # AP 恢復 → 切回，不中斷
            fake_obs.frames["AP"] = scene(50 + i)
            tick()
        assert fake_obs.program == "AP"
        for _ in range(40):
            fake_obs.frames["AP"] = scene(_ + 60)
            tick()
        assert {"adv_stream", "客訴"} <= active_outputs(fake_obs)
        assert not any(rt in ("StopStream", "StopOutput") for rt, _ in fake_obs.requests)
    finally:
        adapter.close()


def test_stop_streams_dry_run_does_not_stop(fake_obs, tmp_path):
    runner, adapter, tick = _stream_runner(fake_obs, tmp_path, after_s=0, dry=True)
    try:
        tick()
        fake_obs.frames["AP"] = solid(0)
        for _ in range(8):
            tick()
        assert runner._streams_stopped  # 有走到中斷的步驟（只記錄）
        assert not any(rt in ("StopStream", "StopOutput", "SetCurrentProgramScene") for rt, _ in fake_obs.requests)
    finally:
        adapter.close()


def test_vmix_stop_streams(tmp_path):
    fake = FakeVMix()
    try:
        a = VMixAdapter(VMixConfig(api_url=fake.url, snapshot_path=str(tmp_path / "s.jpg")))
        assert a.streaming_status() == {"串流 1": True, "串流 2": False, "串流 3": False}
        assert a.stop_streams() == ["vMix 全部串流"]
        assert fake.calls[-1] == {"Function": "StopStreaming"}
        assert a.streaming_status() == {"串流 1": False, "串流 2": False, "串流 3": False}
    finally:
        fake.close()


def test_cli_stop_streams(fake_obs, tmp_path, capsys):
    from apdetecter.__main__ import main

    cfg = tmp_path / "config.yaml"
    cfg.write_text(f'target: obs\nobs:\n  port: {fake_obs.port}\n  password: "{FakeOBS.PASSWORD}"\n', encoding="utf-8")
    assert main(["stop-streams", "-c", str(cfg), "--yes"]) == 0
    out = capsys.readouterr().out
    assert "全部串流都已中斷" in out
    assert active_outputs(fake_obs) == {"adv_file_output", "virtualcam_output"}
    # 沒有串流時不會亂停
    assert main(["stop-streams", "-c", str(cfg), "--yes"]) == 1


def test_vmix_snapshot_folder_created(tmp_path):
    fake = FakeVMix()
    try:
        a = VMixAdapter(VMixConfig(api_url=fake.url, snapshot_path=str(tmp_path / "新資料夾" / "snap.jpg"), snapshot_wait_ms=20))
        s = a.sample("AP")
        assert s.image is not None, s.error
    finally:
        fake.close()


def test_vmix_two_feeds_and_cli_stop(tmp_path, capsys):
    """vMix 兩路：只檢查正在播的輸入；CLI 中斷串流後確認狀態。"""
    from apdetecter.__main__ import main

    fake = FakeVMix()
    try:
        cfg = tmp_path / "config-vmix.yaml"
        cfg.write_text(f"target: vmix\nvmix:\n  api_url: {fake.url}\n  snapshot_path: '{tmp_path / 's.jpg'}'\n"
                       "  feeds:\n    - { input: \"AP\" }\n    - { input: \"備援2\" }\n", encoding="utf-8")
        assert main(["stop-streams", "-c", str(cfg), "--yes"]) == 0
        out = capsys.readouterr().out
        assert "串流 1" in out and "全部串流都已中斷" in out
        assert not fake.streaming
    finally:
        fake.close()


def test_vmix_transition_lag_not_manual_override(tmp_path):
    """vMix 轉場結束前會回報舊畫面：不能誤判成導播手動切走（實機測試發現的問題）。"""
    fake = FakeVMix()
    fake.lag_reads = 2
    try:
        cfg = Config(target="vmix", vmix=VMixConfig(api_url=fake.url, snapshot_path=str(tmp_path / "snap.jpg"), snapshot_wait_ms=20))
        cfg.behavior.recover_seconds = 3
        cfg.behavior.evidence_dir = ""
        cfg.checks.slate_dir = str(tmp_path / "none")
        clock = FakeClock()
        runner = Runner(cfg, VMixAdapter(cfg.vmix), Analyzer(cfg.checks), clock=clock)

        def tick():
            evs = runner.tick()
            clock.t += 1
            return [e.kind for e in evs]

        tick()
        fake.frame, fake.meter = solid(0), 0
        kinds = sum((tick() for _ in range(6)), [])
        assert kinds == ["switch_fallback"], kinds
        assert fake.active == 2
        fake.meter = 0.1
        kinds = []
        for i in range(8):
            fake.frame = scene(70 + i)
            kinds += tick()
        assert kinds == ["switch_ap"], kinds
    finally:
        fake.close()
