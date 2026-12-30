"""Çalıştırma: testler/qgis_python.sh testler/qgis_panel_testi.py"""

import json
import os
import sys
import threading
import time
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from osgeo import gdal, osr
from qgis.PyQt import sip
from qgis.PyQt.QtCore import (
    QCoreApplication, QDate, QEvent, QObject, QPoint, QPointF, QStandardPaths, Qt, pyqtSignal,
)
from qgis.PyQt.QtGui import QKeyEvent, QMouseEvent
from qgis.PyQt.QtTest import QTest
from qgis.PyQt.QtWidgets import QFileDialog, QMainWindow
from qgis.core import (
    QgsGeometry, Qgis, QgsApplication, QgsColorRampShader, QgsCoordinateReferenceSystem,
    QgsCoordinateTransform, QgsPointXY, QgsProject, QgsRectangle, QgsSingleBandPseudoColorRenderer,
    QgsLayerTreeModel, QgsVectorLayer,
)
from qgis.gui import QgsLayerTreeMapCanvasBridge, QgsLayerTreeView, QgsMapCanvas, QgsMapToolPan

from sentence_to_map import classFactory
from sentence_to_map import rapor
from sentence_to_map.cekirdek import hesap, komut
from sentence_to_map.panel import Panel


class Arayuz(QObject):
    currentLayerChanged = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.pencere = QMainWindow()
        self.tuval = QgsMapCanvas()
        self.pencere.setCentralWidget(self.tuval)
        self.cubuk = self.pencere.addToolBar("Araçlar")
        self.menu = self.pencere.menuBar().addMenu("Eklentiler")
        self.pencere.resize(1120, 620)
        self.pencere.show()

        self.agac = QgsLayerTreeView(self.pencere)
        self.agac.setModel(QgsLayerTreeModel(QgsProject.instance().layerTreeRoot(), self.agac))

    def layerTreeView(self):
        return self.agac

    def setActiveLayer(self, katman):
        self.agac.setCurrentLayer(katman)

    def mainWindow(self):
        return self.pencere

    def mapCanvas(self):
        return self.tuval

    def addToolBarIcon(self, eylem):
        self.cubuk.addAction(eylem)

    def removeToolBarIcon(self, eylem):
        self.cubuk.removeAction(eylem)

    def addPluginToMenu(self, ad, eylem):
        assert ad == "Sentence to Map"
        self.menu.addAction(eylem)

    def removePluginMenu(self, ad, eylem):
        self.menu.removeAction(eylem)

    def addDockWidget(self, taraf, panel):
        self.pencere.addDockWidget(taraf, panel)

    def removeDockWidget(self, panel):
        self.pencere.removeDockWidget(panel)


class SahteHesap:
    def __init__(self):
        self.cagrilar = []
        self.kip = "normal"
        self.iptaller = 0
        self.okuma_bitti = threading.Event()

    def __call__(self, istek, sinir_wgs84, cikti, ilerleme=None, iptal=None, uydu=""):
        assert threading.current_thread() is not threading.main_thread()
        self.cagrilar.append((istek, sinir_wgs84, Path(cikti)))
        ilerleme(38, "Görüntüler okunuyor")
        if self.kip == "hata":
            raise hesap.HesapHatasi("Uygun görüntü bulunamadı.")
        if self.kip == "bekle":
            son = time.monotonic() + 5
            while not iptal() and time.monotonic() < son:
                time.sleep(0.01)
            assert iptal()
            self.iptaller += 1
            ilerleme(70, "Geç gelen ilerleme")
            assert self.okuma_bitti.wait(5)
            raise hesap.IptalEdildi()

        halka = sinir_wgs84["coordinates"][0]
        x, y = zip(*halka)
        veri = gdal.GetDriverByName("GTiff").Create(cikti, 8, 8, 1, gdal.GDT_Float32)
        crs = osr.SpatialReference()
        crs.ImportFromEPSG(4326)
        veri.SetProjection(crs.ExportToWkt())
        veri.SetGeoTransform((min(x), (max(x)-min(x))/8, 0, max(y), 0, (min(y)-max(y))/8))
        bant = veri.GetRasterBand(1)
        bant.SetNoDataValue(-9999)
        bant.Fill(0.3)
        bant = veri = None
        if uydu:
            renkli = gdal.GetDriverByName("GTiff").Create(uydu, 8, 8, 3, gdal.GDT_Byte)
            renkli.SetProjection(crs.ExportToWkt())
            renkli.SetGeoTransform((min(x), (max(x)-min(x))/8, 0, max(y), 0, (min(y)-max(y))/8))
            for k in range(3):
                renkli.GetRasterBand(k + 1).Fill(100)
            renkli = None
        tarihler = [date(2024, 7, 14)]
        if not istek.tek_gun:
            tarihler.append(date(2024, 7, 21))
        ozet = hesap.Ozet(
            ortanca=0.3, ortalama=0.31, std=0.05, min=0.1, maks=0.6, p10=0.2, p90=0.4,
            kenarlar=[-1 + 0.05 * i for i in range(41)], sayilar=[0] * 25 + [10, 20, 10] + [0] * 12,
        )
        gunler = [
            hesap.GunOzeti(tarih=g, ortanca=0.3, ortalama=0.31, std=0.05, p10=0.2, p90=0.4, gecerli_yuzde=87.5)
            for g in tarihler
        ]
        return hesap.Sonuc(yol=cikti, tarihler=tarihler, gecerli_yuzde=87.5,
                           okunamayan=[], neden="bulutlu", uydu=uydu,
                           uydu_gunu=date(2024, 7, 14) if uydu else None,
                           ozet=ozet, gunler=gunler, aylar=[], eksik_aylar=[])


def bekle(kosul):
    son = time.monotonic() + 4
    while not kosul():
        assert time.monotonic() < son, "Bekleme süresi doldu."
        QTest.qWait(10)


