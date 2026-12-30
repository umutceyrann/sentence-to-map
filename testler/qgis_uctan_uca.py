"""Gerçek QGIS penceresinde uçtan uca deneme (gerçek Sentinel-2 verisi, ağ gerekir).

QGIS bu dosyayı --code ile açılışta çalıştırır, bkz. qgis_uctan_uca.sh.
Yeni kullanıcı gibi: cümleyi tuş tuş yazar, Enter'a basar, istenen alanı fareyle çizer, haritayı bekler.
Sonra dört dosyayı dışa aktarır, pencerenin görüntüsünü ve ölçülen değerleri kaydeder.
"""
import json, os, sys, time, traceback
from unittest.mock import patch
from pathlib import Path

import numpy as np
from osgeo import gdal
from qgis.PyQt.QtCore import QEvent, QEventLoop, QPoint, Qt, QTimer
from qgis.PyQt.QtGui import QKeyEvent
from qgis.PyQt.QtTest import QTest
from qgis.PyQt.QtWidgets import QApplication, QFileDialog
from qgis.core import QgsCoordinateTransform, QgsPointXY, QgsProject, QgsRectangle
from qgis.utils import iface

KOK = Path(os.environ["INDEKS_KOK"])
CIKTI = Path(os.environ["INDEKS_CIKTI"])
DENEMELER = json.loads(os.environ["INDEKS_DENEMELER"])   # [[ad, komut, [[boylam, enlem], ...]], ...]
sonuclar = []


def belgeleri_yonlendir(klasor):
    """Denemelerin haritaları kullanıcının Belgeler klasörüne yazılmasın."""
    from qgis.PyQt.QtCore import QStandardPaths
    from sentence_to_map import eklenti

    class Yer(QStandardPaths):
        writableLocation = staticmethod(lambda *_: str(klasor))
    eklenti.QStandardPaths = Yer


def bekle(kosul, sn):
    son = time.time() + sn
    while time.time() < son:
        QApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
        if kosul():
            return True
        time.sleep(0.02)
    return False


def yaz(kutu, metin):
    # QTest.keyClicks yalnız ASCII yazabiliyor; Türkçe harfler için tuş olayını kendimiz göndeririz.
    for h in metin:
        for tur in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.sendEvent(kutu, QKeyEvent(tur, 0, Qt.KeyboardModifier.NoModifier, h))


