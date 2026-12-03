import math

from apdetecter.analysis import Analyzer, Sample, amplitude_to_dbfs, crop_region
from apdetecter.config import ChecksConfig

from .helpers import bars, scene, solid, with_logo


def make(tmp_path, **kw):
    cfg = ChecksConfig(slate_dir=str(tmp_path / "slates"), **kw)
    return Analyzer(cfg, base_dir=tmp_path)


def test_black_detected(tmp_path):
    a = make(tmp_path)
    assert a.analyze(Sample(image=solid(0), audio_dbfs=-30)).checks["black"]
    assert a.analyze(Sample(image=solid(10), audio_dbfs=-30)).checks["black"]


def test_normal_scene_not_black(tmp_path):
    a = make(tmp_path)
    r = a.analyze(Sample(image=scene(1), audio_dbfs=-30))
    assert not r.checks["black"]
    assert not r.checks["silent"]


def test_dark_scene_with_content_not_black(tmp_path):
    # 暗但有內容（夜景）：平均亮度低，但標準差高，不應判成全黑
    from PIL import ImageDraw

    img = solid(5)
    d = ImageDraw.Draw(img)
    d.rectangle([100, 50, 220, 130], fill=(120, 120, 120))
    a = make(tmp_path)
    assert not a.analyze(Sample(image=img, audio_dbfs=-30)).checks["black"]


def test_frozen(tmp_path):
    a = make(tmp_path)
    assert not a.analyze(Sample(image=scene(1), audio_dbfs=-30)).checks["frozen"]  # 第一張沒得比
    assert a.analyze(Sample(image=scene(1), audio_dbfs=-30)).checks["frozen"]
    assert not a.analyze(Sample(image=scene(2), audio_dbfs=-30)).checks["frozen"]


def test_silence(tmp_path):
    a = make(tmp_path)
    assert a.analyze(Sample(image=scene(1), audio_dbfs=-math.inf)).checks["silent"]
    assert a.analyze(Sample(image=scene(1), audio_dbfs=-70)).checks["silent"]
    assert not a.analyze(Sample(image=scene(1), audio_dbfs=-40)).checks["silent"]
    # 取不到音量時不判定為靜音
    assert not a.analyze(Sample(image=scene(1), audio_dbfs=None)).checks["silent"]


def test_slate_match(tmp_path):
    (tmp_path / "slates").mkdir()
    bars().save(tmp_path / "slates" / "bars.png")
    a = make(tmp_path)
    # 稍微不同尺寸、稍暗也要認得
    dim = bars((640, 360)).point(lambda v: int(v * 0.9))
    r = a.analyze(Sample(image=dim, audio_dbfs=-30))
    assert r.checks["slate"], r.metrics
    assert r.metrics["slate_ref"] == "bars.png"
    assert not a.analyze(Sample(image=scene(3), audio_dbfs=-30)).checks["slate"]


def test_logo(tmp_path):
    region = [0.80, 0.03, 0.17, 0.12]
    ref = with_logo(scene(5))
    crop_region(ref, region).save(tmp_path / "logo.png")
    a = make(tmp_path, logo_template=str(tmp_path / "logo.png"), logo_region=region)
    # 背景不同，但標誌還在
    r_ok = a.analyze(Sample(image=with_logo(scene(9)), audio_dbfs=-30))
    assert not r_ok.checks["logo_missing"], r_ok.metrics
    r_gone = a.analyze(Sample(image=scene(9), audio_dbfs=-30))
    assert r_gone.checks["logo_missing"], r_gone.metrics


def test_source_error(tmp_path):
    a = make(tmp_path)
    r = a.analyze(Sample(error="斷線", audio_dbfs=None))
    assert r.active() == {"source_error"}
    # 斷線後恢復，第一張不應被判為凍結
    assert not a.analyze(Sample(image=scene(1), audio_dbfs=-30)).checks["frozen"]


def test_dbfs():
    assert amplitude_to_dbfs(0) == -math.inf
    assert abs(amplitude_to_dbfs(0.001) - (-60)) < 1e-9
    assert amplitude_to_dbfs(1) == 0