def cumle_testi():
    """Yalnız cümle yeter; elle ayarlar cümleyi yazar ve cümleden okunanı gösterir."""
    panel = Panel(None)
    assert panel.ayarlar.isHidden() and not panel.baslat.isEnabled() and not panel.ozet.text()
    panel.komut.setText("NDVI Temmuz 2024")
    assert panel.bekle.isActive()
    bekle(lambda: not panel.bekle.isActive())
    assert panel.baslat.isEnabled()  # alan seçilmeden de başlatılabilir
    assert panel.istek == komut.Istek("NDVI", date(2024, 7, 1), date(2024, 7, 31), komut.AYLIK)
    assert panel.ozet.text() == "Aylık NDVI (bitki yeşilliği): Temmuz 2024"
    panel.komut.setText("Konya 2025 yeşillik")
    bekle(lambda: not panel.bekle.isActive())
    assert panel.ozet.text() == "Yıllık NDVI (bitki yeşilliği): 2025. “Konya” dikkate alınmadı" and panel.baslat.isEnabled()
    panel.komut.setText("yeşillik")
    bekle(lambda: not panel.bekle.isActive())
    assert panel.istek.varsayilan == ("tarih",) and "Tarih yazmadınız, son 30 gün" in panel.ozet.text()
    panel.komut.setText("ndvi temuz 2024")
    bekle(lambda: not panel.bekle.isActive())
    assert not panel.baslat.isEnabled() and "temmuz" in panel.ozet.text()

    # Enter, bekleme süresi dolmadan da yazılan son cümleyi başlatır.
    baslatilan = []
    panel.basla.connect(lambda: baslatilan.append(panel.istek))
    # Yazar yazmaz basılan düğme de başlatır; anlaşılmayan cümlede nedenini yazar.
    panel.komut.setText("Mayıs 2023 su")
    assert panel.bekle.isActive() and panel.baslat.isEnabled()
    panel.baslat.click()
    assert [i.indeks for i in baslatilan] == ["NDWI"] and baslatilan[0].baslangic == date(2023, 5, 1)
    for soz, uyari in (("asdf", "Anlaşılamadı"), ("Ağustos 2025 nem", "“nem” haritası yok")):
        panel.komut.setText(soz)
        panel.baslat.click()
        assert len(baslatilan) == 1 and uyari in panel.ozet.text() and not panel.baslat.isEnabled()
    panel.komut.setText("  ")
    assert not panel.baslat.isEnabled()
    baslatilan.clear()
    panel.komut.setText("2023 yangın izi")
    QTest.keyClick(panel.komut, Qt.Key.Key_Return)
    assert baslatilan == [komut.Istek("NBR", date(2023, 1, 1), date(2023, 12, 31), komut.YILLIK)]

    panel.ayar_ac.click()
    assert not panel.ayarlar.isHidden()
    assert panel.mod_dugmesi[komut.YILLIK].isChecked() and panel.yil.currentText() == "2023"
    assert panel.indeks.currentData() == "NBR"
    beklenen = {
        komut.GUNLUK: None,
        komut.AYLIK: None,
        komut.MEVSIMLIK: None,
        komut.YILLIK: "2023",
        komut.ARALIK: None,
    }
    for mod in beklenen:
        panel.mod_dugmesi[mod].click()
        assert panel.istek is not None, (mod, panel.komut.text(), panel.ozet.text())
        assert panel.istek.indeks == "NBR" and not panel.istek.varsayilan
        assert panel.mod_dugmesi[mod].isChecked() and panel.istek.mod == mod
    panel.mod_dugmesi[komut.MEVSIMLIK].click()
    panel.mevsim.setCurrentText("Kış")
    panel.mevsim_yili.setCurrentText("2024")
    assert (panel.istek.baslangic, panel.istek.bitis) == (date(2023, 12, 1), date(2024, 2, 29))
    assert panel.ozet.text().endswith("Kış 2023-2024 (Aralık-Şubat)") and panel.mevsim_yili.currentText() == "2024"
    if date.today().month == 12:  # aralıkta başlayan kış, gelecek yılın adını taşır
        panel.komut.setText("bu kış ndvi")
        bekle(lambda: not panel.bekle.isActive())
        kis = panel.istek
        panel.indeks.setCurrentIndex(1)
        assert (panel.istek.baslangic, panel.istek.bitis) == (kis.baslangic, kis.bitis)
    # Ayar değişince seçilen dönem korunur; tek günden özel döneme geçince 30 günlük aralık gelir.
    panel.mod_dugmesi[komut.AYLIK].click()
    panel.ay.setCurrentText("Ağustos")
    panel.ay_yili.setCurrentText("2023")
    panel.mod_dugmesi[komut.GUNLUK].click()
    assert panel.istek.baslangic == date(2023, 8, 31)
    panel.mod_dugmesi[komut.MEVSIMLIK].click()
    assert panel.istek.baslangic == date(2023, 6, 1) and panel.istek.bitis == date(2023, 8, 31)
    panel.mod_dugmesi[komut.GUNLUK].click()
    panel.mod_dugmesi[komut.ARALIK].click()
    assert (panel.istek.baslangic, panel.istek.bitis) == (date(2023, 8, 2), date(2023, 8, 31))
    assert panel.istek.mod == komut.ARALIK
    # Bitiş başlangıçtan öne alınınca öteki tarih, süre korunarak kayar.
    panel.mod_dugmesi[komut.ARALIK].click()
    panel.baslangic.setDate(QDate(2024, 7, 10))
    panel.bitis.setDate(QDate(2024, 7, 20))
    assert panel.istek.mod == komut.ARALIK and panel.ozet.text().endswith("10-20 Temmuz 2024")
    # Tam bir mevsim seçilse de aralık olarak hesaplanır; aynı cümle elle yazılırsa mevsimdir.
    panel.bitis.setDate(QDate(2024, 8, 31))
    panel.baslangic.setDate(QDate(2024, 6, 1))
    assert panel.istek.mod == komut.ARALIK and panel.mod_dugmesi[komut.ARALIK].isChecked()
    panel.bitis.setDate(QDate(2024, 7, 20))
    panel.baslangic.setDate(QDate(2024, 7, 10))
    panel.bitis.setDate(QDate(2024, 7, 5))
    assert panel.baslangic.date() == QDate(2024, 6, 25) and not panel.tarih_notu.isHidden()
    panel.baslangic.setDate(QDate(2025, 3, 1))
    assert panel.bitis.date() == QDate(2025, 3, 11)
    # Aynı gün seçilse de özel dönem özel dönemdir.
    panel.bitis.setDate(QDate(2025, 3, 1))
    assert panel.istek == komut.Istek("NDVI", date(2025, 3, 1), date(2025, 3, 1), komut.ARALIK) or \
        panel.istek == komut.Istek("NBR", date(2025, 3, 1), date(2025, 3, 1), komut.ARALIK)
    panel.baslangic.setDate(QDate(2024, 7, 5))
    # Kutuya yazılıp Enter'a basılmamış tarih de hesaba girer.
    panel.bitis.setDate(QDate(2024, 7, 20))
    panel.show()
    baslatilan.clear()
    panel.bitis.lineEdit().setText("25.07.2024")
    panel.baslat.click()
    assert [i.bitis for i in baslatilan] == [date(2024, 7, 25)]
    panel.bitis.lineEdit().setText("01.07.2024")  # ters tarih: önce göster, başlatma
    panel.baslat.click()
    assert len(baslatilan) == 1 and not panel.tarih_notu.isHidden()
    panel.baslat.click()
    assert (baslatilan[-1].baslangic, baslatilan[-1].bitis) == (date(2024, 6, 11), date(2024, 7, 1))
    # Cümle boşken açılan ayarlarda görünen dönem geçerlidir; cümle silinince ne yapılacağı yazar.
    panel.ayar_ac.setChecked(False)
    panel.komut.clear()
    panel._coz()
    assert panel.istek is None and not panel.ozet.text()
    panel.ayar_ac.setChecked(True)
    assert panel.istek is not None and panel.komut.text() and panel.ozet.text()
    panel.komut.clear()
    panel._coz()
    assert panel.istek is None and "hesap türünü seçin" in panel.ozet.text()
    list(panel.mod_dugmesi.values())[panel.modlar.checkedId()].click()
    assert panel.istek is not None and panel.komut.text()
    # Ay 30 günlükken baştan yazılan 31, 30'a düşmez; tarih bitince Enter beklenmez.
    for mod, kutu in ((komut.GUNLUK, panel.gun), (komut.ARALIK, panel.bitis)):
        panel.mod_dugmesi[mod].click()
        for yazilan in ("31.08.2024", "31082024"):
            kutu.setDate(QDate(2024, 6, 15))
            kutu.setFocus()
            kutu.selectAll()
            QTest.keyClicks(kutu, yazilan)
            assert kutu.date() == QDate(2024, 8, 31) and kutu.text() == "31.08.2024", (mod, yazilan, kutu.text())
            assert panel.istek.bitis == date(2024, 8, 31) and "31 Ağustos 2024" in panel.ozet.text()
        kutu.selectAll()
        baslatilan.clear()
        QTest.keyClicks(kutu, "31.06.2024")  # olmayan gün sessizce değişmez
        assert panel.istek is None and panel.ozet.text().startswith(
            "31.06.2024 takvimde yok, kutuda 31.08.2024 kaldı."), panel.ozet.text()
        panel.baslat.click()
        assert not baslatilan and "takvimde yok" in panel.ozet.text()
        # Enter, başka ayarı değiştirmek ya da başlatmayı denemek eski tarihi onaylamaz.
        kutu.selectAll()
        QTest.keyClicks(kutu, "31.06.2024")
        for tus in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Return):
            QTest.keyClick(kutu, tus)
            assert panel.istek is None and "takvimde yok" in panel.ozet.text() and not panel.baslat.isEnabled()
        panel.indeks.setCurrentIndex((panel.indeks.currentIndex() + 1) % 3)
        panel._basla()
        assert panel.istek is None and "takvimde yok" in panel.ozet.text() and not baslatilan
        # Aynı tarihi yeniden yazmak onaylar.
        kutu.selectAll()
        QTest.keyClicks(kutu, "31.08.2024")
        assert panel.istek.bitis == date(2024, 8, 31)
        kutu.selectAll()
        QTest.keyClicks(kutu, "31.06.2024")
        assert panel.istek is None
        kutu.selectAll()
        QTest.keyClicks(kutu, "30.06.2024")
        assert panel.istek.bitis == date(2024, 6, 30)
    # Kutunun tamamı seçiliyken yazılan tarih bütün olarak alınır.
    panel.mod_dugmesi[komut.GUNLUK].click()
    panel.gun.setFocus()
    panel.gun.selectAll()
    QTest.keyClicks(panel.gun, "15.03.2023")
    QTest.keyClick(panel.gun, Qt.Key.Key_Return)
    assert panel.gun.date() == QDate(2023, 3, 15) and panel.istek.baslangic == date(2023, 3, 15)
    for yazilan in ("05/09/2024", "5.9.2024", "05092024"):
        panel.gun.selectAll()
        QTest.keyClicks(panel.gun, yazilan)
        QTest.keyClick(panel.gun, Qt.Key.Key_Return)
        assert panel.gun.date() == QDate(2024, 9, 5), (yazilan, panel.gun.date())
    # Anlaşılmayan cümlede Enter cümleyi silmez, eski dönemi başlatmaz.
    baslatilan.clear()
    panel.komut.setText("haziran 2023 yangn izi, temuz")
    for _ in range(2):
        QTest.keyClick(panel.komut, Qt.Key.Key_Return)
    assert panel.komut.text() == "haziran 2023 yangn izi, temuz" and "demek istediniz" in panel.ozet.text()
    assert not baslatilan
    panel.komut.setText("Temmuz 2024 NDVI")
    bekle(lambda: not panel.bekle.isActive())
    panel.mod_dugmesi[komut.GUNLUK].click()
    # Sınır dışı tarih sessizce değişmez: neden yazılır, analiz başlamaz.
    baslatilan.clear()
    for yazilan, neden in (("10.05.2019", "2022 öncesi"), ("30.06.2027", "gelecekte")):
        panel.gun.selectAll()
        QTest.keyClicks(panel.gun, yazilan)
        panel.baslat.click()
        assert neden in panel.ozet.text() and not panel.baslat.isEnabled() and not baslatilan, panel.ozet.text()
    panel.gun.setDate(QDate(2019, 5, 10))
    panel.mod_dugmesi[komut.ARALIK].click()
    assert panel.istek.bitis >= komut.EN_ERKEN  # yeni ayar, kutularında görünen geçerli bir dönemle açılır
    panel.baslangic.setDate(QDate(2024, 6, 1))
    panel.bitis.setDate(QDate(2024, 6, 30))
    assert panel.baslat.isEnabled()
    # Yıldan mevsime geçince seçilen yılın içinde kalınır.
    panel.mod_dugmesi[komut.YILLIK].click()
    panel.yil.setCurrentText("2023")
    panel.mod_dugmesi[komut.MEVSIMLIK].click()
    assert panel.istek.bitis == date(2023, 11, 30), panel.istek
    for i in range(panel.ornek.menu().actions().__len__()):
        panel.ornek.menu().actions()[i].trigger()
        bekle(lambda: not panel.bekle.isActive())
    panel.deleteLater()