def dene(eklenti, ad, komut, koseler):
    p, tuval, proje = eklenti.panel, iface.mapCanvas(), QgsProject.instance()
    d = QgsCoordinateTransform(eklenti.wgs84, tuval.mapSettings().destinationCrs(), proje.transformContext())
    noktalar = [d.transform(QgsPointXY(*k)) for k in koseler]
    k = QgsRectangle(noktalar[0], noktalar[0])
    for n in noktalar:
        k.combineExtentWith(n.x(), n.y())
    k.scale(1.8); tuval.setExtent(k); tuval.refresh()
    bekle(lambda: False, 1)
    if eklenti.sinir is not None:
        QTest.mouseClick(p.sil, Qt.MouseButton.LeftButton)
    p.komut.clear(); yaz(p.komut, komut)
    bekle(lambda: p.istek is not None or p.ozet.text(), 3)
    anlasilan = p.ozet.text()
    once = set(proje.mapLayers())
    QTest.keyClick(p.komut, Qt.Key.Key_Return)
    assert tuval.mapTool() is eklenti.arac, (anlasilan, "çizim başlamadı")
    piksel = [tuval.getCoordinateTransform().transform(n) for n in noktalar]
    piksel = [QPoint(round(x.x()), round(x.y())) for x in piksel]
    for q in piksel:
        QTest.mouseClick(tuval.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, q)
        bekle(lambda: False, .1)
    t = time.time()
    QTest.mouseClick(tuval.viewport(), Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, piksel[-1])
    assert eklenti.gorev is not None, "çizim bitince analiz başlamadı"
    alan = p.alan.text()
    takilma = [0.0]; son = [time.time()]; yuzdeler = []
    eklenti.gorev.ilerleme.connect(lambda y, m: yuzdeler.append(y))
    zaman = QTimer(); zaman.setInterval(20)
    def vur():
        s = time.time(); takilma[0] = max(takilma[0], s - son[0]); son[0] = s
    zaman.timeout.connect(vur); zaman.start()
    bekle(lambda: eklenti.gorev is None, 400)
    zaman.stop()
    r = {"ad": ad, "komut": komut, "alan": alan, "anlasilan": anlasilan, "sonuc": p.sonuc.text(),
         "sure_sn": round(time.time() - t, 1), "arayuz_en_uzun_takilma_sn": round(takilma[0], 2),
         "ilerleme_geri_gitti": yuzdeler != sorted(yuzdeler)}
    for kimlik in set(proje.mapLayers()) - once:
        kat = proje.mapLayer(kimlik)
        if kimlik not in eklenti.analizler:
            r.setdefault("oteki_katmanlar", []).append(kat.name())
            continue
        v = gdal.Open(kat.source()); a = v.ReadAsArray(); g = a[a != -9999]
        r.update(katman=kat.name(), dosya=kat.source(), tarihler=v.GetMetadataItem('TARIHLER'), crs=kat.crs().authid(), piksel=v.GetGeoTransform()[1],
                 deger={"n": int(g.size), "min": round(float(g.min()), 3), "ortanca": round(float(np.median(g)), 3), "maks": round(float(g.max()), 3)})
    # Ekrandaki harita gerçekten panelin anlattığı mı?
    ust = next(k for k in tuval.layers() if k.opacity() > 0)
    r["ekran_panel_ayni"] = ust.id() == eklenti.secili and ust.name() == p.sonuc_adi.text() == eklenti.etiket.text()
    for eylem, son_ek in ((p.aktar_pdf, ".pdf"), (p.aktar_png, "_rapor.png"), (p.aktar_grafik, "_grafik.png"), (p.aktar_csv, ".csv")):
        yol = CIKTI / f"{ad}{son_ek}"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(yol), "")):
            eylem.trigger()
        r.setdefault("aktarilan", []).append(yol.name if yol.exists() else p.sonuc.text())
    bekle(lambda: False, 5)
    iface.mainWindow().grab().save(str(CIKTI / f"{ad}.png"))
    sonuclar.append(r)


def main():
    try:
        # Kullanıcının yaptığı gibi: ZIP'ten kur, QGIS'in kendisi yüklesin.
        import pyplugin_installer
        from qgis import utils
        pyplugin_installer.instance().installFromZipFile(str(KOK / "sentence_to_map.zip"))
        if "sentence_to_map" not in utils.active_plugins:
            utils.updateAvailablePlugins()
            assert utils.loadPlugin("sentence_to_map") and utils.startPlugin("sentence_to_map")
        e = utils.plugins["sentence_to_map"]
        belgeleri_yonlendir(CIKTI)
        sonuclar.append({"kurulum": sys.modules["sentence_to_map"].__file__})
        w = iface.mainWindow(); w.showNormal(); w.resize(1440, 900)
        e.eylem.trigger(); bekle(lambda: False, 1)
        iface.mainWindow().grab().save(str(CIKTI / "0_bos.png"))
        # Altlığı kullanıcı eklemeden, boş projede başlayınca eklenti kendisi eklemeli.
        QTest.mouseClick(e.panel.ciz, Qt.MouseButton.LeftButton); bekle(lambda: False, 3)
        assert iface.mapCanvas().mapTool() is e.arac and QgsProject.instance().count() == 1
        sonuclar.append({"ilk_kapsam": iface.mapCanvas().extent().toString(0)})
        QTest.mouseClick(e.panel.ciz, Qt.MouseButton.LeftButton)
        for d in DENEMELER:
            dene(e, *d)
        assert utils.unloadPlugin('sentence_to_map')
    except Exception:
        sonuclar.append({"HATA": traceback.format_exc()})
    (CIKTI / "sonuc.json").write_text(json.dumps(sonuclar, ensure_ascii=False, indent=1))
    QgsProject.instance().setDirty(False)
    QTimer.singleShot(200, lambda: os._exit(0))


QTimer.singleShot(3000, main)
