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
<streaming channel1="True" channel2="False">True</streaming>
</vmix>"""


def test_parse_state():
    prog, db, found = parse_state(VMIX_XML.format(m1="0.001", m2="0.0005", active=1), "AP")
    assert prog == "AP" and found
    assert abs(db - (-60)) < 1e-6
    prog, db, found = parse_state(VMIX_XML.format(m1="0", m2="0", active=2), "AP")
    assert prog == "備援" and db == -math.inf
    _, _, found = parse_state(VMIX_XML.format(m1="0", m2="0", active=1), "不存在")
    assert not found


class FakeVMix:
    def __init__(self):
        self.active = 1
        self.meter = 0.1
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
                    fake.active = 1 if q["Input"] == "AP" else 2
                body = VMIX_XML.format(m1=fake.meter, m2=fake.meter, active=fake.active).encode()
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
    s = VMixAdapter(cfg).sample()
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
    w = AudioWindow("AP")
    assert w.take_dbfs() is None
    w.feed([{"inputName": "AP", "inputLevelsMul": [[0.0005, 0.001, 0.001], [0.0001, 0.0002, 0.0002]]}])
    assert abs(w.take_dbfs() - (-60)) < 1e-6
    w.feed([{"inputName": "麥克風", "inputLevelsMul": [[0.5, 0.5, 0.5]]}])
    assert w.take_dbfs() == -math.inf


class FakeOBS:
    """實作 obs-websocket v5 的最小子集。"""

    PASSWORD = "secret"

    def __init__(self):
        import websockets.asyncio.server as wss

        self.program = "AP"
        self.frame = scene(1)
        self.level = 0.1
        self.requests = []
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
                        "inputs": [{"inputName": "AP", "inputLevelsMul": [[self.level, self.level, self.level]] if self.level else []}]}}}))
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
                        self.frame.resize((data["imageWidth"], 180)).save(buf, "JPEG")
                        resp = {"imageData": "data:image/jpg;base64," + base64.b64encode(buf.getvalue()).decode()}
                    elif rt == "GetCurrentProgramScene":
                        resp = {"sceneName": self.program, "currentProgramSceneName": self.program}
                    elif rt == "SetCurrentProgramScene":
                        self.program = data["sceneName"]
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
            fake_obs.frame = scene(i)
            assert tick() == []
        assert runner.analyzer.analyze  # noqa
        # 畫面凍結在最後一格＋沒有聲音（SDI 斷線常見情況）
        fake_obs.level = 0
        kinds = sum((tick() for _ in range(10)), [])
        assert kinds == ["switch_fallback"]
        assert fake_obs.program == "備援"
        # 恢復
        fake_obs.level = 0.1
        kinds = []
        for i in range(6):
            fake_obs.frame = scene(20 + i)
            kinds += tick()
        assert kinds == ["switch_ap"]
        assert fake_obs.program == "AP"
    finally:
        adapter.close()


def test_obs_wrong_password(fake_obs):
    a = OBSAdapter(OBSConfig(port=fake_obs.port, password="wrong"))
    s = a.sample()
    assert s.error
    a.close()