def panel_testi(klasor, sahte):
    proje = QgsProject.instance()
    proje.setFileName(str(klasor / "proje.qgz"))
    proje.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    iface = Arayuz()
    tuval = iface.tuval
    tuval.setDestinationCrs(proje.crs())
    onceki = QgsMapToolPan(tuval)
    tuval.setMapTool(onceki)
    eklenti = classFactory(iface)
    eklenti.initGui()
    panel = eklenti.panel
    with patch("sentence_to_map.panel.QDesktopServices.openUrl") as ac:
        panel.yardim.click()
        assert ac.call_args[0][0].toString() == "https://umutceyran.com/indeks-haritasi/#kilavuz"
    # Boş projede çizim, altlık haritayı kendisi ister (burada ağ yok; gerçek pencerede deneniyor).
    eklenti._altlik_ekle = lambda: False
    panel.ciz.click()
    assert tuval.mapTool() is onceki
    istenen = []
    eklenti._altlik_ekle = lambda: istenen.append(1) or True
    panel.ciz.click()
    assert istenen == [1] and tuval.mapTool() is eklenti.arac
    panel.ciz.click()
    panel.uydu.setChecked(False)
    eylem = eklenti.eylem
    assert iface.cubuk.actions() == iface.menu.actions() == [eylem]
    assert not panel.isVisible() and not eylem.icon().isNull()
    assert iface.pencere.dockWidgetArea(panel) == Qt.DockWidgetArea.RightDockWidgetArea
    eylem.trigger()
    assert panel.isVisible()
    eylem.trigger()
    assert not panel.isVisible()
    eylem.trigger()
    QTest.qWait(50)
    assert not panel.baslat.isEnabled() and not panel.iptal.isVisible() and panel.baslat.isVisible()
    panel.komut.setText("Temmuz 2024 NDVI")
    bekle(lambda: not panel.bekle.isActive())
    # Kutular sınır dışı tarihi de alır; 2022 öncesi ve gelecek için istek_kur uyarır.
    for kutu in (panel.baslangic, panel.bitis):
        assert kutu.minimumDate().toPyDate() < komut.EN_ERKEN == date(2022, 1, 1)
        assert kutu.maximumDate().toPyDate() > date.today()

    # Merkez 30° doğu, 40° kuzey. Fare konumlarını tuvalin boyutuna göre seç.
    tuval.setExtent(QgsRectangle(3338584.724, 4865442.280, 3340584.724, 4866442.280))
    gorunum = tuval.viewport()
    merkez = QPoint(gorunum.width() // 2, gorunum.height() // 2)
    a, b, c, d = [merkez + QPoint(x, y) for x, y in ((0, 0), (160, 0), (160, 120), (0, 120))]
    sol, sag = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton

    def tikla(nokta, tus=sol):
        QTest.mouseClick(gorunum, tus, pos=nokta)

    genislik = gorunum.width()
    panel.ciz.click()
    tikla(a)
    tikla(b)
    QTest.qWait(50)
    assert gorunum.width() == genislik  # çizim başlayınca harita kaymaz
    QTest.mouseMove(gorunum, c)
    assert eklenti.bant.isVisible() and eklenti.bant.numberOfVertices() == 3
    # Geri de Sil de son köşeyi siler, alan yazısı hemen yenilenir, tuş QGIS'e geçmez.
    for tus in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
        tikla(c)
        tikla(d)
        assert len(eklenti.arac.koseler) == 4
        olay = QKeyEvent(QEvent.Type.KeyPress, tus, Qt.KeyboardModifier.NoModifier)
        eklenti.arac.keyPressEvent(olay)
        assert not olay.isAccepted() and len(eklenti.arac.koseler) == 3
        assert panel.alan.text().startswith("Çiziliyor: ")
        eklenti.arac.keyPressEvent(olay)
        assert len(eklenti.arac.koseler) == 2 and panel.alan.text() == "Alan çiziliyor"
    tikla(a)
    tikla(a, sag)
    assert "üç farklı" in panel.sonuc.text()
    QTest.keyClick(tuval, Qt.Key.Key_Escape)
    assert tuval.mapTool() is onceki and eklenti.sinir is None
    panel.ciz.click()
    for nokta in (a, c, b, d):
        tikla(nokta)
    tikla(d, sag)
    assert "kendini kesiyor" in panel.sonuc.text() and eklenti.sinir is None
    for _ in range(3):
        QTest.keyClick(tuval, Qt.Key.Key_Backspace)
    tikla(b)
    tikla(c)
    QTest.mouseDClick(gorunum, sol, pos=d)
    assert tuval.mapTool() is onceki and eklenti.bant.isVisible()
    assert eklenti.bant.numberOfVertices() >= 4
    assert panel.alan.text().startswith("Alan: ") and panel.alan.text().endswith((" ha", " km²"))
    duzlem = 160 * 120 * tuval.mapUnitsPerPixel() ** 2 / 10000
    assert 0.57 < eklenti.hektar / duzlem < 0.60
    panel.ciz.click()
    for nokta in (a, b, c, d):
        tikla(nokta)
    tikla(d, sag)
    assert tuval.mapTool() is onceki
    panel.ciz.click()
    tikla(a)
    QTest.keyClick(tuval, Qt.Key.Key_Escape)
    assert tuval.mapTool() is onceki and eklenti.bant.numberOfVertices() >= 4

    # Düzenleme: köşe taşı, kenardan köşe ekle, köşe sil, bozuk değişikliği geri al, alanı sil.
    def surukle(ilk, son):
        QTest.mousePress(gorunum, sol, pos=ilk)
        for yer in ((ilk + son) / 2, son):
            # Qt5'te QTest.mouseMove basılı düğmeyi iletmez; olayı kendimiz göndeririz.
            QCoreApplication.sendEvent(gorunum, QMouseEvent(
                QEvent.Type.MouseMove, QPointF(yer), QPointF(gorunum.mapToGlobal(yer)),
                Qt.MouseButton.NoButton, sol, Qt.KeyboardModifier.NoModifier))
        QTest.mouseRelease(gorunum, sol, pos=son)

    ilk_alan = eklenti.hektar
    assert panel.duzenle.isEnabled() and panel.sil.isEnabled()
    panel.duzenle.click()
    assert tuval.mapTool() is eklenti.duzenle and panel.duzenle.text() == "Bitti"
    assert len(eklenti.duzenle.koseler) == 4 and "sürükleyerek" in panel.ipucu.text()
    surukle(c, c + QPoint(40, 0))
    assert abs(eklenti.hektar / ilk_alan - 1.125) < 0.01
    surukle(a + QPoint(80, 0), a + QPoint(80, -40))
    assert len(eklenti.duzenle.koseler) == 5 and eklenti.hektar / ilk_alan > 1.25
    onceki_alan = eklenti.hektar
    surukle(a, c + QPoint(80, 60))
    assert "kendini kesiyor" in panel.sonuc.text() and eklenti.hektar == onceki_alan
    tikla(a + QPoint(80, -40), sag)
    assert len(eklenti.duzenle.koseler) == 4 and abs(eklenti.hektar / ilk_alan - 1.125) < 0.01
    surukle(c + QPoint(40, 0), c)
    assert abs(eklenti.hektar / ilk_alan - 1) < 0.001
    panel.duzenle.click()
    assert tuval.mapTool() is onceki and panel.duzenle.text() == "Düzenle"
    assert eklenti.isaret.numberOfVertices() == 0 and eklenti.bant.numberOfVertices() >= 4
    # Düzenlerken yeniden çizmek ve vazgeçmek önceki araca ve alana döner.
    panel.duzenle.click()
    panel.ciz.click()
    assert tuval.mapTool() is eklenti.arac and panel.ciz.text() == "Vazgeç"
    panel.ciz.click()
    assert tuval.mapTool() is onceki and abs(eklenti.hektar / ilk_alan - 1) < 0.001
    panel.duzenle.click()
    panel.sil.click()
    assert tuval.mapTool() is onceki and eklenti.sinir is None
    assert not panel.sil.isEnabled() and panel.alan.text() == "Alan seçilmedi"
    # Hazır kare: gerçek büyüklüğünde, tıklanan yerin ortasında; harita alana yakınlaşır.
    kapsam = tuval.extent()
    for km2, eylem_ in zip((1, 10, 50, 100, 250), panel.kare.menu().actions()):
        eylem_.trigger()
        assert tuval.mapTool() is eklenti.kare and panel.ciz.text() == "Vazgeç"
        QTest.mouseMove(gorunum, b)
        tikla(merkez)
        assert tuval.mapTool() is onceki and abs(eklenti.hektar / (km2 * 100) - 1) < 0.002
        assert panel.alan.text() == f"Alan: {km2} km²", panel.alan.text()
        assert not panel._buyuk and len(eklenti.halka.asPolygon()[0]) == 5
        orta = eklenti.sinir.centroid().asPoint()
        assert abs(orta.x() - 30) < 0.003 and abs(orta.y() - 40) < 0.003
        kutu = eklenti.sinir.boundingBox()
        assert tuval.extent().height() > (kutu.yMaximum() - kutu.yMinimum()) * 111000
        # Hesap da aynı büyüklüğü ölçmeli; en büyük kare sınırda reddedilmemeli.
        hesap._izgara_kur(json.loads(eklenti.sinir.asJson()), 20)
    # 180° boylamını aşan alan dünyayı dolanmış gibi ölçülmez, reddedilir.
    onceki_sinir = eklenti.sinir
    tuval.setDestinationCrs(eklenti.wgs84)
    eklenti.kare.km2 = 1
    assert not eklenti._alan_kaydet(eklenti.kare._kare(QgsPointXY(179.999, 39)))
    assert "180°" in panel.sonuc.text() and eklenti.sinir is onceki_sinir
    tuval.setDestinationCrs(proje.crs())
    panel.kare.menu().actions()[0].trigger()
    QTest.keyClick(tuval, Qt.Key.Key_Escape)
    assert tuval.mapTool() is onceki and panel.alan.text() == "Alan: 250 km²"
    panel.duzenle.click()
    koseler = [tuval.getCoordinateTransform().transform(k) for k in eklenti.duzenle.koseler]
    kose = QPoint(round(koseler[2].x()), round(koseler[2].y()))
    surukle(kose, kose + QPoint(20, -10))
    assert panel._buyuk and "En çok 250 km²" in panel._ipucu_metni()
    panel.duzenle.click()
    assert not panel.baslat.isEnabled() and "En çok 250 km²" in panel.ipucu.text()
    tuval.setExtent(kapsam)
    panel.ciz.click()
    for nokta in (a, b, c):
        tikla(nokta)
    QTest.mouseMove(gorunum, d)
    assert panel.alan.text().startswith("Çiziliyor: ") and "en çok" not in panel.alan.text()
    tikla(d)
    cizerken = panel.alan.text().split(": ")[1]
    tikla(d, sag)
    assert panel.alan.text() == f"Alan: {cizerken}"  # köşeler aynıysa sayı da aynı

    # Alan yokken cümle yazıp başlatınca çizim açılır, alan bitince analiz kendiliğinden başlar.
    panel.sil.click()
    panel.komut.setText("15 Temmuz 2024 NBR")
    QTest.keyClick(panel.komut, Qt.Key.Key_Return)
    assert tuval.mapTool() is eklenti.arac and "Yer adı aranmaz" in panel.ipucu.text()
    panel.ciz.click()  # vazgeçince bekleyen istek de unutulur
    assert not eklenti.bekleyen and tuval.mapTool() is onceki
    QTest.keyClick(panel.komut, Qt.Key.Key_Return)
    tuval.setMapTool(onceki)  # araç çubuğundan başka araç seçildi
    assert not eklenti.bekleyen
    # Çizmek yerine hazır kare seçilirse de analiz kendiliğinden başlayacak.
    QTest.keyClick(panel.komut, Qt.Key.Key_Return)
    eklenti._kare_koy(10)
    assert eklenti.bekleyen and "Analiz sonra başlar" in panel.ipucu.text()
    tuval.setMapTool(onceki)
    assert not eklenti.bekleyen
    QTest.keyClick(panel.komut, Qt.Key.Key_Return)
    for nokta in (a, b, c, d):
        tikla(nokta)
    assert eklenti.gorev is None
    tikla(d, sag)
    assert eklenti.gorev and not panel.baslat.isVisible()
    bekle(lambda: eklenti.gorev is None)
    assert proje.count() == 1, panel.sonuc.text()
    istek, sinir, yol = sahte.cagrilar[0]
    assert istek == komut.Istek("NBR", date(2024, 7, 15), date(2024, 7, 15), komut.GUNLUK)
    assert yol.is_file() and yol.parent == klasor / "indeks_haritalari"
    assert sinir["type"] == "Polygon"
    halka = sinir["coordinates"][0]
    assert len(halka) > 5 and halka[0] == halka[-1]
    # Düşey kenardaki ara noktalar harita düzleminde eşit aralıklı olmalı.
    geri = QgsCoordinateTransform(eklenti.wgs84, proje.crs(), proje.transformContext())
    adim = (len(halka) - 1) // 4
    yukseklik = [geri.transform(*p).y() for p in halka[adim:2 * adim + 1]]
    for i, y in enumerate(yukseklik):
        assert abs(y - (yukseklik[0] + (yukseklik[-1] - yukseklik[0]) * i / adim)) < 1e-5
    boylam, enlem = halka[0]
    assert abs(boylam - 30) < 0.0001 and abs(enlem - 40) < 0.0001
    assert tuval.extent().width() < 1500
    assert proje.mapLayersByName("NBR, 14 Temmuz 2024")
    assert "15 Temmuz 2024 kullanılamadı (bulutlu). En yakın uygun gün kullanıldı: 14 Temmuz 2024" in panel.sonuc.text()

    for indeks, alt, ust in (("NDVI", -0.2, 0.9), ("NDWI", -0.6, 0.6)):
        panel.komut.setText(f"Temmuz 2024 {indeks}")
        if indeks == "NDWI":
            proje.setFileName("")
            belgeler = klasor / "Belgeler"
            with patch.object(QStandardPaths, "writableLocation", return_value=str(belgeler)) as konum:
                QTest.keyClick(panel.komut, Qt.Key.Key_Return)
                konum.assert_called_once_with(QStandardPaths.StandardLocation.DocumentsLocation)
        else:
            QTest.keyClick(panel.komut, Qt.Key.Key_Return)
        bekle(lambda: eklenti.gorev is None)
        if indeks == "NDWI":
            assert sahte.cagrilar[-1][2].parent == belgeler / "indeks_haritalari"
        katman, = proje.mapLayersByName(f"{indeks}, Temmuz 2024")
        assert proje.layerTreeRoot().findLayer(katman.id()).isVisible()
        assert "2 uygun gün kullanıldı." in panel.sonuc.text()
        assert "Alanın %12,5 kadarında değer yok" in panel.sonuc.text()
        renderer = katman.renderer()
        assert isinstance(renderer, QgsSingleBandPseudoColorRenderer)
        assert (renderer.classificationMin(), renderer.classificationMax()) == (alt, ust)
        assert renderer.nodataColor().alpha() == 0
        rampa = renderer.shader().rasterShaderFunction()
        assert rampa.colorRampType() == QgsColorRampShader.Interpolated
        assert not rampa.legendSettings().useContinuousLegend()
        assert all(durak.label for durak in rampa.colorRampItemList())

    # Panel, etiket ve görünen katmanlar aynı haritayı anlatır.
    agac = proje.layerTreeRoot()
    kopru = QgsLayerTreeMapCanvasBridge(agac, tuval)
    nbr, = proje.mapLayersByName("NBR, 14 Temmuz 2024")
    ndvi, = proje.mapLayersByName("NDVI, Temmuz 2024")
    ndwi, = proje.mapLayersByName("NDWI, Temmuz 2024")

    def gorunen():
        return {d.layerId() for d in agac.findLayers() if d.isVisible()}

    assert eklenti.secili == ndwi.id() and panel.sonuc_adi.text() == ndwi.name() == eklenti.etiket.text()
    assert panel.alttaki.count() == 2 and gorunen() == {ndwi.id(), eklenti.analizler[ndwi.id()].alt}
    iface.currentLayerChanged.emit(ndvi)
    assert eklenti.secili == ndvi.id() and panel.sonuc_adi.text() == ndvi.name()
    QTest.qWait(50)
    assert tuval.layers()[0].id() == ndvi.id() and ndwi not in tuval.layers()  # harita da değişti
    panel.alttaki.setCurrentIndex(panel.alttaki.findData(nbr.id()))
    panel.alttaki.activated.emit(panel.alttaki.currentIndex())
    assert gorunen() == {ndvi.id(), nbr.id()}
    panel.saydamlik.setValue(30)
    assert abs(ndvi.opacity() - 0.3) < 1e-6 and nbr.opacity() == 1
    assert eklenti.etiket.text() == f"{ndvi.name()}  +  {nbr.name()}"
    # Alttaki katman seçiliyken üsttekiyle karşılaştırınca oran üsttekine ters uygulanır.
    iface.currentLayerChanged.emit(nbr)
    panel.alttaki.setCurrentIndex(panel.alttaki.findData(ndvi.id()))
    panel.alttaki.activated.emit(panel.alttaki.currentIndex())
    panel.saydamlik.setValue(100)
    assert ndvi.opacity() == 0 and nbr.opacity() == 1 and eklenti.etiket.text() == nbr.name()
    # Katman listeden kapatılınca panel görünen haritaya geçer.
    agac.findLayer(nbr.id()).setItemVisibilityChecked(False)
    assert eklenti.secili == ndvi.id() and panel.sonuc_adi.text() == ndvi.name()

    # Karşılaştırılan katman kapanınca kalan harita tam görünür; kaydırıcı onun ucuna gider,
    # çekilince ötekini geri açar.
    agac.findLayer(nbr.id()).setItemVisibilityChecked(True)
    panel.alttaki.setCurrentIndex(panel.alttaki.findData(nbr.id()))
    panel.alttaki.activated.emit(panel.alttaki.currentIndex())
    panel.saydamlik.setValue(0)
    assert ndvi.opacity() == 0 and eklenti.etiket.text() == nbr.name()
    agac.findLayer(nbr.id()).setItemVisibilityChecked(False)
    assert ndvi.opacity() == 1 and panel.saydamlik.value() == 100 and eklenti.etiket.text() == ndvi.name()
    assert panel.gorunen_yazi.text() == f"Ekranda: {ndvi.name()}"
    panel.saydamlik.setValue(0)
    assert nbr.id() in gorunen() and eklenti.etiket.text() == nbr.name() == panel.gorunen_yazi.text()[9:]
    agac.findLayer(nbr.id()).setItemVisibilityChecked(False)
    # Özel katman sırası da hesaba katılır.
    agac.findLayer(nbr.id()).setItemVisibilityChecked(True)
    panel.saydamlik.setValue(25)
    assert ndvi.opacity() == 0.25 and nbr.opacity() == 1
    agac.setHasCustomLayerOrder(True)
    agac.setCustomLayerOrder([nbr, ndvi, ndwi])
    assert ndvi.opacity() == 1 and nbr.opacity() == 0.75
    agac.setHasCustomLayerOrder(False)
    assert ndvi.opacity() == 0.25 and nbr.opacity() == 1
    # Yeniden adlandırma panele ve etikete geçer; ilgisiz katmanın silinmesi görünümü değiştirmez.
    ndvi.setName("Benim haritam")
    assert panel.sonuc_adi.text() == "Benim haritam" and "Benim haritam" in eklenti.etiket.text()
    ndvi.setName("NDVI, Temmuz 2024")
    gizli = gorunen()
    ilgisiz = QgsVectorLayer("Point", "ilgisiz", "memory")
    proje.addMapLayer(ilgisiz)
    proje.removeMapLayer(ilgisiz.id())
    assert gorunen() == gizli
    panel.saydamlik.setValue(100)

    # Uydu görüntüsü haritanın hemen altında ve karşılaştırmanın ilk seçeneği.
    proje.setFileName(str(klasor / "proje.qgz"))
    panel.uydu.setChecked(True)
    panel.komut.setText("Haziran 2024 NDVI")
    QTest.keyClick(panel.komut, Qt.Key.Key_Return)
    bekle(lambda: eklenti.gorev is None)
    ust, alt = [d.layer() for d in agac.findLayers()[:2]]
    assert ust.id() == eklenti.secili and alt.name() == "Uydu görüntüsü, 14 Temmuz 2024"
    assert alt.bandCount() == 3 and not alt.renderer().redContrastEnhancement()
    assert gorunen() == {ust.id(), alt.id()} and panel.alttaki.currentData() == alt.id()
    panel.saydamlik.setValue(30)
    assert abs(ust.opacity() - 0.3) < 1e-6 and alt.opacity() == 1

    # Araya uydu görüntüsü girince etiket seçimi değil ekrandakini söyler.
    panel.alttaki.setCurrentIndex(panel.alttaki.findData(nbr.id()))
    panel.alttaki.activated.emit(panel.alttaki.currentIndex())
    panel.saydamlik.setValue(0)
    assert eklenti.etiket.text() == nbr.name()
    agac.findLayer(alt.id()).setItemVisibilityChecked(True)
    assert panel.alttaki.currentData() == alt.id() and nbr.name() not in eklenti.etiket.text()
    panel.saydamlik.setValue(0)
    assert eklenti.etiket.text() == alt.name()
    agac.findLayer(ust.id()).setItemVisibilityChecked(False)
    assert eklenti.etiket.text() == alt.name() and panel.sonuc_adi.text().endswith("(haritada kapalı)")
    agac.findLayer(ust.id()).setItemVisibilityChecked(True)
    panel.alttaki.activated.emit(panel.alttaki.findData(alt.id()))
    panel.saydamlik.setValue(30)

    # Dışa aktarma: dört dosya da yazılır; yazılamayan yer sade bir mesaj verir.
    dizin = klasor / "Çıktı ığüşöç"
    dizin.mkdir()
    for eylem_, ad, bas in (
        (panel.aktar_pdf, "rapor.pdf", b"%PDF"), (panel.aktar_png, "rapor.png", b"\x89PNG"),
        (panel.aktar_grafik, "grafik.png", b"\x89PNG"), (panel.aktar_csv, "tablo.csv", b"\xef\xbb\xbf"),
    ):
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(dizin / ad), "")):
            eylem_.trigger()
        assert (dizin / ad).read_bytes().startswith(bas), ad
        assert ad in panel.sonuc.text()
    assert abs(ust.opacity() - 0.3) < 1e-6  # rapor katmanın ayarını değiştirmez
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(klasor / "yok" / "a.csv"), "")):
        panel.aktar_csv.trigger()
    assert panel.sonuc.text() and "Kaydedildi" not in panel.sonuc.text()
    with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
        panel.aktar_csv.trigger()
    # Haritası silinen uydu görüntüsü öteki sonucun önünde kalmaz.
    panel.komut.setText("Mayıs 2024 NDVI")
    QTest.keyClick(panel.komut, Qt.Key.Key_Return)
    bekle(lambda: eklenti.gorev is None)
    yeni = [d.layer() for d in agac.findLayers()[:2]]
    proje.removeMapLayer(yeni[0].id())
    assert yeni[1].id() not in gorunen()
    proje.removeMapLayer(yeni[1].id())
    sahte.cagrilar.pop()
    iface.currentLayerChanged.emit(ust)
    alt_no = alt.id()
    proje.removeMapLayer(alt_no)
    assert panel.alttaki.findData(alt_no) < 0
    proje.removeMapLayer(ust.id())
    assert eklenti.secili in eklenti.analizler
    panel.uydu.setChecked(False)
    sahte.cagrilar.pop()

    proje.setFileName(str(yol / "proje.qgz"))
    panel.baslat.click()
    assert "yazılamıyor" in panel.sonuc.text() and eklenti.gorev is None
    proje.setFileName(str(klasor / "proje.qgz"))
    sahte.kip = "hata"
    panel.baslat.click()
    bekle(lambda: eklenti.gorev is None)
    assert panel.sonuc.text() == "Uygun görüntü bulunamadı."
    assert panel.baslat.isEnabled() and not panel.iptal.isVisible()

    sahte.kip = "bekle"
    panel.baslat.click()
    bekle(lambda: panel.ilerleme.value() == 38)
    assert panel.iptal.isVisible() and not panel.baslat.isVisible() and panel.ilerleme.isVisible()
    assert panel.sonuc.text() == "Görüntüler okunuyor"
    panel.baslat.click()
    assert not panel.baslat.isEnabled() and len(sahte.cagrilar) == 5
    panel.iptal.click()
    bekle(lambda: sahte.iptaller == 1)
    QTest.qWait(50)
    assert panel.sonuc.text() == "İptal ediliyor…"
    assert not panel.iptal.isEnabled() and not panel.baslat.isEnabled()
    assert eklenti.gorev is not None
    sahte.okuma_bitti.set()
    bekle(lambda: eklenti.gorev is None)
    assert sahte.iptaller == 1 and panel.sonuc.text() == "İptal edildi."
    assert panel.baslat.isEnabled() and not panel.ilerleme.isVisible()

    sahte.okuma_bitti.clear()
    panel.baslat.click()
    bekle(lambda: panel.ilerleme.value() == 38)
    assert len({c[2] for c in sahte.cagrilar}) == len(sahte.cagrilar)
    bant = eklenti.bant
    eklenti.unload()
    bekle(lambda: sahte.iptaller == 2)
    assert QgsApplication.taskManager().countActiveTasks() > 0
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert sip.isdeleted(panel)
    sahte.okuma_bitti.set()
    bekle(lambda: QgsApplication.taskManager().countActiveTasks() == 0)
    assert proje.count() == 3 and tuval.mapTool() is onceki
    assert not iface.cubuk.actions() and not iface.menu.actions()
    assert bant.scene() is None and sip.isdeleted(panel) and sip.isdeleted(eylem)
    assert sip.isdeleted(eklenti.arac)
    ikinci = classFactory(iface)
    ikinci.initGui()
    ikinci.eylem.trigger()
    ikinci.panel.ciz.click()
    tikla(a)
    assert tuval.mapTool() is ikinci.arac
    ikinci.unload()
    assert tuval.mapTool() is onceki
    tuval.unsetMapTool(onceki)
    iface.pencere.close()
    iface.pencere.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def zincir_testi(klasor, sahte):
    """Üç sonuç: karşılaştırırken art arda silinince seçili uydu görüntüsü hep açık kalır."""
    proje = QgsProject.instance()
    proje.clear()
    proje.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    iface = Arayuz()
    iface.tuval.setDestinationCrs(proje.crs())
    eklenti = classFactory(iface)
    eklenti.initGui()
    panel, agac = eklenti.panel, proje.layerTreeRoot()
    iface.agac.currentLayerChanged.connect(iface.currentLayerChanged.emit)
    sahte.kip = "normal"
    acik = lambda: {d.layerId() for d in agac.findLayers() if d.isVisible()}
    from itertools import permutations, product
    for (ust, alt, kalan), kaydir, grupla in product(permutations(range(3)), (100, 50, 0), product((False, True), repeat=3)):
        assert eklenti._alan_kaydet(eklenti.kare._kare(QgsPointXY(3338584, 4865442)))
        sira = []
        for cumle in ("Mayıs 2024 NDVI", "15 Temmuz 2024 NBR", "Haziran 2024 su"):
            panel.komut.setText(cumle)
            QTest.keyClick(panel.komut, Qt.Key.Key_Return)
            bekle(lambda: eklenti.gorev is None)
            sira.append(eklenti.secili)
        iface.agac.setCurrentLayer(proje.mapLayer(sira[ust]))
        eklenti._sec(sira[ust])
        panel.alttaki.setCurrentIndex(panel.alttaki.findData(sira[alt]))
        panel.alttaki.activated.emit(panel.alttaki.currentIndex())
        panel.saydamlik.setValue(kaydir)
        assert eklenti.secili == sira[ust] and eklenti.analizler[sira[ust]].alt == sira[alt]
        if grupla[2]:  # kalan harita daha önce silinecek olanla karşılaştırılmış
            eklenti.analizler[sira[kalan]].alt = sira[alt]
        for silinecek, tumu in zip((sira[ust], sira[alt]), grupla):
            grup = agac.findLayer(silinecek).parent()
            iface.agac.setCurrentIndex(iface.agac.node2index(grup if tumu else agac.findLayer(silinecek)))
            if tumu:  # QGIS grubu silerken önce listeden kaldırır, sonra katmanları tek tek siler
                nolar = [d.layerId() for d in reversed(grup.findLayers())]
                grup.parent().removeChildNode(grup)
                for no in nolar:
                    proje.removeMapLayer(no)
            else:
                proje.removeMapLayer(silinecek)
            QTest.qWait(1)
            a = eklenti.analizler[eklenti.secili]
            assert {eklenti.secili, a.alt} <= acik(), ((ust, alt, kalan), kaydir, grupla, silinecek == sira[ust], a.alt == a.uydu)
        proje.clear()
    eklenti.unload()


