"""testler/qgis_python.sh -m unittest testler/test_rapor.py"""

import csv
import errno
import os
import re
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from osgeo import gdal, osr
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor, QImage, QPalette
from qgis.PyQt.QtTest import QTest
from qgis.PyQt.QtWidgets import QToolTip
from qgis.core import (
    QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry,
    QgsProject, QgsRasterLayer,
)

from sentence_to_map import grafik, rapor, stil
from sentence_to_map.cekirdek import komut
from sentence_to_map.panel import INDEKS_NOTU, istek_yaz


_DONEMLER = {
    "gunluk": (date(2024, 6, 5), date(2024, 6, 5)),
    "aylik": (date(2024, 6, 1), date(2024, 6, 30)),
    "mevsimlik": (date(2024, 6, 1), date(2024, 8, 31)),
    "yillik": (date(2024, 1, 1), date(2024, 12, 31)),
    "aralik": (date(2024, 5, 20), date(2024, 8, 16)),
}


def _ornek(mod, indeks="NDVI"):
    ilk, son = _DONEMLER[mod]
    gunluk = mod == "gunluk"
    istek = SimpleNamespace(indeks=indeks, baslangic=ilk, bitis=son, mod=mod,
                            tek_gun=gunluk, varsayilan=())
    tarihler = [ilk + timedelta(days=1)] if gunluk else [
        ilk + timedelta(days=n) for n in range(0, (son - ilk).days + 1, 8)
        if (ilk + timedelta(days=n)).month != 7
    ]
    deger = dict(ortanca=.51, ortalama=.48, p10=-.1, p90=.7)
    ozet = SimpleNamespace(**deger, std=.13, min=-.3, maks=.9,
                           kenarlar=[i / 20 for i in range(-20, 21)], sayilar=list(range(40)))
    gunler = [SimpleNamespace(**deger, std=.13, tarih=t, gecerli_yuzde=97 if i == 0 else 50)
              for i, t in enumerate(tarihler)]
    aylar, eksik = [], []
    if mod in ("mevsimlik", "yillik", "aralik"):
        eksik = [date(2024, 7, 1)]
        for ay in sorted({t.replace(day=1) for t in tarihler}):
            adet = sum(t.month == ay.month for t in tarihler)
            aylar.append(SimpleNamespace(**deger, ay=ay, gun_sayisi=adet, gecerli_yuzde=98))
    sonuc = SimpleNamespace(ozet=ozet, tarihler=tarihler, gunler=gunler, aylar=aylar,
                            eksik_aylar=eksik, atilan_aylar=[], tutarsizlik=False, gecerli_yuzde=98.25, uydu_gunu=tarihler[0],
                            yol="", uydu="", okunamayan=[], neden="",
                            su_yuzde=56.6 if indeks == "NDWI" else None)
    return istek, sonuc


def _raster(yol, uydu):
    bantlar = (180, 125, 71) if uydu else (.9,)
    tur = gdal.GDT_Byte if uydu else gdal.GDT_Float32
    veri = gdal.GetDriverByName("GTiff").Create(str(yol), 40, 40, len(bantlar), tur)
    veri.SetGeoTransform((500000, 10, 0, 4200000, 0, -10))
    crs = osr.SpatialReference()
    crs.ImportFromEPSG(32635)
    veri.SetProjection(crs.ExportToWkt())
    for i, deger in enumerate(bantlar, 1):
        veri.GetRasterBand(i).Fill(deger)
    veri = None
    katman = QgsRasterLayer(str(yol), yol.stem)
    if uydu:
        stil.gercek_renk(katman)
    else:
        stil.uygula(katman, "NDVI")
    return katman


