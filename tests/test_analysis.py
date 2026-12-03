import math

from apdetecter.analysis import Analyzer, Sample, amplitude_to_dbfs, crop_region
from apdetecter.config import ChecksConfig

from PIL import ImageDraw

from .helpers import ap_slate, bars, draw_ap_logo, scene, solid, with_logo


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
    region = [0.0, 0.0, 0.25, 0.3]
    clean = solid(0)
    draw_ap_logo(ImageDraw.Draw(clean), 20, 10, 24)
    clean.crop((16, 6, 48, 38)).save(tmp_path / "logo.png")
    # 這個測試只看形狀比對（亮背景），關掉黑白與黑底驗證
    a = make(tmp_path, logo_template=str(tmp_path / "logo.png"), logo_region=region,
             logo_max_saturation=255, logo_max_surround_luma=255)
    img = scene(9)
    draw_ap_logo(ImageDraw.Draw(img), 30, 15, 24)
    r_ok = a.analyze(Sample(image=img, audio_dbfs=-30))
    assert r_ok.checks["logo_present"] and not r_ok.checks["logo_missing"], r_ok.metrics
    r_gone = a.analyze(Sample(image=scene(9), audio_dbfs=-30))
    assert r_gone.checks["logo_missing"] and not r_gone.checks["logo_present"], r_gone.metrics


def test_logo_verification_rejects_colorful_background(tmp_path):
    """形狀湊巧像、但在彩色亮背景上（正常節目畫面）→ 不算 AP 結束卡。"""
    region = [0.0, 0.0, 0.25, 0.3]
    crop_region(ap_slate(), region).save(tmp_path / "ap_logo.png")
    a = make(tmp_path, logo_template=str(tmp_path / "ap_logo.png"), logo_region=region)
    img = scene(4)
    draw_ap_logo(ImageDraw.Draw(img), 20, 10, 24)  # 節目畫面上剛好出現 AP 字樣
    r = a.analyze(Sample(image=img, audio_dbfs=-30))
    assert not r.checks["logo_present"], r.metrics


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


def test_ap_slate_with_changing_clock(tmp_path):
    """AP 結束卡右上角時鐘每分鐘會變、Live Choice 編號可能不同，仍要認得；正常畫面不能誤判。"""
    (tmp_path / "slates").mkdir()
    ap_slate().save(tmp_path / "slates" / "ap.png")
    a = make(tmp_path)
    for img in (ap_slate("11:27 GMT"), ap_slate(choice="2"), ap_slate(size=(1920, 1080))):
        a._prev = None
        r = a.analyze(Sample(image=img, audio_dbfs=-30))
        assert r.checks["slate"], r.metrics
        assert not r.checks["black"]  # 有白字，不算全黑，要靠結束卡比對
    for seed in range(5):
        assert not a.analyze(Sample(image=with_logo(scene(seed)), audio_dbfs=-30)).checks["slate"]


def test_ap_slate_counts_as_frozen_despite_clock(tmp_path):
    a = make(tmp_path)
    a.analyze(Sample(image=ap_slate("03:53 GMT"), audio_dbfs=-30))
    assert a.analyze(Sample(image=ap_slate("03:54 GMT"), audio_dbfs=-30)).checks["frozen"]


def test_ap_logo_appears_on_any_slate(tmp_path):
    """AP 正常畫面沒有標誌；結束卡（不論文字）左上角出現標誌就要抓到。"""
    region = [0.0, 0.0, 0.25, 0.3]
    crop_region(ap_slate(), region).save(tmp_path / "ap_logo.png")
    a = make(tmp_path, logo_template=str(tmp_path / "ap_logo.png"), logo_region=region)
    for img in (ap_slate("11:27 GMT", choice="3"), ap_slate(size=(1920, 1080))):
        assert a.analyze(Sample(image=img, audio_dbfs=-30)).checks["logo_present"]
    # 別種版型：標誌比較小、位置不同，也要抓到
    other = solid(0)
    draw_ap_logo(ImageDraw.Draw(other), int(0.09 * 320), int(0.03 * 180), int(0.045 * 320))
    r = a.analyze(Sample(image=other.resize((1920, 1080)), audio_dbfs=-30))
    assert r.checks["logo_present"], r.metrics
    for seed in range(5):
        r = a.analyze(Sample(image=scene(seed), audio_dbfs=-30))
        assert not r.checks["logo_present"], r.metrics
    assert not a.analyze(Sample(image=solid(0), audio_dbfs=-30)).checks["logo_present"]