def kayit_testi(klasor, sahte):
    """Kaydedilen proje yeniden açılınca grafik, rapor ve karşılaştırma geri gelir."""
    proje = QgsProject.instance()
    proje.clear()
    proje.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    yol = str(klasor / "kayit.qgz")
    proje.setFileName(yol)
    iface = Arayuz()
    iface.tuval.setDestinationCrs(proje.crs())
    eklenti = classFactory(iface)
    eklenti.initGui()
    panel = eklenti.panel
    sahte.kip = "normal"
    assert eklenti._alan_kaydet(eklenti.kare._kare(QgsPointXY(3338584, 4865442)))
    for cumle in ("Mayıs 2024 NDVI", "15 Temmuz 2024 NBR"):
        panel.komut.setText(cumle)
        QTest.keyClick(panel.komut, Qt.Key.Key_Return)
        bekle(lambda: eklenti.gorev is None)
    panel.saydamlik.setValue(0)
    ilk = eklenti.analizler[eklenti.secili]
    adlar = sorted(k.name() for k in proje.mapLayers().values())
    assert proje.write()
    ayri = QgsProject()  # eklentisiz açan biri de katmanları tam görür
    assert ayri.read(yol) and all(k.opacity() == 1 for k in ayri.mapLayers().values())
    del ayri
    QTest.qWait(20)
    secili = proje.mapLayer(eklenti.secili)
    assert secili.opacity() == 0  # kaydettikten sonra ekrandaki karşılaştırma sürüyor
    panel.komut.setText("Haziran 2022 yangın izi")  # açılan haritayla çelişen eski istek kalmasın
    panel._coz()
    proje.clear()
    assert not panel.komut.text() and panel.istek is None and "2022" not in panel.ozet.text()
    assert not eklenti.analizler and not panel.sonuc_kutusu.isVisible()
    assert proje.read(yol)
    assert not panel.komut.text() and not panel.baslat.isEnabled()
    # QGIS açılışta ilk katmanı kendisi seçer; ekrandaki harita değişmemeli.
    ilk_harita, ote = eklenti.secili, next(n for n in eklenti.analizler if n != eklenti.secili)
    iface.agac.setCurrentLayer(proje.mapLayer(ote))
    iface.currentLayerChanged.emit(proje.mapLayer(ote))
    QTest.qWait(20)
    assert eklenti.secili == ilk_harita and iface.agac.currentLayer().id() == ilk_harita
    assert not proje.layerTreeRoot().findLayer(ote).isVisible()
    assert sorted(k.name() for k in proje.mapLayers().values()) == adlar
    assert len(eklenti.analizler) == 2 and not panel.sonuc_kutusu.isHidden()
    assert panel.saydamlik.value() == 0 and panel.alttaki.currentText().startswith("Uydu görüntüsü")
    yeni = eklenti.analizler[eklenti.secili]
    assert (yeni.istek, yeni.sonuc.ozet, yeni.sonuc.gunler) == (ilk.istek, ilk.sonuc.ozet, ilk.sonuc.gunler)
    assert yeni.sonuc.uydu_gunu == date(2024, 7, 14) and yeni.sinir.hausdorffDistance(ilk.sinir) < 1e-7
    cikti = klasor / "geri.pdf"
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(cikti), "")):
        panel.aktar_pdf.trigger()
    assert cikti.read_bytes().startswith(b"%PDF")
    def gorunenler():
        return [k for k in proje.layerTreeRoot().layerOrder()
                if proje.layerTreeRoot().findLayer(k.id()).isVisible() and k.opacity() > 0 and k.name() != "ilgisiz"]

    def tutarli():
        """Panel, etiket ve gerçekten görünen katmanlar aynı şeyi söylüyor."""
        ust = gorunenler()[0].name()
        assert ust in eklenti.etiket.text(), (ust, eklenti.etiket.text())
        assert panel.sonuc_adi.text().replace(" (haritada kapalı)", "") == proje.mapLayer(eklenti.secili).name()

    agac = proje.layerTreeRoot()
    temmuz, mayis = eklenti.secili, next(n for n in eklenti.analizler if n != eklenti.secili)
    u_temmuz, u_mayis = eklenti.analizler[temmuz].uydu, eklenti.analizler[mayis].uydu
    kapat = lambda no: agac.findLayer(no).setItemVisibilityChecked(False)
    ac = lambda no: agac.findLayer(no).setItemVisibilityCheckedParentRecursive(True)
    tutarli()
    # Gizli sonucun grubu listede kapalı görünür; grubu işaretlemek ya da tıklamak o haritayı getirir.
    grup = {no: agac.findLayer(no).parent() for no in (temmuz, mayis)}
    assert grup[temmuz].isVisible() and not grup[mayis].isVisible()
    liste = iface.agac
    for no in (mayis, temmuz):
        liste.setCurrentIndex(liste.node2index(grup[no]))
        assert eklenti.secili == no and grup[no].isVisible()
        tutarli()
    grup[temmuz].setItemVisibilityChecked(False)
    assert panel.sonuc_adi.text().endswith("(haritada kapalı)") and eklenti.etiket.isHidden()
    grup[mayis].setItemVisibilityChecked(True)
    assert eklenti.secili == mayis and not panel.sonuc_adi.text().endswith("kapalı)")
    grup[temmuz].setItemVisibilityChecked(True)
    assert eklenti.secili == temmuz
    tutarli()
    # Yalnız öteki analizin uydu görüntüsü açılınca panel onun sahibini anlatır.
    for no in (temmuz, u_temmuz, mayis):
        kapat(no)
    ac(u_mayis)
    assert eklenti.secili == mayis and eklenti.etiket.text() == proje.mapLayer(u_mayis).name()
    # Üste başka bir sonuç açılınca panel görünene geçer.
    ac(temmuz)
    assert eklenti.secili == temmuz
    tutarli()
    # Elle verilen saydamlık, ad değişince veya ilgisiz katman gelince bozulmaz.
    eklenti._sec(temmuz)
    panel.saydamlik.setValue(100)
    proje.mapLayer(temmuz).setOpacity(0.45)
    proje.mapLayer(mayis).setName("Mayıs haritası")
    proje.addMapLayer(QgsVectorLayer("Point", "ilgisiz", "memory"))
    assert proje.mapLayer(temmuz).opacity() == 0.45
    panel.saydamlik.setValue(50)
    assert abs(proje.mapLayer(temmuz).opacity() - 0.225) < 1e-6
    panel.saydamlik.setValue(100)
    assert proje.mapLayer(temmuz).opacity() == 0.45
    proje.mapLayer(temmuz).setOpacity(1)
    # Kullanıcının QGIS'ten verdiği saydamlık: tam saydam harita "ekranda" sayılmaz, kaydırıcı onu ezmez.
    proje.mapLayer(temmuz).setOpacity(0)
    assert eklenti.etiket.text() == proje.mapLayer(u_temmuz).name() == panel.gorunen_yazi.text()[9:]
    proje.mapLayer(temmuz).setOpacity(1)
    assert eklenti.etiket.text() == proje.mapLayer(temmuz).name()
    panel.saydamlik.setValue(50)
    proje.mapLayer(temmuz).setOpacity(0.8)
    assert panel.saydamlik.value() == 100
    panel.saydamlik.setValue(0)
    assert proje.mapLayer(temmuz).opacity() == 0
    panel.saydamlik.setValue(100)
    assert proje.mapLayer(temmuz).opacity() == 0.8
    proje.mapLayer(temmuz).setOpacity(1)
    # İki sonuç karşılaştırılırken de kapatılıp açılan harita öne gelir; kutucukla da grupla da.
    eklenti._sec(temmuz)
    panel.alttaki.setCurrentIndex(panel.alttaki.findData(mayis))
    panel.alttaki.activated.emit(panel.alttaki.currentIndex())
    dugum = agac.findLayer(temmuz)
    for hedef in (dugum, dugum.parent()):
        panel.saydamlik.setValue(0)
        assert eklenti.etiket.text() == proje.mapLayer(mayis).name()
        hedef.setItemVisibilityChecked(False)
        assert eklenti.etiket.text() == proje.mapLayer(mayis).name()
        hedef.setItemVisibilityChecked(True)
        assert eklenti.etiket.text() == proje.mapLayer(temmuz).name() == gorunenler()[0].name()
    # Kaydırıcı bir uçtayken yalnız adı yazan harita çizilir; öteki, alanı daha büyük olsa da karışmaz.
    def cizilen():
        return {k for k in (temmuz, mayis) if agac.findLayer(k).isVisible() and proje.mapLayer(k).opacity() > 0}
    for oran, beklenen in ((100, {temmuz}), (60, {temmuz, mayis}), (0, {mayis}), (100, {temmuz})):
        panel.saydamlik.setValue(oran)
        assert cizilen() == beklenen, (oran, cizilen())
        assert panel.aktarilan.text() == proje.mapLayer(temmuz).name()
    kopya = proje.mapLayer(mayis).clone()  # gizlenen haritanın kopyası tam görünür
    proje.addMapLayer(kopya)
    assert kopya.opacity() == 1
    proje.removeMapLayer(kopya.id())
    eklenti._sec(temmuz)
    panel.saydamlik.setValue(100)
    # Harita başka yere kaydırılınca etiket kalkar, panel haritanın görünüm dışında olduğunu yazar.
    kapsam = iface.tuval.extent()
    iface.tuval.setExtent(QgsRectangle(0, 0, 1000, 1000))
    assert eklenti.etiket.isHidden() and panel.gorunen_yazi.text().startswith("Görünümün dışında: ")
    iface.tuval.setExtent(kapsam)
    assert not eklenti.etiket.isHidden() and panel.gorunen_yazi.text().startswith("Ekranda: ")
    panel.alttaki.setCurrentIndex(panel.alttaki.findData(u_temmuz))
    panel.alttaki.activated.emit(panel.alttaki.currentIndex())
    # Alan değişince görünen sonucun başka alana ait olduğu yazılır; aynı alana dönünce kalkar.
    assert panel.alan_notu.isHidden()
    alan = eklenti.sinir, eklenti.halka, eklenti.hektar
    uzak = QgsGeometry(alan[0])
    uzak.translate(1, 0)
    eklenti.sinir = uzak
    eklenti._alani_goster()
    assert not panel.alan_notu.isHidden() and "başka bir alana ait" in panel.alan_notu.text()
    panel.komut.setText("Temmuz 2024 NDVI")
    # "Başlatın" yalnız düğmeye basılabiliyorken denir.
    for degistir, geri in ((lambda: panel.calisma(True), lambda: panel.calisma(False)),
                           (lambda: panel.komut.clear(), lambda: panel.komut.setText("Temmuz 2024 NDVI"))):
        degistir()
        assert not panel.baslat.isEnabled() and panel.alan_notu.text().endswith(").")
        geri()
        assert panel.baslat.isEnabled() and panel.alan_notu.text().endswith("başlatın.")
    # Uzun not paneli genişletmez.
    assert panel.kaydir.widget().minimumSizeHint().width() <= panel.kaydir.minimumWidth()
    eklenti.sinir = None
    eklenti._alani_goster()
    assert panel.alan_notu.isHidden()
    eklenti.sinir, eklenti.halka, eklenti.hektar = alan
    eklenti._alani_goster()
    assert panel.alan_notu.isHidden()
    # Başka yerdeki harita karşılaştırma listesine girmez.
    assert panel.alttaki.findData(mayis) >= 0
    yerinde, eklenti.analizler[mayis].sinir = eklenti.analizler[mayis].sinir, uzak
    eklenti._sec(temmuz)
    assert panel.alttaki.findData(mayis) < 0 and panel.alttaki.findData(u_temmuz) >= 0
    eklenti.analizler[mayis].sinir = yerinde
    eklenti._sec(temmuz)
    assert panel.alttaki.findData(mayis) >= 0
    # Kopya, çoğaltıldığı katmanın kendi saydamlığını alır: soluk haritanınki 1, saydam kopyanınki 0.
    def cogalt(katman):
        kopya = katman.clone()
        proje.addMapLayer(kopya, False)
        assert kopya.customProperty("indeks_haritasi/saydamlik") is None
        return kopya
    panel.saydamlik.setValue(0)
    birinci = cogalt(proje.mapLayer(temmuz))
    assert birinci.opacity() == 1 and proje.mapLayer(temmuz).opacity() == 0
    birinci.setOpacity(0)
    ikinci = cogalt(birinci)
    assert ikinci.opacity() == 0
    proje.removeMapLayers([birinci.id(), ikinci.id()])
    eklenti._sec(temmuz)
    panel.saydamlik.setValue(100)
    assert proje.mapLayer(temmuz).customProperty("indeks_haritasi/saydamlik") is None
    # Kapatılıp yeniden açılan harita ekrana döner, uydu görüntüsünün altında kalmaz.
    kapat(temmuz)
    assert eklenti.etiket.text() == proje.mapLayer(u_temmuz).name()
    ac(temmuz)
    assert panel.saydamlik.value() == 100 and eklenti.etiket.text() == proje.mapLayer(temmuz).name()
    # Uydu görüntüsünün yeni adı listeye ve etikete geçer.
    proje.mapLayer(u_temmuz).setName("Fotoğraf")
    panel.saydamlik.setValue(0)
    assert panel.alttaki.currentText() == "Fotoğraf" and eklenti.etiket.text() == "Fotoğraf"
    # Karşılaştırılan görüntü bu ölçekte çizilmiyorsa harita görünmez kalmaz.
    uydu = proje.mapLayer(u_temmuz)
    uydu.setMinimumScale(2)
    uydu.setMaximumScale(1)
    uydu.setScaleBasedVisibility(True)
    iface.tuval.scaleChanged.emit(iface.tuval.scale())
    assert proje.mapLayer(temmuz).opacity() == 1 and panel.saydamlik.value() == 100
    assert eklenti.etiket.text() == proje.mapLayer(temmuz).name()
    uydu.setScaleBasedVisibility(False)
    iface.tuval.scaleChanged.emit(iface.tuval.scale())
    panel.saydamlik.setValue(0)
    # Soluk katmanın kopyası görünür olur ve kendi analizini taşır; ortak görüntü silinince gizlenmez.
    assert proje.mapLayer(temmuz).opacity() == 0
    kopya = proje.mapLayer(temmuz).clone()
    proje.addMapLayer(kopya)
    assert kopya.opacity() == 1 and kopya.id() in eklenti.analizler
    ac(u_temmuz)
    proje.removeMapLayer(kopya.id())
    assert agac.findLayer(u_temmuz).isVisible() and eklenti.secili in eklenti.analizler
    tutarli()
    # İki harita karşılaştırılırken üstteki silinince kalanın seçili uydu görüntüsü de açılır.
    ikinci = proje.mapLayer(temmuz).clone()
    proje.addMapLayer(ikinci)
    eklenti.analizler[mayis].alt = eklenti.analizler[mayis].uydu
    eklenti.analizler[ikinci.id()].alt = mayis
    eklenti._sec(ikinci.id())
    panel.saydamlik.setValue(50)
    assert {k.id() for k in gorunenler()} == {ikinci.id(), mayis}
    proje.removeMapLayer(ikinci.id())
    assert eklenti.secili == mayis and {k.id() for k in gorunenler()} == {mayis, eklenti.analizler[mayis].uydu}
    tutarli()
    # Alttaki silinince de öyle.
    ikinci = proje.mapLayer(temmuz).clone()
    proje.addMapLayer(ikinci)
    eklenti.analizler[mayis].alt = ikinci.id()
    eklenti._sec(mayis)
    panel.saydamlik.setValue(50)
    assert {k.id() for k in gorunenler()} == {ikinci.id(), mayis}
    proje.removeMapLayer(ikinci.id())
    assert eklenti.secili == mayis and {k.id() for k in gorunenler()} == {mayis, eklenti.analizler[mayis].uydu}
    tutarli()
    # Görünmeyen, üstteki sonucu silmek ekrandaki haritayı değiştirmez.
    eklenti._sec(temmuz)
    kapat(temmuz)
    grup[mayis].setItemVisibilityChecked(False)
    ucuncu = proje.mapLayer(mayis).clone()
    proje.addMapLayer(ucuncu, False)
    agac.insertLayer(0, ucuncu)
    eklenti._sec(ucuncu.id())
    kapat(ucuncu.id())
    grup[mayis].setItemVisibilityChecked(False)
    ac(temmuz)
    ekranda = [k.id() for k in gorunenler()]
    proje.removeMapLayer(ucuncu.id())
    assert [k.id() for k in gorunenler()] == ekranda and eklenti.secili == temmuz
    # Başka katmanın stiliyle gelen kayıt kabul edilmez.
    iki = proje.mapLayer(mayis).customProperty("indeks_haritasi/analiz")
    proje.mapLayer(mayis).setCustomProperty(
        "indeks_haritasi/analiz", proje.mapLayer(temmuz).customProperty("indeks_haritasi/analiz"))
    eklenti._geri_yukle()
    assert list(eklenti.analizler) == [temmuz]
    proje.mapLayer(mayis).setCustomProperty("indeks_haritasi/analiz", iki)
    eklenti._geri_yukle()
    assert len(eklenti.analizler) == 2
    # Dosyası değiştirilen uydu görüntüsü rapora girmez, dosyası değiştirilen harita analizini bırakır.
    uydu.setDataSource(eklenti.analizler[mayis].sonuc.uydu, uydu.name(), "gdal")
    assert eklenti._uydu(eklenti.analizler[temmuz]) is None
    proje.mapLayer(temmuz).setDataSource(eklenti.analizler[mayis].sonuc.yol, "başka", "gdal")
    assert list(eklenti.analizler) == [mayis] and eklenti.secili == mayis
    # Köşesi komşusunun üstüne sürüklenmiş alanda yinelenen nokta kalmaz (arama servisi reddediyor).
    ikiz = [QgsPointXY(*n) for n in ((3338000, 4865000), (3339000, 4865000), (3339000, 4865000),
                                     (3339000, 4866000), (3338000, 4865000))]
    assert eklenti._alan_kaydet(QgsGeometry.fromPolygonXY([ikiz]))
    noktalar = eklenti.sinir.asPolygon()[0]
    assert all(a != b for a, b in zip(noktalar, noktalar[1:]))
    # Son haritayı silince görüntüsü de paneldeki sonucu da kalmaz.
    proje.removeMapLayer(mayis)
    assert not eklenti.analizler and panel.sonuc_kutusu.isHidden() and eklenti.etiket.isHidden()
    # Analiz sürerken yeni proje: panel hemen kullanılabilir, eski görev bir şey göstermez.
    assert eklenti._alan_kaydet(eklenti.kare._kare(QgsPointXY(3338584, 4865442)))
    sahte.kip = "bekle"
    panel.komut.setText("Nisan 2024 NDVI")
    QTest.keyClick(panel.komut, Qt.Key.Key_Return)
    eski = eklenti.gorev
    assert eski is not None
    proje.clear()
    assert eklenti.gorev is None and panel.islem.currentIndex() == 0 and not panel.sonuc.text()
    bekle(lambda: not eklenti._birakilan)
    assert not panel.sonuc.text() and not proje.mapLayers()
    sahte.kip = "normal"
    eklenti.unload()
    iface.pencere.close()
    iface.pencere.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def main():
    baslangic = time.monotonic()
    with TemporaryDirectory() as gecici:
        if sys.platform == "darwin":
            QgsApplication.setPrefixPath(str(Path(sys.executable).parents[2]), True)
        app = QgsApplication([], True, gecici)
        app.initQgis()
        gdal.UseExceptions()
        try:
            cumle_testi()
            sahte = SahteHesap()
            with patch.object(hesap, "hesapla", sahte, create=True):
                panel_testi(Path(gecici), sahte)
                # Deneme haritaları kullanıcının Belgeler klasörüne yazılmasın.
                with patch.object(QStandardPaths, "writableLocation", return_value=gecici):
                    kayit_testi(Path(gecici), sahte)
                    zincir_testi(Path(gecici), sahte)
        finally:
            QgsProject.instance().clear()
            app.exitQgis()
    print(f"QGIS {Qgis.QGIS_VERSION} panel testi geçti ({time.monotonic()-baslangic:.1f} sn).")


if __name__ == "__main__":
    main()