class RaporTesti(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gecici = TemporaryDirectory()
        cls.klasor = Path(cls.gecici.name) / "Ölçüm ığüş"
        cls.klasor.mkdir()
        if sys.platform == "darwin":
            QgsApplication.setPrefixPath(str(Path(sys.executable).parents[2]), True)
        cls.app = QgsApplication([], True, cls.gecici.name)
        cls.app.initQgis()
        gdal.UseExceptions()
        cls.harita = _raster(cls.klasor / "İndeks.tif", False)
        cls.uydu = _raster(cls.klasor / "Görüntü.tif", True)
        cls.proje = QgsProject.instance()
        cls.proje.addMapLayers([cls.harita, cls.uydu])
        cls.harita.setOpacity(.15)
        cls.proje.layerTreeRoot().findLayer(cls.harita.id()).setItemVisibilityChecked(False)
        cls.sinir = QgsGeometry.fromRect(cls.harita.extent())
        cls.sinir.transform(QgsCoordinateTransform(
            cls.harita.crs(), QgsCoordinateReferenceSystem("EPSG:4326"), cls.proje))

    @classmethod
    def tearDownClass(cls):
        cls.proje.clear()
        cls.app.exitQgis()
        cls.gecici.cleanup()

    def _durum(self):
        kok = self.proje.layerTreeRoot()
        return (self.harita.opacity(), self.uydu.opacity(), self.harita.renderer().opacity(),
                [k.id() for k in kok.layerOrder()], [k.id() for k in kok.checkedLayers()],
                self.proje.layoutManager().layouts(), self.sinir.asWkt(), self.proje.isDirty())

    def test_bes_mod_ve_katmanlar(self):
        for mod, indeks in zip(_DONEMLER, ("NDVI", "NDVI", "NDWI", "NBR", "NDVI")):
            with self.subTest(mod=mod):
                istek, sonuc = _ornek(mod, indeks)
                stil.uygula(self.harita, indeks)
                self.harita.setOpacity(.15)
                uydu = None if mod == "gunluk" else self.uydu
                once = self._durum()
                arg = (istek, sonuc, 16., self.harita, uydu, self.sinir)
                pdf = self.klasor / "Çıktı.pdf"
                png = self.klasor / "Çıktı.png"
                rapor.pdf_yaz(pdf, *arg)
                veri = pdf.read_bytes()
                self.assertTrue(veri.startswith(b"%PDF-") and veri.strip().endswith(b"%%EOF"))
                self.assertEqual(len(re.findall(rb"/Type\s*/Page\b", veri)), 1)
                rapor.png_yaz(png, *arg)
                resim = QImage(str(png))
                self.assertEqual(resim.size(), QSize(1654, 2339))
                self.assertEqual(resim.dotsPerMeterX(), 7874)
                self.assertEqual(self._durum(), once)
                if indeks == "NDVI":
                    # Görünürlüğü kapalı ve saydam kaynak, çıktıda tam koyu yeşil.
                    renk = resim.pixelColor(449 if uydu else 827, 600)
                    self.assertLess(renk.red(), 10)
                    self.assertAlmostEqual(renk.green(), 85, delta=2)
                if uydu:
                    self.assertEqual(resim.pixelColor(1205, 600).name(), "#b47d47")

    def test_csv(self):
        yol = self.klasor / "Özet.csv"
        for mod in _DONEMLER:
            with self.subTest(mod=mod):
                istek, sonuc = _ornek(mod)
                rapor.csv_yaz(yol, istek, sonuc, 16)
                self.assertTrue(yol.read_bytes().startswith(b"\xef\xbb\xbf"))
                with yol.open(encoding="utf-8-sig", newline="") as f:
                    baslik, *satirlar = csv.reader(f, delimiter=";")
                self.assertEqual(";".join(baslik), "tur;baslangic;bitis;ortanca;ortalama;std;"
                                 "p10;p90;gecerli_yuzde;gun_sayisi;indeks;alan_km2;"
                                 "merkez_enlem;merkez_boylam;kaynak;grafikte")
                self.assertEqual([s[0] for s in satirlar], ["harita"] +
                                 ["ay"] * len(sonuc.aylar) + ["gun"] * len(sonuc.gunler))
                self.assertTrue(all(len(s) == 16 for s in satirlar))
                self.assertEqual(satirlar[-1][10:], [
                    "NDVI", "0,1600", "", "", "Sentinel-2 L2A, Earth Search", "evet"])
                self.assertEqual({s[15] for s in satirlar if s[0] != "gun"}, {""})
                self.assertEqual(satirlar[0][8], "98,250000")
                self.assertEqual(satirlar[-1][6], "-0,100000")
                if mod == "aralik":
                    self.assertEqual(satirlar[1][1:3], ["2024-05-20", "2024-05-31"])
                    self.assertEqual(satirlar[1][5], "")
                    self.assertEqual(satirlar[3][2], "2024-08-16")
                if istek.tek_gun:
                    self.assertEqual(satirlar[0][1:3], ["2024-06-06"] * 2)

    def test_csv_tek_ay_yinelenmez(self):
        """Bir ayın içinde kalan dönemde ay satırı, harita satırının aynısı olurdu."""
        istek, sonuc = _ornek("aralik")
        sonuc.aylar = sonuc.aylar[:1]
        yol = self.klasor / "TekAy.csv"
        rapor.csv_yaz(yol, istek, sonuc, 16)
        turler = [s.split(";")[0] for s in yol.read_text(encoding="utf-8-sig").splitlines()[1:]]
        self.assertEqual(turler, ["harita"] + ["gun"] * len(sonuc.gunler))

    def test_csv_yer_grafik_ve_su(self):
        yol = self.klasor / "Su.csv"
        istek, sonuc = _ornek("aylik", "NDWI")
        sonuc.gunler[0].gecerli_yuzde = 49.99
        rapor.csv_yaz(yol, istek, sonuc, 5089, self.sinir)
        with yol.open(encoding="utf-8-sig", newline="") as f:
            harita, *gunler = csv.DictReader(f, delimiter=";")
        merkez = self.sinir.centroid().asPoint()
        for s in (harita, *gunler):
            self.assertAlmostEqual(float(s["merkez_enlem"].replace(",", ".")), merkez.y(), places=5)
            self.assertAlmostEqual(float(s["merkez_boylam"].replace(",", ".")), merkez.x(), places=5)
            self.assertEqual(s["alan_km2"], "50,8900")
        self.assertEqual([s["grafikte"] for s in gunler], ["hayir"] + ["evet"] * (len(gunler) - 1))
        su = [float(harita[ad].replace(",", ".")) for ad in ("su_alani_km2", "su_yuzde", "gecerli_yuzde")]
        self.assertAlmostEqual(su[0], 50.89 * su[2] / 100 * su[1] / 100, places=2)
        self.assertEqual({s["su_alani_km2"] + s["su_yuzde"] for s in gunler}, {""})

    def _yazilar(self, mod, indeks, **ek):
        """Raporda kısaltılmadan yer alan bütün yazılar."""
        istek, sonuc = _ornek(mod, indeks)
        vars(sonuc).update(ek)
        stil.uygula(self.harita, indeks)
        yazilar, asil = [], rapor._yaz

        def yaz(p, x, y, en, metin, boy=32, kalin=False, *a, **k):
            asil(p, x, y, en, metin, boy, kalin, *a, **k)
            self.assertLessEqual(p.fontMetrics().horizontalAdvance(metin), en - 2, metin)
            yazilar.append(metin)
        with patch.object(rapor, "_yaz", yaz):
            rapor.png_yaz(self.klasor / "Yazı.png", istek, sonuc, 5089, self.harita, None, self.sinir)
        return yazilar

    def test_rapor_yazilari(self):
        for mod, indeks, baslik in (
            ("yillik", "NBR", "Yangın izi (NBR) – 2024"),
            ("mevsimlik", "NDWI", "Su (NDWI) – Yaz 2024"),
            ("aylik", "NDVI", "Bitki yeşilliği (NDVI) – Haziran 2024"),
            ("gunluk", "NBR", "Yangın izi (NBR) – 6 Haziran 2024"),
            ("aralik", "NDVI", "Bitki yeşilliği (NDVI) – 20 Mayıs 2024 – 16 Ağustos 2024"),
        ):
            with self.subTest(mod=mod, indeks=indeks):
                yazilar = self._yazilar(mod, indeks)
                self.assertIn(baslik, yazilar)
                self.assertIn(INDEKS_NOTU[indeks], yazilar)
                self.assertEqual("Eksik aylar: 07.2024" in yazilar, mod in ("yillik", "mevsimlik"))
                self.assertEqual(any("özet sayılara dahildir" in m for m in yazilar), indeks != "NDWI")
                self.assertEqual("Su olabilecek alan: 28,3 km² (geçerli alanın %56,6'sı, NDWI > 0)" in yazilar,
                                 indeks == "NDWI")

    def test_on_iki_eksik_ay_sigar(self):
        self._yazilar("yillik", "NDWI", eksik_aylar=[date(2024, a, 1) for a in range(1, 13)], atilan_aylar=[], tutarsizlik=False)

    def test_su_eki(self):
        for yuzde, son in ((0., "%0,0'ı"), (100., "%100,0'ı"), (12.34, "%12,3'ü"), (5.9, "%5,9'u")):
            sonuc = SimpleNamespace(su_yuzde=yuzde, gecerli_yuzde=100.)
            self.assertIn(son, rapor.su_yaz(sonuc, 100))

    def test_yazilan_ad_geri_okunur(self):
        for ilk, son in ((date(2024, 7, 15),) * 2, (date(2025, 12, 1), date(2025, 12, 31)),
                         (date(2025, 12, 1), date(2026, 2, 28)), (date(2024, 3, 1), date(2024, 5, 31)),
                         (date(2024, 6, 1), date(2024, 8, 31)), (date(2024, 9, 1), date(2024, 11, 30)),
                         (date(2026, 12, 1), date(2027, 2, 28)), (date(2024, 1, 1), date(2024, 12, 31)),
                         (date(2024, 7, 3), date(2024, 7, 15)), (date(2025, 12, 5), date(2026, 1, 7))):
            for indeks in ("NDVI", "NBR", "NDWI"):
                bugun = date(2026, 12, 25)
                istek = komut.istek_kur(indeks, komut.mod_bul(ilk, son), ilk, son, bugun)
                with self.subTest(ad=istek_yaz(istek)):
                    self.assertEqual(komut.coz(istek_yaz(istek), bugun), istek)

    def test_cizilmeyen_gunler_ve_soluk_noktalar(self):
        for mod in ("aylik", "yillik"):
            istek, sonuc = _ornek(mod)
            self.assertEqual(grafik._not(istek, sonuc), "")
            for g in sonuc.gunler[1:3]:
                g.gecerli_yuzde = 49.
            self.assertEqual(grafik._not(istek, sonuc),
                             "Alanın yarısından azı görülen 2 gün çizilmedi.")
            self.assertEqual(grafik._baslik(istek, True), "Yeşillik (NDVI), gün gün: alanın orta değeri")
            yol = self.klasor / "Soluk.png"
            grafik.png_yaz(yol, istek, sonuc)
            resim = QImage(str(yol))
            koyu = any(resim.pixelColor(x, y).name() == "#006d65"
                       for x in range(0, 1600, 2) for y in range(200, 820, 2))
            self.assertEqual(koyu, mod == "aylik")
        self.assertEqual(grafik._not(*_ornek("gunluk")), "")

    def test_panel_tek_nokta_ve_bos_seri(self):
        w = grafik.Grafik()
        w.resize(240, 170)
        istek, sonuc = _ornek("aylik")
        sonuc.gunler = sonuc.gunler[:2]
        sonuc.gunler[0].gecerli_yuzde = 49.99
        w.goster(istek, sonuc)
        w.show()
        self.app.processEvents()
        self.assertEqual(len(w._noktalar), 1)
        nokta, gun = w._noktalar[0]
        self.assertEqual(gun.gecerli_yuzde, 50)
        QTest.mouseMove(w, nokta.toPoint())
        self.assertIn("orta değer 0,510", QToolTip.text())
        for zemin, yazi in (("#fafafa", "#111111"), ("#202020", "#eeeeee")):
            palet = w.palette()
            palet.setColor(QPalette.ColorRole.Base, QColor(zemin))
            palet.setColor(QPalette.ColorRole.Text, QColor(yazi))
            w.setPalette(palet)
            sonuc.gunler = []
            w.goster(istek, sonuc)
            bos = w.grab().toImage()
            self.assertEqual(bos.pixelColor(1, 1).name(), zemin)
            w.temizle()
            self.assertNotEqual(w.grab().toImage(), bos)
            self.assertEqual(w._noktalar, [])
        w.close()

    def test_eksik_ay_ve_uzun_baslik(self):
        istek, sonuc = _ornek("yillik")
        istek.indeks = "Çok uzun başlık " * 70
        yol = self.klasor / "Dağılım.png"
        grafik.png_yaz(yol, istek, sonuc)
        resim = QImage(str(yol))
        self.assertEqual(resim.size(), QSize(1600, 900))
        # Temmuzda turuncu ay çizgisi kesilir, mayıs ile haziran arasında sürer.
        # Gün noktaları çizginin üstünde durduğu için tek sütuna değil, aralığa bakılır.
        def cizgi_var(bas, son):
            return any(resim.pixelColor(x, y).name() == "#b05115" for x in range(bas, son) for y in range(200, 800))
        self.assertTrue(cizgi_var(695, 735))
        self.assertFalse(cizgi_var(860, 900))
        rapor.pdf_yaz(self.klasor / "Uzun.pdf", istek, sonuc, 16, self.harita, None, self.sinir)

    def test_yazilamayan_klasor(self):
        istek, sonuc = _ornek("gunluk")
        klasor = self.klasor / "Salt okunur"
        klasor.mkdir(mode=0o555)
        try:
            for yaz, ek in ((grafik.png_yaz, ()), (rapor.csv_yaz, (16,)),
                            (rapor.pdf_yaz, (16, self.harita, None, self.sinir)),
                            (rapor.png_yaz, (16, self.harita, None, self.sinir))):
                with self.assertRaises(rapor.YazmaHatasi):
                    yaz(klasor / "çıktı", istek, sonuc, *ek)
            self.assertFalse(list(klasor.iterdir()))
        finally:
            klasor.chmod(0o755)

    def test_disk_dolu(self):
        yol = self.klasor / "Eski.png"
        yol.write_bytes(b"ilk")
        once = set(self.klasor.iterdir())
        with patch.object(rapor, "_png", side_effect=OSError(errno.ENOSPC, "disk dolu")):
            with self.assertRaises(rapor.YazmaHatasi):
                grafik.png_yaz(yol, *_ornek("gunluk"))
        self.assertEqual(yol.read_bytes(), b"ilk")
        self.assertEqual(set(self.klasor.iterdir()), once)

    @unittest.skipUnless(os.name == "posix", "POSIX dosya kilidi")
    def test_kilitli_dosya(self):
        import fcntl
        yol = self.klasor / "Açık.csv"
        with yol.open("wb") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            with self.assertRaises(rapor.YazmaHatasi):
                rapor.csv_yaz(yol, *_ornek("gunluk"), 16)
        self.assertEqual(yol.read_bytes(), b"")
