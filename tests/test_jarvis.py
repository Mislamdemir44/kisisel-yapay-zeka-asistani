"""Komut çözümleme, ajan sınırları ve yerel sunucu testleri. Model, ses ve mikrofon gerekmez."""
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent  # noqa: E402
import tools  # noqa: E402


@pytest.mark.parametrize("cumle, aciklama, seviye", [
    ("Chrome'u aç", "Chrome uygulamasını aç", "safe"),
    ("Jarvis, sesi kıs lütfen", "Sesi kıs", "safe"),
    ("Spotify'ı kapat", "Spotify uygulamasını kapat", "normal"),
    ("Bilgisayarı kapat", "Bilgisayarı kapat", "danger"),
    ("bilgisayarı yeniden başlat", "Bilgisayarı yeniden başlat", "danger"),
    ("kapatmayı iptal et", "Kapatmayı iptal et", "safe"),
    ("YouTube'da Tarkan ara", "YouTube: tarkan", "safe"),
    ("saat kaç", "Saati söyle", "safe"),
])
def test_komutlar_anlasilir(cumle, aciklama, seviye):
    p = tools.plan(cumle)
    assert (p.desc, p.level) == (aciklama, seviye)


def test_sohbet_komut_sayilmaz():
    assert tools.plan("Bana biraz kendinden bahset") is None


def test_not_oldugu_gibi_kaydedilir(tmp_path, monkeypatch):
    monkeypatch.setattr(tools.Path, "home", lambda: tmp_path)
    tools.plan("Not al: Yarın saat 10'da dişçi, Işık Caddesi").run()
    assert "Yarın saat 10'da dişçi, Işık Caddesi" in (tmp_path / "Documents/Jarvis/notlar.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("cumle, ajan", [
    ("bana basit bir hesap makinesi uygulaması yaz", True),
    ("yerel yapay zeka hakkında araştırma yap", True),
    ("bugün nasılsın", False),
])
def test_ajan_gorevi_ayirt_edilir(cumle, ajan):
    assert agent.is_agent_task(cumle) is ajan


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "WORKSPACE", tmp_path / "Jarvis-Projeler")
    sorulan = []
    c = agent.Ctx(chat=None, note=lambda t: None, op=lambda *a: None,
                  approve=lambda m: sorulan.append(m) or False, cancel=threading.Event(), auto=lambda: False)
    c.sorulan = sorulan
    return c


def test_ajan_calisma_alani_disina_cikamaz(ctx, tmp_path):
    ctx.proje_olustur("deneme")
    ctx.dosya_yaz("alt/main.py", "print(1)")
    assert ctx.dosya_oku("alt/main.py") == "print(1)"
    for yol in ("../../kacak.txt", str(tmp_path / "kacak.txt")):
        with pytest.raises(PermissionError):
            ctx.dosya_yaz(yol, "x")


def test_komut_onaysiz_calismaz(ctx):
    ctx.proje_olustur("deneme")
    assert "reddetti" in ctx.komut_calistir("echo merhaba > iz.txt")
    assert ctx.sorulan and not (ctx.project / "iz.txt").exists()


def test_tehlikeli_komut_sorulmadan_reddedilir(ctx):
    assert "REDDEDİLDİ" in ctx.komut_calistir("rmdir /s /q klasor")
    assert not ctx.sorulan


def test_tarayicida_yalnizca_web_adresi_acilir(ctx):
    assert "Yalnızca" in ctx.tarayicida_ac("file:///C:/Windows/notepad.exe")


@pytest.fixture(scope="module")
def istemci():
    from fastapi.testclient import TestClient
    import app
    app.warmup = lambda: None
    with TestClient(app.app, base_url=f"http://127.0.0.1:{app.PORT}") as c:
        yield c


def test_arayuz_acilir(istemci):
    assert "JARVIS" in istemci.get("/").text


def test_otomatik_onay_kapali_baslar(istemci):
    with istemci.websocket_connect("/ws", headers={"host": istemci.base_url.netloc.decode()}) as ws:
        assert ws.receive_json()["auto"] is False


@pytest.mark.parametrize("baslik", [{"origin": "https://kotu.example"}, {"host": "kotu.example"}, {"origin": "null"}])
def test_baska_siteler_komut_gonderemez(istemci, baslik):
    assert istemci.post("/api/auto", json={"on": True}, headers=baslik).status_code == 403
    import app
    assert app.S.auto is False


def test_baska_site_konusmayi_dinleyemez(istemci):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with istemci.websocket_connect("/ws", headers={"host": istemci.base_url.netloc.decode(), "origin": "https://kotu.example"}):
            pass


def test_tehlikeli_islem_onay_bekler(istemci, monkeypatch):
    import app
    calisan = []
    monkeypatch.setattr(tools, "_power", lambda tur: calisan.append(tur) or "Tamam Efendim.")
    app.handle("bilgisayarı kapat")
    assert app.S.pending and not calisan
    app.handle("hayır")
    assert app.S.pending is None and not calisan
    app.handle("bilgisayarı kapat")
    app.handle("evet")
    time.sleep(0.1)
    assert calisan == ["shutdown"]
