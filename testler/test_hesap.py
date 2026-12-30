"""Hesabın ağa çıkmayan testleri: küçük yerel tif'ler ve sahte arama sonucu.

testler/qgis_python.sh -m unittest discover -s testler -p "test_hesap.py"
"""

import errno
import itertools
import json
import os
import socket
import sys
import tempfile
import threading
import time
import tracemalloc
import unittest
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np
from osgeo import gdal, ogr, osr

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sentence_to_map"))
from cekirdek import hesap, stac
from cekirdek.komut import ARALIK, AYLIK, GUNLUK, MEVSIMLIK, YILLIK, Istek as _Istek

BUGUN = date(2026, 12, 25)
SOL, UST = 500000, 4200000  # EPSG:32635 deneme karosunun köşesi


def Istek(indeks, baslangic, bitis, mod=ARALIK):
    return _Istek(indeks, baslangic, bitis, mod)


TEMMUZ = Istek("NDVI", date(2024, 7, 1), date(2024, 7, 31), AYLIK)
YAZ = Istek("NDVI", date(2024, 6, 1), date(2024, 8, 31), MEVSIMLIK)
YIL_SINIRI = date(2024, 1, 1), date(2024, 12, 31)
YIL = Istek("NDVI", *YIL_SINIRI, YILLIK)


def tek(indeks, gun):
    return Istek(indeks, gun, gun, GUNLUK)


def srs(epsg):
    s = osr.SpatialReference()
    s.ImportFromEPSG(epsg)
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s


def poligon(noktalar, epsg=32635):
    """UTM köşelerinden boylam-enlem GeoJSON poligonu."""
    cevir = osr.CoordinateTransformation(srs(epsg), srs(4326))
    halka = [list(cevir.TransformPoint(x, y)[:2]) for x, y in noktalar]
    return {"type": "Polygon", "coordinates": [halka + halka[:1]]}


def kutu(sol, alt, sag, ust, epsg=32635):
    return poligon([(sol, alt), (sag, alt), (sag, ust), (sol, ust)], epsg)


# Köşeler piksel kenarlarının biraz dışında: tam 10 x 10 piksel (10 m).
ALAN = kutu(SOL + 39, UST - 141, SOL + 141, UST - 39)


class HesapTesti(unittest.TestCase):
    def setUp(self):
        gecici = tempfile.TemporaryDirectory()
        self.addCleanup(gecici.cleanup)
        self.klasor = Path(gecici.name)
        self.cikti = str(self.klasor / "harita.tif")
        self.sahneler, self.atilan, self.sayac = [], set(), itertools.count()
        for ad, deger in (("_bugun", lambda: BUGUN), ("_OKUMA_BEKLEMELERI", (0, 0))):
            yama = mock.patch.object(hesap, ad, deger)
            yama.start()
            self.addCleanup(yama.stop)
        yama = mock.patch.object(stac, "ara", self.sahte_ara)
        yama.start()
        self.addCleanup(yama.stop)

    def sahte_ara(self, sinir, baslangic, bitis, getir=None, iptal=None):
        self.donem = (baslangic, bitis)
        sonuc = stac.Sahneler(s for s in self.sahneler if baslangic <= s.tarih <= bitis)
        sonuc.atilan = frozenset(t for t in self.atilan if baslangic <= t <= bitis)
        return sonuc

    def tif(self, dizi, coz, sol=SOL, ust=UST, epsg=32635):
        dizi = np.asarray(dizi)
        yol = str(self.klasor / f"{next(self.sayac)}.tif")
        tur = gdal.GDT_Byte if dizi.dtype == np.uint8 else gdal.GDT_UInt16
        veri = gdal.GetDriverByName("GTiff").Create(yol, dizi.shape[1], dizi.shape[0], 1, tur)
        veri.SetGeoTransform((sol, coz, 0, ust, 0, -coz))
        veri.SetProjection(srs(epsg).ExportToWkt())
        veri.GetRasterBand(1).SetNoDataValue(0)
        veri.GetRasterBand(1).WriteArray(dizi)
        veri.FlushCache()
        return yol

    def sahne(self, gun, bantlar, scl=4, bulut=0.0, ofset=0.0, coz=10, n=40, sol=SOL, ust=UST,
              epsg=32635, karo="35SMC", gecis=""):
        """n x n piksellik karo; bant ve SCL değerleri sayı veya dizi olabilir."""
        def dizi(deger, boy, tur):
            return np.broadcast_to(np.asarray(deger, tur), (boy, boy)).copy()

        scl_boy = n * coz // 20
        varliklar = {b: self.tif(dizi(d, n, np.uint16), coz, sol, ust, epsg)
                     for b, d in bantlar.items()}
        varliklar["scl"] = self.tif(dizi(scl, scl_boy, np.uint8), 20, sol, ust, epsg)
        s = stac.Sahne(f"{karo}-{gun}-{gecis}", gun, bulut, varliklar, dict.fromkeys(bantlar, ofset),
                       dict.fromkeys(bantlar, 0.0001), karo, epsg, gecis)
        self.sahneler.append(s)
        return s

    def ndvi(self, gun, deger, **ek):
        """Tam olarak verilen NDVI'yi üreten sahne."""
        dn = 5000 * (1 + np.asarray(deger)), 5000 * (1 - np.asarray(deger))
        return self.sahne(gun, {"nir": np.rint(dn[0]), "red": np.rint(dn[1])}, **ek)

    def hesapla(self, istek=TEMMUZ, sinir=ALAN, **ek):
        return hesap.hesapla(istek, sinir, self.cikti, **ek)

    def oku(self):
        veri = gdal.Open(self.cikti)
        dizi = veri.ReadAsArray()
        return np.where(dizi == -9999, np.nan, dizi)

    def kalinti_yok(self):
        self.assertFalse(os.path.exists(self.cikti))
        self.assertEqual(list(self.klasor.glob("*.yarim")), [])

    # --- çıktı ve ızgara

    def test_cikti_bicimi_ve_hizalama(self):
        self.ndvi(date(2024, 7, 5), 0.5)
        sonuc = self.hesapla()
        self.assertEqual((sonuc.yol, sonuc.tarihler, sonuc.gecerli_yuzde, sonuc.okunamayan),
                         (self.cikti, [date(2024, 7, 5)], 100.0, []))
        veri = gdal.Open(self.cikti)
        bant = veri.GetRasterBand(1)
        self.assertEqual(veri.RasterCount, 1)
        self.assertEqual(bant.DataType, gdal.GDT_Float32)
        self.assertEqual(bant.GetNoDataValue(), -9999)
        self.assertEqual(bant.GetDescription(), "NDVI")
        self.assertEqual(veri.GetMetadata("IMAGE_STRUCTURE")["COMPRESSION"], "DEFLATE")
        self.assertEqual(veri.GetSpatialRef().GetAuthorityCode(None), "32635")
        x, dx, _, y, _, dy = veri.GetGeoTransform()
        self.assertEqual((x % 10, y % 10, dx, dy), (0, 0, 10, -10))
        # Kutu 1 m taştığı için pencerede birer piksel kenar var, merkezleri dışarıda.
        self.assertEqual((x, y), (SOL + 30, UST - 30))
        dizi = self.oku()
        self.assertEqual(np.isfinite(dizi).sum(), 100)
        np.testing.assert_allclose(dizi[1:11, 1:11], 0.5, atol=1e-6)

    def test_piksel_piksel_kaymaz(self):
        rng = np.random.default_rng(1)
        nir, red = rng.integers(1, 9000, (2, 40, 40))
        self.sahne(date(2024, 7, 5), {"nir": nir, "red": red})
        self.hesapla()
        beklenen = ((nir - red) / (nir + red))[4:14, 4:14]
        np.testing.assert_allclose(self.oku()[1:11, 1:11], beklenen, atol=1e-6)

    def test_uc_indeks(self):
        gun = date(2024, 7, 5)
        self.sahne(gun, {"green": 3000, "nir": 1000, "red": 500})
        self.hesapla(Istek("NDWI", gun, gun))
        self.assertAlmostEqual(np.nanmedian(self.oku()), 0.5, places=6)
        self.hesapla(Istek("NDVI", gun, gun))
        self.assertAlmostEqual(np.nanmedian(self.oku()), 1 / 3, places=6)
        self.sahneler = []
        self.sahne(gun, {"nir08": 1000, "swir22": 3000}, coz=20, n=20)
        self.hesapla(Istek("NBR", gun, gun))
        self.assertAlmostEqual(np.nanmedian(self.oku()), -0.5, places=6)
        x, dx, _, y, _, _ = gdal.Open(self.cikti).GetGeoTransform()
        self.assertEqual((dx, x % 20, y % 20), (20, 0, 0))

    def test_karanlik_su(self):
        """Ofseti kaynakta düşülmüş dosyada kızılötesi 0: su haritasında su, ötekilerde boş."""
        gun = date(2024, 7, 5)
        nir = np.full((40, 40), 1500)
        nir[:, :10] = 0
        yesil = np.full((40, 40), 1000)
        yesil[:8, :10] = 0  # iki bant da 0: ölçüm yok
        self.sahne(gun, {"green": yesil, "nir": nir, "red": 500})
        sonuc = self.hesapla(Istek("NDWI", gun, gun))
        harita = self.oku()
        self.assertGreater(np.count_nonzero(harita == 1), 0)
        self.assertGreater(sonuc.su_yuzde, 0)
        self.assertLess(sonuc.gecerli_yuzde, 100)
        self.hesapla(Istek("NDVI", gun, gun))
        self.assertEqual(np.count_nonzero(self.oku() == -1), 0)
        # Ofseti düşülmemiş dosyada 0, veri yok demektir.
        self.sahneler = []
        self.sahne(gun, {"green": 3000, "nir": np.where(nir, 2500, 0), "red": 1500}, ofset=-0.1)
        self.hesapla(Istek("NDWI", gun, gun))
        self.assertEqual(np.count_nonzero(self.oku() == 1), 0)
        # Aynı dosyada kızılötesi sıfırın biraz altındaysa (DN 979) su haritasında su, NDVI'de boş.
        self.sahneler = []
        self.sahne(gun, {"green": 1015, "nir": np.where(nir, 2500, 979), "red": 1015}, ofset=-0.1)
        self.assertGreater(self.hesapla(Istek("NDWI", gun, gun)).su_yuzde, 0)
        self.assertGreater(np.count_nonzero(self.oku() == 1), 0)
        self.hesapla(Istek("NDVI", gun, gun))
        self.assertEqual(np.count_nonzero(self.oku() == -1), 0)

    def test_su_yuzdesi(self):
        gun = date(2024, 7, 5)
        yesil = np.full((40, 40), 1000)
        yesil[:, :10] = 3000  # NDWI 0,5
        yesil[:6] = 2000  # tam 0: su sayılmaz
        bulut = np.full((20, 20), 4)
        bulut[6:] = 9
        self.sahne(gun, {"green": yesil, "nir": 2000, "red": 500}, scl=bulut)
        for blok in (hesap._BLOK, 7):
            with mock.patch.object(hesap, "_BLOK", blok):
                sonuc = self.hesapla(Istek("NDWI", gun, gun))
            # 10 x 10 pikselin 2 satırı bulutlu, 2 satırı sıfır; kalan 6 satırın 6 sütunu su.
            self.assertAlmostEqual(sonuc.gecerli_yuzde, 80)
            self.assertAlmostEqual(sonuc.su_yuzde, 100 * 36 / 80)
        self.assertIsNone(self.hesapla(Istek("NDVI", gun, gun)).su_yuzde)

    # --- gerçek renkli görüntü

    def renkli(self, gun, deger=(3000, 2000, 1000), nir=6000, **ek):
        return self.sahne(gun, dict(zip(("red", "green", "blue"), deger)) | {"nir": nir}, **ek)

    def test_uydu_goruntusu(self):
        gun = date(2024, 7, 5)
        kirmizi = np.full((40, 40), 3000)
        kirmizi[8, 6] = 300  # tek piksel: kayma olursa yeri değişir
        self.renkli(gun, (kirmizi, 2000, 1000))
        uydu = str(self.klasor / "uydu.tif")
        sonuc = self.hesapla(uydu=uydu)
        self.assertEqual((sonuc.uydu, sonuc.uydu_gunu), (uydu, gun))
        veri = gdal.Open(uydu)
        self.assertEqual((veri.RasterCount, veri.GetRasterBand(1).GetNoDataValue()), (3, 0))
        x, dx, _, y, _, dy = veri.GetGeoTransform()
        self.assertEqual((dx, dy), (10, -10))
        r, g, b = veri.ReadAsArray()
        s, k = round((y - UST) / 10), round((SOL - x) / 10)
        self.assertEqual(np.unique(r).size, 2)
        self.assertEqual(r[8 + s, 6 + k], r.min())
        self.assertEqual(r.max(), 255)
        self.assertTrue((r.max() > g).all() and (g > b).all())
        # Alanın çevresi de görünür, indeks haritası poligonda kalır.
        self.assertGreater(r.size, self.oku().size)

    def test_uydu_nbr_haritasinda_da_10_m(self):
        gun = date(2024, 7, 5)
        s = self.sahne(gun, {"nir08": 1000, "swir22": 3000}, coz=20, n=20)
        for b in ("red", "green", "blue"):
            s.varliklar[b] = self.tif(np.full((40, 40), 1500, np.uint16), 10)
            s.olcek[b], s.ofset[b] = 0.0001, 0.0
        uydu = str(self.klasor / "uydu.tif")
        self.hesapla(Istek("NBR", gun, gun), uydu=uydu)
        self.assertEqual(gdal.Open(uydu).GetGeoTransform()[1], 10)

    def test_uydu_en_acik_gunden(self):
        bulutlu = np.full((20, 20), 4)
        bulutlu[2:5] = 9
        self.renkli(date(2024, 7, 5), scl=bulutlu)
        self.renkli(date(2024, 7, 10))
        self.renkli(date(2024, 7, 15), scl=bulutlu)
        sonuc = self.hesapla(uydu=str(self.klasor / "uydu.tif"))
        self.assertEqual(len(sonuc.tarihler), 3)
        self.assertEqual(sonuc.uydu_gunu, date(2024, 7, 10))

    def test_uydu_okunamazsa_harita_cikar(self):
        s = self.renkli(date(2024, 7, 5))
        s.varliklar["blue"] = str(self.klasor / "yok.tif")
        uydu = self.klasor / "uydu.tif"
        sonuc = self.hesapla(uydu=str(uydu))
        self.assertEqual((sonuc.uydu, sonuc.uydu_gunu, uydu.exists()), ("", None, False))
        self.assertEqual(sonuc.gecerli_yuzde, 100)

    def test_iptalde_uydu_dosyasi_kalmaz(self):
        self.renkli(date(2024, 7, 5))
        uydu, son = self.klasor / "uydu.tif", []
        with self.assertRaises(hesap.IptalEdildi):
            self.hesapla(uydu=str(uydu), ilerleme=lambda y, m: son.append(m),
                         iptal=lambda: uydu.exists())
        self.assertFalse(uydu.exists())
        self.kalinti_yok()

    def test_poligona_kesilir(self):
        self.ndvi(date(2024, 7, 5), 0.5)
        self.hesapla(sinir=poligon([(SOL + 50, UST - 250), (SOL + 250, UST - 250),
                                    (SOL + 50, UST - 50)]))
        dizi = self.oku()
        x0, dx, _, y0, _, dy = gdal.Open(self.cikti).GetGeoTransform()
        satir, sutun = np.indices(dizi.shape)
        x, y = x0 + (sutun + 0.5) * dx - (SOL + 50), y0 + (satir + 0.5) * dy - (UST - 250)
        ic = (x > 0.1) & (y > 0.1) & (x + y < 199.9)
        dis = (x < -0.1) | (y < -0.1) | (x + y > 200.1)
        self.assertTrue(np.isfinite(dizi[ic]).all())
        self.assertTrue(np.isnan(dizi[dis]).all())

    def test_coklu_poligon_ve_delik(self):
        self.ndvi(date(2024, 7, 5), 0.5)
        delikli = kutu(SOL + 39, UST - 141, SOL + 141, UST - 39)
        delikli["coordinates"] += kutu(SOL + 69, UST - 101, SOL + 101, UST - 69)["coordinates"]
        ikinci = kutu(SOL + 199, UST - 221, SOL + 221, UST - 199)
        self.hesapla(sinir={"type": "MultiPolygon",
                            "coordinates": [delikli["coordinates"], ikinci["coordinates"]]})
        self.assertEqual(np.isfinite(self.oku()).sum(), 100 - 9 + 4)

    # --- maske ve formül

    def test_maske_siniflari(self):
        scl = np.full((20, 20), 4, np.uint8)
        scl[2:7, 2:7] = np.resize(np.arange(12), 25).reshape(5, 5)
        self.ndvi(date(2024, 7, 5), 0.5, scl=scl)
        self.hesapla()
        beklenen = np.isin(np.kron(scl[2:7, 2:7], np.ones((2, 2))), (2, 4, 5, 6, 7))
        np.testing.assert_array_equal(np.isfinite(self.oku()[1:11, 1:11]), beklenen)

    def test_ofset_kirpma_ve_payda(self):
        nir, red = np.full((2, 40, 40), 4000)
        nir[4, 4], red[4, 4] = 1000, 1000  # ikisi de sıfır yansıma: veri yok
        nir[4, 5], red[4, 5] = 900, 1500   # negatif yansıma 0'a çekilir: -1
        nir[4, 6], red[4, 6] = 1500, 800   # +1
        nir[4, 7] = 0                      # veri yok
        nir[4, 8], red[4, 8] = 4000, 2000  # (0.3 - 0.1) / 0.4
        self.sahne(date(2024, 7, 5), {"nir": nir, "red": red}, ofset=-0.1)
        sonuc = self.hesapla()
        satir = self.oku()[1, 1:7]
        np.testing.assert_allclose(satir, [np.nan, -1, 1, np.nan, 0.5, 0], atol=1e-6)
        self.assertAlmostEqual(sonuc.gecerli_yuzde, 98.0)

    def test_sifir_payda_kirpmadan_once_denetlenir(self):
        """Gerçek örnek: S2A_T35SMC_20240715, NIR=1021, RED=979 sahte +1 veriyordu."""
        nir, red = np.full((2, 40, 40), 4000)
        nir[4, 4], red[4, 4] = 1021, 979  # toplam tam sıfır
        nir[4, 5], red[4, 5] = 1005, 900  # toplam negatif
        nir[4, 6], red[4, 6] = 1021, 980  # toplam az da olsa pozitif: kırpılmış değer
        self.sahne(date(2024, 7, 5), {"nir": nir, "red": red}, ofset=-0.1)
        self.hesapla()
        np.testing.assert_allclose(self.oku()[1, 1:5], [np.nan, np.nan, 1, 0], atol=1e-6)

    # --- dönem

    def test_ortanca_ve_tarihler(self):
        bulutlu = np.full((20, 20), 4, np.uint8)
        bulutlu[2:4, 2:4] = 9
        self.ndvi(date(2024, 7, 5), 0.1)
        self.ndvi(date(2024, 7, 10), 0.7, scl=bulutlu)
        self.ndvi(date(2024, 7, 15), 0.3)
        kapali = self.ndvi(date(2024, 7, 20), 0.9, scl=9)
        for bant in ("nir", "red"):  # tamamı bulutlu günün bantları hiç açılmamalı
            os.remove(kapali.varliklar[bant])
        sonuc = self.hesapla()
        self.assertEqual(sonuc.tarihler, [date(2024, 7, g) for g in (5, 10, 15)])
        self.assertEqual(sonuc.okunamayan, [])
        dizi = self.oku()[1:11, 1:11]
        np.testing.assert_allclose(dizi[:4, :4], 0.2, atol=1e-6)  # iki değerin ortası
        np.testing.assert_allclose(dizi[4:, :], 0.3, atol=1e-6)

    def test_ortanca_numpy_ile_ayni(self):
        rng = np.random.default_rng(2)
        yigin = rng.random((9, 500), np.float32)
        yigin[rng.random(yigin.shape) < 0.4] = np.nan
        yigin[:, 0] = np.nan
        yigin[:, 1] = 0.25
        beklenen = np.full(500, np.nan)
        beklenen[1:] = [np.median(s[np.isfinite(s)]) if np.isfinite(s).any() else np.nan
                        for s in yigin.T[1:]]
        np.testing.assert_allclose(hesap._ortanca(yigin), beklenen, atol=1e-6)

    def test_uzun_donemde_butun_gunler(self):
        """Karo bulutu az olan 24 gün değil, 72 günün hepsi ortancaya girer."""
        ilk = date(2024, 1, 1)
        for i in range(72):
            acik = i % 3 == 1
            self.ndvi(ilk + timedelta(days=5 * i), 0.8 if acik else 0.2,
                      bulut=0 if acik else 50, n=20)
        sonuc = self.hesapla(Istek("NDVI", ilk, date(2024, 12, 31)))
        self.assertEqual(len(sonuc.tarihler), 72)
        np.testing.assert_allclose(self.oku()[1:11, 1:11], 0.2, atol=1e-6)

    def test_parca_parca_acik_gunler_birlesir(self):
        ilk = date(2024, 7, 1)
        sol = np.full((20, 20), 9, np.uint8)
        sol[:, :5] = 4  # alanın sol %60'ı
        for i in range(25):
            self.ndvi(ilk + timedelta(days=i), 0.3, scl=13 - sol if i % 3 == 0 else sol,
                      bulut=i % 3)
        for sahne in self.sahneler[:10]:
            os.remove(sahne.varliklar["nir"])
        sonuc = self.hesapla()
        self.assertEqual(sonuc.gecerli_yuzde, 100.0)
        self.assertEqual((len(sonuc.tarihler), len(sonuc.okunamayan)), (15, 10))

    def test_donem_siniri(self):
        self.ndvi(date(2024, 7, 5), 0.5)
        self.hesapla(Istek("NDVI", date(2024, 1, 1), date(2024, 12, 31)))  # 366 gün
        with self.assertRaisesRegex(hesap.HesapHatasi, "366 gün"):
            self.hesapla(Istek("NDVI", date(2024, 1, 1), date(2025, 1, 1)))
        # Gelecekteki günler sayılmaz.
        self.sahneler = []
        self.ndvi(date(2026, 7, 5), 0.5)
        self.hesapla(Istek("NDVI", date(2026, 1, 1), date(2027, 6, 1)))

    # --- geçici dosya

    def klasordekiler(self):
        return {y.name for y in self.klasor.iterdir() if y.suffix != ".tif"}

    def test_sigmayan_yigin_dosyada_ayni_sonucu_verir(self):
        self.rastgele([date(2024, 5, 20) + timedelta(days=4 * i) for i in range(20)], 6)
        for istek in (TEMMUZ, YAZ, Istek("NDVI", date(2024, 5, 15), date(2024, 8, 20))):
            with self.subTest(mod=istek.mod):
                once = self.hesapla(istek)
                harita = self.oku()
                with mock.patch.object(hesap, "EN_COK_BELLEK", 1000), \
                        mock.patch.object(hesap, "_BLOK", 300), \
                        mock.patch.object(np, "memmap", side_effect=np.memmap) as esleme:
                    sonra = self.hesapla(istek)
                self.assertGreater(esleme.call_count, 2)
                self.assertEqual(once, sonra)
                self.assertEqual(harita.tobytes(), self.oku().tobytes())
                self.assertEqual(self.klasordekiler(), set())

    def test_gecici_dosya_iptalde_ve_hatada_kapanir(self):
        for i in range(4):
            self.ndvi(date(2024, 7, 5 + i), 0.5)
        dosyalar, asil = [], tempfile.TemporaryFile

        def ac(**ek):
            self.assertEqual(os.path.realpath(ek["dir"]), os.path.realpath(self.klasor))
            dosyalar.append(asil(**ek))
            return dosyalar[-1]

        gorulen = []
        with mock.patch.object(hesap, "EN_COK_BELLEK", 1000), \
                mock.patch.object(hesap.tempfile, "TemporaryFile", ac):
            for asama in ("okunuyor: 3", "Ortanca"):
                gorulen.clear()
                with self.assertRaises(hesap.IptalEdildi):
                    self.hesapla(ilerleme=lambda y, m: gorulen.append(m),
                                 iptal=lambda: any(asama in m for m in gorulen))
            with mock.patch.object(hesap, "_ortanca", side_effect=MemoryError):
                with self.assertRaises(MemoryError):
                    self.hesapla()
        self.assertEqual([f.closed for f in dosyalar], [True] * 3)
        self.assertEqual(self.klasordekiler(), set())
        self.kalinti_yok()

    def test_disk_yetmezse_anlasilir_hata(self):
        self.ndvi(date(2024, 7, 5), 0.5)

        class Dolu:
            closed = False

            def write(self, _):
                raise OSError(errno.ENOSPC, "dolu")

            def close(self):
                self.closed = True

        dolu = Dolu()
        with mock.patch.object(hesap, "EN_COK_BELLEK", 1):
            with mock.patch.object(hesap.shutil, "disk_usage", return_value=mock.Mock(free=400)):
                with self.assertRaisesRegex(hesap.HesapHatasi, "GB boş yer gerekiyor"):
                    self.hesapla()
            with mock.patch.object(hesap.tempfile, "TemporaryFile", return_value=dolu):
                with self.assertRaisesRegex(hesap.HesapHatasi, "GB boş yer gerekiyor"):
                    self.hesapla()
            with mock.patch.object(hesap.tempfile, "TemporaryFile", side_effect=PermissionError):
                with self.assertRaisesRegex(hesap.HesapHatasi, "Geçici dosya yazılamadı"):
                    self.hesapla()
        self.assertTrue(dolu.closed)
        self.kalinti_yok()

    def test_temiz_piksel_yok(self):
        self.ndvi(date(2024, 7, 5), 0.5, scl=8)
        with self.assertRaisesRegex(hesap.HesapHatasi, r"piksel yok \(1 gün bulutlu\)"):
            self.hesapla()
        self.kalinti_yok()

    def test_goruntu_yok(self):
        with self.assertRaisesRegex(hesap.HesapHatasi, "bulunamadı"):
            self.hesapla()
        with self.assertRaisesRegex(hesap.HesapHatasi, "tutarsızlık"):
            self.hesapla(Istek("NDVI", date(2022, 2, 1), date(2022, 2, 28)))

    # --- tek gün

    def test_tek_gun_en_yakin_temiz(self):
        self.ndvi(date(2024, 7, 14), 0.1, scl=9)
        self.ndvi(date(2024, 7, 12), 0.2)
        self.ndvi(date(2024, 7, 18), 0.3)
        sonuc = self.hesapla(tek("NDVI", date(2024, 7, 15)))
        self.assertEqual(sonuc.tarihler, [date(2024, 7, 12)])  # eşitlikte önceki gün
        self.assertAlmostEqual(np.nanmedian(self.oku()), 0.2, places=6)
        self.assertEqual(self.donem, (date(2024, 6, 30), date(2024, 7, 30)))

    def test_tek_gun_yuzde_doksan(self):
        def kapali(kac):  # 25 SCL hücresinden kaçı bulutlu
            scl = np.full((20, 20), 4, np.uint8)
            scl[2:7, 2:7] = np.where(np.arange(25) < kac, 9, 4).reshape(5, 5)
            return scl

        self.ndvi(date(2024, 7, 15), 0.1, scl=kapali(3))   # %88
        self.ndvi(date(2024, 7, 20), 0.2, scl=kapali(2))   # %92
        sonuc = self.hesapla(tek("NDVI", date(2024, 7, 15)))
        self.assertEqual(sonuc.tarihler, [date(2024, 7, 20)])
        self.assertAlmostEqual(sonuc.gecerli_yuzde, 92.0)
        self.sahneler.pop()
        with self.assertRaisesRegex(hesap.HesapHatasi, r"15 Temmuz 2024: %88 \(bulutlu\)"):
            self.hesapla(tek("NDVI", date(2024, 7, 15)))

    def test_tek_gun_penceresi_tasmaz(self):
        for gun, beklenen in ((date(2022, 1, 5), (date(2022, 1, 1), date(2022, 1, 20))),
                              (date(2026, 12, 20), (date(2026, 12, 5), BUGUN))):
            with self.assertRaises(hesap.HesapHatasi):
                self.hesapla(tek("NDVI", gun))
            self.assertEqual(self.donem, beklenen)

    def test_tek_gun_esigi_bantlardan_sonra_da(self):
        nir = np.full((40, 40), 7000)
        nir[4:14, 4:14] = 0
        nir[4, 4] = 7000  # SCL %100 temiz, bant %1 dolu
        self.sahne(date(2024, 7, 5), {"nir": nir, "red": 3000})
        self.ndvi(date(2024, 7, 6), 0.6)
        sonuc = self.hesapla(tek("NDVI", date(2024, 7, 5)))
        self.assertEqual((sonuc.tarihler, sonuc.gecerli_yuzde), ([date(2024, 7, 6)], 100.0))
        self.assertEqual(sonuc.neden, "bant verisi eksik")
        self.sahneler.pop()
        with self.assertRaises(hesap.HesapHatasi) as hata:
            self.hesapla(tek("NDVI", date(2024, 7, 5)))
        self.assertIn("5 Temmuz 2024: %1 (bant verisi eksik)", str(hata.exception))
        self.assertNotIn("bulut", str(hata.exception))

    def test_istenen_gun_nedeni(self):
        istenen, yedek = date(2024, 7, 15), date(2024, 7, 18)
        durumlar = {
            "bulutlu": lambda: self.ndvi(istenen, 0.1, scl=8),
            "karla kaplı": lambda: self.ndvi(istenen, 0.1, scl=11),
            "alanın tamamını kapsamıyor": lambda: self.ndvi(istenen, 0.1, sol=SOL - 300),
            "okunamadı": lambda: os.remove(self.ndvi(istenen, 0.1).varliklar["scl"]),
            "görüntü yok": lambda: None,
            "": lambda: self.ndvi(istenen, 0.1),
        }
        for neden, kur in durumlar.items():
            with self.subTest(neden=neden):
                self.sahneler = []
                kur()
                self.ndvi(yedek, 0.2)
                sonuc = self.hesapla(tek("NDVI", istenen))
                self.assertEqual(sonuc.neden, neden)
                self.assertEqual(sonuc.tarihler, [yedek if neden else istenen])
        self.assertEqual(self.hesapla().neden, "")  # dönemde kullanılmaz

    def test_donem_hatasi_gercek_nedeni_soyler(self):
        self.sahne(date(2024, 7, 5), {"nir": 1000, "red": 1000}, ofset=-0.1)
        self.ndvi(date(2024, 7, 6), 0.5, scl=9)
        self.ndvi(date(2024, 7, 7), 0.5, scl=9)
        os.remove(self.ndvi(date(2024, 7, 8), 0.5).varliklar["red"])
        with self.assertRaises(hesap.HesapHatasi) as hata:
            self.hesapla()
        self.assertIn("(2 gün bulutlu, 1 gün bant verisi eksik, 1 gün okunamadı)",
                      str(hata.exception))

    # --- mozaik ve kuşaklar

    def test_iki_karo_mozaik(self):
        gun = date(2024, 7, 5)
        # 100 m'de birleşen iki karo; farklı ofsetli olabilirler.
        self.ndvi(gun, 0.2, sol=SOL - 300, karo="35SMC")
        self.sahne(gun, {"nir": 7000 + 1000, "red": 3000 + 1000}, ofset=-0.1, sol=SOL + 100,
                   karo="35SNC")
        sonuc = self.hesapla()
        self.assertEqual((sonuc.tarihler, sonuc.gecerli_yuzde), ([gun], 100.0))
        dizi = self.oku()[1:11, 1:11]
        np.testing.assert_allclose(dizi[:, :6], 0.2, atol=1e-6)
        np.testing.assert_allclose(dizi[:, 6:], 0.4, atol=1e-6)

    def test_ilk_karonun_bosunu_ikinci_doldurur(self):
        """İki karoda da SCL temiz; ilkinde bant 0 veya payda sıfırsa ikincisi kullanılır."""
        gun = date(2024, 7, 5)
        nir, red = np.full((40, 40), 8000), np.full((40, 40), 4000)
        nir[4, 4:9] = 0
        nir[5, 4:9], red[5, 4:9] = 1021, 979
        self.sahne(gun, {"nir": nir, "red": red}, ofset=-0.1, karo="35SMC")
        self.ndvi(gun, 0.2, karo="35SNC")
        sonuc = self.hesapla(tek("NDVI", gun))
        self.assertEqual(sonuc.gecerli_yuzde, 100.0)
        dizi = self.oku()[1:11, 1:11]
        np.testing.assert_allclose(dizi[:2, :5], 0.2, atol=1e-6)
        np.testing.assert_allclose(dizi[2:], 0.4, atol=1e-6)

    def test_gereksiz_bant_okunmaz(self):
        self.ndvi(date(2024, 7, 5), 0.2, karo="35SMC")
        gereksiz = self.ndvi(date(2024, 7, 5), 0.2, karo="35SNC").varliklar
        for bant in ("nir", "red"):
            os.remove(gereksiz[bant])
        self.assertEqual(self.hesapla().okunamayan, [])

    # --- aynı gün birden çok karo ve uydu

    def yarim(self, sol, sag):
        """Alanın sol %60'ı ve sağ %40'ı ayrı sınıfta olan SCL."""
        scl = np.full((20, 20), sag, np.uint8)
        scl[:, :5] = sol
        return scl

    def test_ortusen_karo_bulutu_temize_cikaramaz(self):
        gun = date(2024, 7, 5)
        for kirli in (3, 8, 9, 10, 11):
            for once, sonra in ((4, kirli), (kirli, 4)):  # karoların sırası fark etmez
                with self.subTest(kirli=kirli, ilk=once):
                    self.sahneler = []
                    self.ndvi(gun, 0.2, scl=self.yarim(4, once), karo="35SMC", gecis="A")
                    self.ndvi(gun, 0.6, scl=self.yarim(4, sonra), karo="35SNC", gecis="A")
                    self.assertAlmostEqual(self.hesapla().gecerli_yuzde, 60)
                    np.testing.assert_allclose(self.oku()[1:11, 1:7], 0.2, atol=1e-6)
        neden = "karla kaplı"
        with self.assertRaisesRegex(hesap.HesapHatasi, f"%60 \\({neden}\\)"):
            self.hesapla(tek("NDVI", gun))

    def test_ortusen_karo_veri_olmayan_yeri_doldurur(self):
        gun = date(2024, 7, 5)
        for bos in (0, 1):
            with self.subTest(sinif=bos):
                self.sahneler = []
                self.ndvi(gun, 0.2, scl=self.yarim(4, bos), karo="35SMC", gecis="A")
                self.ndvi(gun, 0.6, scl=4, karo="35SNC", gecis="A")
                self.assertEqual(self.hesapla().gecerli_yuzde, 100)
                dizi = self.oku()[1:11, 1:11]
                np.testing.assert_allclose(dizi[:, :6], 0.2, atol=1e-6)
                np.testing.assert_allclose(dizi[:, 6:], 0.6, atol=1e-6)

    def test_iki_uydu_birbirini_tamamlar(self):
        """Alanı daha temiz gösteren uydu önce; bulutunu öteki doldurur, gün tek gün sayılır."""
        gun = date(2024, 7, 5)
        self.ndvi(gun, 0.6, scl=self.yarim(9, 4), gecis="A")  # %40 temiz
        self.ndvi(gun, 0.2, scl=self.yarim(4, 8), gecis="B")  # %60 temiz
        for istek in (TEMMUZ, tek("NDVI", gun)):
            sonuc = self.hesapla(istek)
            self.assertEqual((sonuc.tarihler, len(sonuc.gunler), sonuc.gecerli_yuzde),
                             ([gun], 1, 100))
            dizi = self.oku()[1:11, 1:11]
            np.testing.assert_allclose(dizi[:, :6], 0.2, atol=1e-6)
            np.testing.assert_allclose(dizi[:, 6:], 0.6, atol=1e-6)

    def test_iki_uyduda_temiz_olan_once(self):
        gun = date(2024, 7, 5)
        kapali = self.ndvi(gun, 0.6, scl=9, gecis="A")
        self.ndvi(gun, 0.2, gecis="B")
        self.ndvi(date(2024, 7, 4), 0.9)
        for bant in ("nir", "red"):
            os.remove(kapali.varliklar[bant])
        sonuc = self.hesapla(tek("NDVI", gun))
        self.assertEqual((sonuc.tarihler, sonuc.neden), ([gun], ""))
        np.testing.assert_allclose(self.oku()[1:11, 1:11], 0.2, atol=1e-6)

    def test_iki_uydulu_gun_ortancada_tek_deger(self):
        gun = date(2024, 7, 5)
        for uydu, deger in (("A", 0.8), ("B", 0.8)):
            self.ndvi(gun, deger, gecis=uydu)
        self.ndvi(date(2024, 7, 10), 0.2)
        self.ndvi(date(2024, 7, 15), 0.2)
        sonuc = self.hesapla()
        self.assertEqual(len(sonuc.tarihler), 3)
        np.testing.assert_allclose(self.oku()[1:11, 1:11], 0.2, atol=1e-6)

    def test_ayni_gecisin_iki_seridi(self):
        """Şeridin veri olmayan yeri bulut sayılmaz; bulutu ise öteki şerit için de geçerlidir."""
        gun = date(2024, 7, 18)
        for once, sonra in ((0.2, 0.6), (0.6, 0.2)):
            self.sahneler = []
            for deger in (once, sonra):
                self.ndvi(gun, deger, gecis="A",
                          scl=self.yarim(4, 0) if deger == 0.2 else self.yarim(0, 4))
            sonuc = self.hesapla(tek("NDVI", gun))
            self.assertEqual((sonuc.tarihler, sonuc.gecerli_yuzde), ([gun], 100))
            dizi = self.oku()[1:11, 1:11]
            np.testing.assert_allclose(dizi[:, :6], 0.2, atol=1e-6)
            np.testing.assert_allclose(dizi[:, 6:], 0.6, atol=1e-6)
        self.sahneler = []
        self.ndvi(gun, 0.2, scl=4, gecis="A")
        self.ndvi(gun, 0.6, scl=self.yarim(0, 9), gecis="A")
        self.assertAlmostEqual(self.hesapla().gecerli_yuzde, 60)

    # --- iki uydudan biri okunamazsa

    def test_okunamayan_gecis_gunu_dusurmez(self):
        gun = date(2024, 7, 5)
        for dosya in ("scl", "nir", "red"):
            for bozuk in ("A", "B"):
                with self.subTest(dosya=dosya, bozuk=bozuk):
                    self.sahneler = []
                    a = self.ndvi(gun, 0.6, gecis="A")
                    b = self.ndvi(gun, 0.2, scl=self.yarim(4, 4), gecis="B")
                    os.remove({"A": a, "B": b}[bozuk].varliklar[dosya])
                    for istek in (tek("NDVI", gun), TEMMUZ):
                        sonuc = self.hesapla(istek)
                        self.assertEqual((sonuc.tarihler, sonuc.okunamayan, sonuc.gecerli_yuzde),
                                         ([gun], [], 100))
                        if bozuk == "A" or dosya == "scl":
                            np.testing.assert_allclose(
                                self.oku()[1:11, 1:11], 0.2 if bozuk == "A" else 0.6, atol=1e-6)

    def test_yarim_kalan_gecisin_degerleri_geri_alinir(self):
        """A'nın ilk karosu yazıldıktan sonra ikincisi okunamıyor: A'dan hiçbir değer kalmaz."""
        gun = date(2024, 7, 5)
        self.ndvi(gun, 0.6, scl=self.yarim(4, 0), karo="35SMC", gecis="A")
        a2 = self.ndvi(gun, 0.6, scl=self.yarim(0, 4), karo="35SNC", gecis="A")
        self.ndvi(gun, 0.2, scl=self.yarim(4, 9), gecis="B")
        os.remove(a2.varliklar["red"])
        sonuc = self.hesapla()
        self.assertEqual((sonuc.tarihler, sonuc.okunamayan), ([gun], []))
        self.assertAlmostEqual(sonuc.gecerli_yuzde, 60)
        self.assertAlmostEqual(sonuc.gunler[0].gecerli_yuzde, 60)
        np.testing.assert_allclose(self.oku()[1:11, 1:7], 0.2, atol=1e-6)
        self.ndvi(date(2024, 7, 9), 0.9)
        sonuc = self.hesapla(tek("NDVI", gun))  # kalan geçiş %90'ı göstermiyor
        self.assertEqual((sonuc.tarihler, sonuc.neden), ([date(2024, 7, 9)], "okunamadı"))

    def test_butun_gecisleri_okunamayan_gun(self):
        gun = date(2024, 7, 5)
        for dosyalar in (("scl", "scl"), ("scl", "nir"), ("red", "nir")):
            with self.subTest(dosyalar=dosyalar):
                self.sahneler = []
                for gecis, dosya in zip("AB", dosyalar):
                    os.remove(self.ndvi(gun, 0.5, gecis=gecis).varliklar[dosya])
                self.ndvi(date(2024, 7, 10), 0.3)
                sonuc = self.hesapla()
                self.assertEqual((sonuc.tarihler, sonuc.okunamayan), ([date(2024, 7, 10)], [gun]))

    def test_uydu_goruntusu_okunamayan_gecisi_kullanmaz(self):
        gun = date(2024, 7, 5)
        a = self.renkli(gun, gecis="A")
        self.renkli(gun, gecis="B")
        for dosya in a.varliklar:
            a.varliklar[dosya] = str(self.klasor / "yok.tif")
        sonuc = self.hesapla(uydu=str(self.klasor / "uydu.tif"))
        self.assertEqual((sonuc.uydu_gunu, sonuc.okunamayan), (gun, []))

    def test_oteki_gecisle_tamamlanan_gun_kopma_sayacini_sifirlar(self):
        for cift, kopar in ((4, False), (None, True)):
            with self.subTest(cift=cift):
                self.sahneler = []
                kopan = []
                for i in range(9):
                    kopan.append(self.ndvi(date(2024, 7, 1 + i), 0.5, gecis="A"))
                    if i == cift:
                        self.ndvi(date(2024, 7, 1 + i), 0.5, gecis="B")
                self.ndvi(date(2024, 7, 20), 0.5)
                adlar = self.bant_dosyalari(kopan)
                self.sunucudan(lambda ad: "kapat" if ad in adlar else None)
                with mock.patch.object(hesap, "_ETKIN_GUN", 1):
                    if kopar:
                        with self.assertRaisesRegex(hesap.HesapHatasi, "bağlantısı koptu"):
                            self.hesapla()
                    else:
                        sonuc = self.hesapla()
                        self.assertEqual((len(sonuc.okunamayan), len(sonuc.tarihler)), (8, 2))

    # --- 2022 başındaki kayıt tutarsızlığı

    def test_atilan_aylar(self):
        yil = Istek("NDVI", date(2022, 1, 1), date(2022, 12, 31), YILLIK)
        for ay in (1, 4, 5, 6, 7, 8, 9):
            self.ndvi(date(2022, ay, 5), 0.5)
        self.atilan = {date(2022, 1, 30), date(2022, 2, 4), date(2022, 2, 9)}
        for istek in (yil, Istek("NDVI", yil.baslangic, yil.bitis)):
            sonuc = self.hesapla(istek)
            self.assertEqual(sonuc.atilan_aylar, [date(2022, 2, 1)])  # Ocak'ta kullanılan gün var
            self.assertEqual(sonuc.eksik_aylar, [date(2022, a, 1) for a in (2, 3, 10, 11, 12)])
            self.assertIs(sonuc.tutarsizlik, True)
        self.atilan = set()
        sonuc = self.hesapla(yil)
        self.assertEqual((sonuc.atilan_aylar, sonuc.tutarsizlik), ([], False))

    def test_tek_gunde_yalniz_sonucu_etkileyen_tutarsizlik(self):
        self.atilan = {date(2022, 3, 10)}
        self.ndvi(date(2022, 3, 17), 0.5)
        for gun, beklenen in ((17, False), (15, False), (12, True)):
            sonuc = self.hesapla(tek("NDVI", date(2022, 3, gun)))
            self.assertIs(sonuc.tutarsizlik, beklenen, gun)
            self.assertEqual(sonuc.atilan_aylar, [])

    def test_tek_gunde_esit_uzaklik(self):
        """Eşit uzaklıkta önceki gün önce denenir; sonraki gün sonucu etkilemez."""
        for secilen, atilan, beklenen in ((8, 12, False), (12, 8, True)):
            self.sahneler, self.atilan = [], {date(2022, 3, atilan)}
            self.ndvi(date(2022, 3, secilen), 0.5)
            self.assertIs(self.hesapla(tek("NDVI", date(2022, 3, 10))).tutarsizlik, beklenen)

    def test_tek_gunde_yalniz_daha_yakin_okunamayan(self):
        for gun in (13, 14, 16, 17):  # hepsi aynı grupta denetlenir
            s = self.ndvi(date(2024, 7, gun), 0.5)
            if gun != 16:
                os.remove(s.varliklar["scl"])
        sonuc = self.hesapla(tek("NDVI", date(2024, 7, 15)))
        self.assertEqual((sonuc.tarihler, sonuc.okunamayan),
                         ([date(2024, 7, 16)], [date(2024, 7, 14)]))

    def test_kismi_kapsama(self):
        self.ndvi(date(2024, 7, 5), 0.2, sol=SOL - 300)
        sonuc = self.hesapla()
        self.assertAlmostEqual(sonuc.gecerli_yuzde, 60.0)
        with self.assertRaises(hesap.HesapHatasi):
            self.hesapla(tek("NDVI", date(2024, 7, 5)))

    def test_karosu_okunamayan_gun_atlanir(self):
        self.ndvi(date(2024, 7, 5), 0.2, sol=SOL - 300)
        os.remove(self.ndvi(date(2024, 7, 5), 0.2, sol=SOL + 100, karo="35SNC").varliklar["red"])
        self.ndvi(date(2024, 7, 10), 0.6)
        sonuc = self.hesapla()
        self.assertEqual(sonuc.tarihler, [date(2024, 7, 10)])
        self.assertEqual(sonuc.okunamayan, [date(2024, 7, 5)])
        np.testing.assert_allclose(self.oku()[1:11, 1:11], 0.6, atol=1e-6)

    def test_baska_kusak(self):
        """36. kuşaktaki karo 35. kuşak ızgarasına doğru yere oturur."""
        gun = date(2024, 7, 5)
        merkez = 29.99, 38.0
        nokta = osr.CoordinateTransformation(srs(4326), srs(32636)).TransformPoint(*merkez)
        n = 200
        sol36, ust36 = (round(v / 20) * 20 for v in (nokta[0] - 1000, nokta[1] + 1000))
        x = sol36 + (np.arange(n) + 0.5) * 10
        y = ust36 - (np.arange(n) + 0.5) * 10
        nir = np.add.outer((ust36 - y), (x - sol36)) + 1000  # konuma göre düzgün artan
        scl = np.full((100, 100), 4, np.uint8)
        scl[:, 50:] = 9
        self.sahne(gun, {"nir": nir, "red": 4000}, scl=scl, n=n, sol=sol36, ust=ust36,
                   epsg=32636, karo="36STF")
        o = osr.CoordinateTransformation(srs(4326), srs(32635)).TransformPoint(*merkez)
        self.hesapla(sinir=kutu(o[0] - 400, o[1] - 400, o[0] + 400, o[1] + 400))
        veri = gdal.Open(self.cikti)
        self.assertEqual(veri.GetSpatialRef().GetAuthorityCode(None), "32635")
        x0, dx, _, y0, _, dy = veri.GetGeoTransform()
        geri = osr.CoordinateTransformation(srs(32635), srs(32636))
        dizi, bakilan = self.oku(), [0, 0]
        for r in range(3, dizi.shape[0] - 3, 7):
            for c in range(3, dizi.shape[1] - 3, 7):
                gx, gy, _ = geri.TransformPoint(x0 + (c + 0.5) * dx, y0 + (r + 0.5) * dy)
                kx, ky = (gx - sol36) / 10, (ust36 - gy) / 10
                if min(kx % 1, ky % 1) < 0.01 or max(kx % 1, ky % 1) > 0.99:
                    continue  # iki pikselin tam sınırı
                bulutlu = kx > 100
                bakilan[bulutlu] += 1
                if bulutlu:
                    self.assertTrue(np.isnan(dizi[r, c]))
                else:
                    a = float(nir[int(ky), int(kx)])
                    self.assertAlmostEqual(dizi[r, c], (a - 4000) / (a + 4000), places=6)
        self.assertGreater(min(bakilan), 20)

    def test_baska_kusakta_bulutlu_komsu_karismaz(self):
        gun = date(2024, 7, 5)
        o = osr.CoordinateTransformation(srs(4326), srs(32635)).TransformPoint(29.99, 38.0)
        p = osr.CoordinateTransformation(srs(4326), srs(32636)).TransformPoint(29.99, 38.0)
        px, py = (round(v / 20) * 20 for v in p[:2])
        scl = np.full((100, 100), 4, np.uint8)
        scl[:, 50:] = 9
        red = np.full((200, 200), 1000)
        red[:, 100:] = 9000
        self.sahne(gun, {"nir": 4000, "red": red}, scl=scl, n=200, sol=px - 1000, ust=py + 1000,
                   epsg=32636, karo="36STF")
        self.hesapla(sinir=kutu(o[0] - 400, o[1] - 400, o[0] + 400, o[1] + 400))
        dizi = self.oku()
        self.assertGreater(np.isfinite(dizi).sum(), 2000)
        np.testing.assert_allclose(dizi[np.isfinite(dizi)], 0.6, atol=1e-6)

    def test_eski_gdal_transform_bounds_yok(self):
        with mock.patch.object(osr.CoordinateTransformation, "TransformBounds",
                               side_effect=AttributeError("TransformBounds"), create=True):
            self.test_baska_kusak()
        sinir = 740000, 4150000, 790000, 4210000
        cevir = osr.CoordinateTransformation(srs(32635), srs(32636))
        if hasattr(cevir, "TransformBounds"):
            np.testing.assert_allclose(hesap._sinir_cevir(sinir, 32635, 32636),
                                       cevir.TransformBounds(*sinir, 21), atol=1)

    def test_uzun_ince_alan_yerinde_kalir(self):
        """Boylamca 1 derece uzanan 111 m'lik şerit; köşeler çevrilince 100 m kayıyordu."""
        halka = [[26.5, 38], [27.5, 38], [27.5, 38.001], [26.5, 38.001], [26.5, 38]]
        izgara = hesap._izgara_kur({"type": "Polygon", "coordinates": [halka]}, 10)
        satir, sutun = np.nonzero(izgara.maske)
        noktalar = np.column_stack((izgara.sol + (sutun + 0.5) * 10, izgara.ust - (satir + 0.5) * 10))
        geri = osr.CoordinateTransformation(srs(izgara.epsg), srs(4326))
        boylam, enlem = np.array(geri.TransformPoints(noktalar.tolist()))[:, :2].T
        pay = 0.5 / 111000  # yarım metre: pikselin yirmide biri
        self.assertTrue(((enlem > 38 - pay) & (enlem < 38.001 + pay)).all())
        self.assertTrue(((boylam > 26.5 - pay) & (boylam < 27.5 + pay)).all())
        self.assertAlmostEqual(len(satir) * 100 / 9.75e6, 1, delta=0.01)

    def test_iki_kusak_birlikte(self):
        """Hedefle aynı kuşaktaki karo öncelikli; öteki yalnız boşluğu doldurur."""
        gun = date(2024, 7, 5)
        o = osr.CoordinateTransformation(srs(4326), srs(32635)).TransformPoint(29.99, 38.0)
        p = osr.CoordinateTransformation(srs(4326), srs(32636)).TransformPoint(29.99, 38.0)
        ox, oy, px, py = (round(v / 20) * 20 for v in (o[0], o[1], p[0], p[1]))
        self.ndvi(gun, 0.6, n=200, sol=px - 1000, ust=py + 1000, epsg=32636, karo="36STF")
        self.ndvi(gun, 0.2, n=100, sol=ox - 1000, ust=oy + 500, karo="35SQC")
        sonuc = self.hesapla(sinir=kutu(ox - 200, oy - 200, ox + 200, oy + 200))
        self.assertEqual(sonuc.gecerli_yuzde, 100.0)
        dizi = self.oku()
        orta = dizi.shape[1] // 2
        np.testing.assert_allclose(dizi[5:-5, 5:orta - 2], 0.2, atol=1e-3)
        np.testing.assert_allclose(dizi[5:-5, orta + 2:-5], 0.6, atol=1e-3)

    # --- mevsimlik ve yıllık: ay ortancalarının ortalaması

    def rastgele(self, gunler, tohum):
        """Rastgele bantlı ve bulutlu sahneler; haritadaki 10 x 10 pikselin (gün, NDVI) listesi."""
        rng, beklenen = np.random.default_rng(tohum), []
        for gun in gunler:
            nir, red = rng.integers(1, 9000, (2, 40, 40))
            scl = np.where(rng.random((20, 20)) < 0.5, 9, 4)
            self.sahne(gun, {"nir": nir, "red": red}, scl=scl)
            deger = np.where(np.kron(scl, np.ones((2, 2))) == 4, (nir - red) / (nir + red), np.nan)
            beklenen.append((gun, deger[4:14, 4:14]))
        return beklenen

    @staticmethod
    def ortancalar(gunler):
        """Piksel piksel, hesaptan bağımsız ortanca."""
        yigin = np.array([d for _, d in gunler])
        sonuc = np.full(yigin.shape[1:], np.nan)
        for yer in np.ndindex(sonuc.shape):
            degerler = [d for d in yigin[(slice(None), *yer)] if d == d]
            if degerler:
                sonuc[yer] = np.median(degerler)
        return sonuc

    def ozet_esit(self, ozet, dizi, alanlar):
        v = dizi[np.isfinite(dizi)]
        beklenen = {"ortanca": np.median(v), "ortalama": v.mean(), "std": v.std(), "min": v.min(),
                    "maks": v.max(), "p10": np.percentile(v, 10), "p90": np.percentile(v, 90),
                    "gecerli_yuzde": 100 * v.size / dizi.size}
        for ad in alanlar.split():
            self.assertAlmostEqual(getattr(ozet, ad), beklenen[ad], places=6, msg=ad)
            self.assertIs(type(getattr(ozet, ad)), float)

    def test_yillik_bagimsiz_hesapla_ayni(self):
        gunler = [date(2024, 1, 3) + timedelta(days=9 * i) for i in range(40)]
        # Nisan boş, Kasım'da tek gün.
        gunler = [g for g in gunler if g.month != 4 and (g.month != 11 or g.day < 9)]
        veri = self.rastgele(gunler, 3)
        sonuc = self.hesapla(YIL)
        aylar = {}
        for gun, deger in veri:
            aylar.setdefault(gun.month, []).append((gun, deger))
        self.assertEqual(len(aylar), 11)
        bilesik = {ay: self.ortancalar(g) for ay, g in aylar.items()}
        yigin = np.array(list(bilesik.values()))
        adet = np.isfinite(yigin).sum(0)
        harita = np.where(adet >= 6, np.nansum(yigin, 0) / adet, np.nan)
        np.testing.assert_allclose(self.oku()[1:11, 1:11], harita, atol=1e-6)

        self.assertEqual(sonuc.eksik_aylar, [date(2024, 4, 1)])
        self.assertEqual([a.ay for a in sonuc.aylar], [date(2024, ay, 1) for ay in sorted(aylar)])
        self.assertEqual([a.gun_sayisi for a in sonuc.aylar], [len(g) for g in aylar.values()])
        for a in sonuc.aylar:
            self.ozet_esit(a, bilesik[a.ay.month], "ortanca ortalama p10 p90 gecerli_yuzde")
        self.assertEqual([g.tarih for g in sonuc.gunler], gunler)
        self.assertEqual(sonuc.tarihler, gunler)
        for g, (_, deger) in zip(sonuc.gunler, veri):
            self.ozet_esit(g, deger, "ortanca ortalama std p10 p90 gecerli_yuzde")
        self.ozet_esit(sonuc.ozet, harita, "ortanca ortalama std min maks p10 p90")
        self.assertAlmostEqual(sonuc.gecerli_yuzde, 100 * np.isfinite(harita).mean())

    def test_aralik_haritasi_gunlerin_ortancasi_aylar_yalniz_ozet(self):
        gunler = [date(2024, 5, 20) + timedelta(days=4 * i) for i in range(20)]
        gunler = [g for g in gunler if g.month != 7]
        veri = self.rastgele(gunler, 4)
        sonuc = self.hesapla(Istek("NDVI", date(2024, 5, 15), date(2024, 8, 20)))
        np.testing.assert_allclose(self.oku()[1:11, 1:11], self.ortancalar(veri), atol=1e-6)
        self.assertEqual([a.ay.month for a in sonuc.aylar], [5, 6, 8])
        self.assertEqual(sonuc.eksik_aylar, [date(2024, 7, 1)])
        for a in sonuc.aylar:
            grup = [(g, d) for g, d in veri if g.month == a.ay.month]
            self.assertEqual(a.gun_sayisi, len(grup))
            self.ozet_esit(a, self.ortancalar(grup), "ortanca ortalama p10 p90 gecerli_yuzde")

    def test_gunluk_ve_aylik_ozeti(self):
        veri = self.rastgele([date(2024, 7, 5), date(2024, 7, 9)], 5)
        self.ndvi(date(2024, 7, 20), 0.35)
        sonuc = self.hesapla()
        self.assertEqual((sonuc.aylar, sonuc.eksik_aylar, len(sonuc.gunler)), ([], [], 3))
        self.ozet_esit(sonuc.gunler[1], veri[1][1], "ortanca ortalama std p10 p90 gecerli_yuzde")
        sonuc = self.hesapla(tek("NDVI", date(2024, 7, 20)))
        self.assertEqual((sonuc.aylar, sonuc.eksik_aylar), ([], []))
        self.assertEqual([g.tarih for g in sonuc.gunler], [date(2024, 7, 20)])
        ozet = sonuc.ozet
        self.assertAlmostEqual(ozet.ortanca, 0.35, places=6)
        self.assertAlmostEqual(ozet.std, 0, places=6)
        self.assertEqual((len(ozet.kenarlar), len(ozet.sayilar)), (41, 40))
        self.assertEqual((ozet.kenarlar[0], ozet.kenarlar[20], ozet.kenarlar[-1]), (-1, 0, 1))
        self.assertEqual(ozet.sayilar[ozet.kenarlar.index(0.35)], 100)
        self.assertEqual(sum(ozet.sayilar), 100)

    def test_dagilim_uclari_da_sayar(self):
        nir, red = np.full((2, 40, 40), 4000)
        nir[4], red[4] = 1000, 5000  # sıfır yansıma: -1
        red[5] = 1000                # +1
        self.sahne(date(2024, 7, 5), {"nir": nir, "red": red}, ofset=-0.1)
        ozet = self.hesapla().ozet
        self.assertEqual((ozet.sayilar[0], ozet.sayilar[20], ozet.sayilar[39]), (10, 80, 10))
        self.assertEqual((ozet.min, ozet.maks), (-1, 1))

    def test_mevsimlikte_aylar_esit_agirlikta(self):
        for i in range(10):
            self.ndvi(date(2024, 8, 1 + i), 0.8)
        self.ndvi(date(2024, 6, 5), 0.2)
        self.ndvi(date(2024, 7, 5), 0.5)
        self.hesapla(YAZ)
        np.testing.assert_allclose(self.oku()[1:11, 1:11], 0.5, atol=1e-6)
        self.hesapla(Istek("NDVI", YAZ.baslangic, YAZ.bitis))
        np.testing.assert_allclose(self.oku()[1:11, 1:11], 0.8, atol=1e-6)

    def test_piksel_aylarin_yarisinda_olmali(self):
        sol = np.full((20, 20), 9)
        sol[:, :5] = 4  # alanın sol %60'ı
        self.ndvi(date(2024, 6, 5), 0.2)
        self.ndvi(date(2024, 7, 5), 0.6, scl=sol)
        sonuc = self.hesapla(YAZ)
        dizi = self.oku()[1:11, 1:11]
        np.testing.assert_allclose(dizi[:, :6], 0.4, atol=1e-6)
        self.assertTrue(np.isnan(dizi[:, 6:]).all())
        self.assertAlmostEqual(sonuc.gecerli_yuzde, 60)
        self.assertEqual(sonuc.eksik_aylar, [date(2024, 8, 1)])
        self.assertEqual([a.gecerli_yuzde for a in sonuc.aylar], [100, 60])

    def test_kismi_kapsama_mevsimlikte(self):
        for ay in (6, 7, 8):
            self.ndvi(date(2024, ay, 5), 0.2, sol=SOL - 300)
        sonuc = self.hesapla(YAZ)
        self.assertAlmostEqual(sonuc.gecerli_yuzde, 60)
        self.assertAlmostEqual(sonuc.ozet.ortanca, 0.2, places=6)

    def test_tek_ayi_kalan_mevsim(self):
        """Üç ayın birinde veri var: boş harita yerine açık hata."""
        self.ndvi(date(2024, 7, 5), 0.5)
        self.ndvi(date(2024, 8, 5), 0.5, scl=9)
        with self.assertRaisesRegex(hesap.HesapHatasi,
                                    r"3 aydan en az 2 .*Haziran 2024, Ağustos 2024\."):
            self.hesapla(YAZ)
        self.kalinti_yok()

    def test_aylar_hic_ortusmezse(self):
        """Her ay veri var ama hiçbir piksel iki ayda birden görünmüyor."""
        for i, ay in enumerate((6, 7, 8)):
            scl = np.full((20, 20), 9)
            scl[:, 2 + i] = 4
            self.ndvi(date(2024, ay, 5), 0.5, scl=scl)
        with self.assertRaises(hesap.HesapHatasi) as hata:
            self.hesapla(YAZ)
        self.assertIn("hiçbir piksel", str(hata.exception))
        self.assertNotIn("olmayan aylar", str(hata.exception))

    def test_butun_aylar_eksik(self):
        for ay in (6, 7, 8):
            self.ndvi(date(2024, ay, 5), 0.5, scl=9)
        with self.assertRaisesRegex(hesap.HesapHatasi, r"piksel yok \(3 gün bulutlu\)"):
            self.hesapla(YAZ)
        self.sahneler = []
        with self.assertRaisesRegex(hesap.HesapHatasi, "bulunamadı"):
            self.hesapla(YAZ)
        os.remove(self.ndvi(date(2024, 6, 5), 0.5).varliklar["nir"])
        with self.assertRaisesRegex(hesap.HesapHatasi, "okunamadı"):
            self.hesapla(YAZ)

    def test_bandi_okunamayan_ay_eksik(self):
        self.ndvi(date(2024, 6, 5), 0.2)
        os.remove(self.ndvi(date(2024, 7, 5), 0.9).varliklar["red"])
        self.ndvi(date(2024, 8, 5), 0.4)
        sonuc = self.hesapla(YAZ)
        self.assertEqual(sonuc.okunamayan, [date(2024, 7, 5)])
        self.assertEqual(sonuc.eksik_aylar, [date(2024, 7, 1)])
        np.testing.assert_allclose(self.oku()[1:11, 1:11], 0.3, atol=1e-6)

    def test_kis_yil_sinirini_asar(self):
        for gun, deger in ((date(2023, 12, 5), 0.1), (date(2024, 1, 5), 0.2),
                           (date(2024, 2, 29), 0.6), (date(2024, 12, 5), 0.9)):
            self.ndvi(gun, deger)
        sonuc = self.hesapla(Istek("NDVI", date(2023, 12, 1), date(2024, 2, 29), MEVSIMLIK))
        self.assertEqual([a.ay for a in sonuc.aylar],
                         [date(2023, 12, 1), date(2024, 1, 1), date(2024, 2, 1)])
        np.testing.assert_allclose(self.oku()[1:11, 1:11], 0.3, atol=1e-6)

    def test_baslamamis_aylar_sayilmaz(self):
        for ay in range(1, 6):
            self.ndvi(date(2026, ay, 5), 0.5)
        yil = Istek("NDVI", date(2026, 1, 1), date(2026, 12, 31), YILLIK)
        with mock.patch.object(hesap, "_bugun", lambda: date(2026, 10, 1)):
            sonuc = self.hesapla(yil)  # 10 ay başladı, 5'i dolu
        self.assertEqual(sonuc.eksik_aylar, [date(2026, ay, 1) for ay in range(6, 11)])
        with mock.patch.object(hesap, "_bugun", lambda: date(2026, 11, 1)):
            with self.assertRaisesRegex(hesap.HesapHatasi, "11 aydan en az 6"):
                self.hesapla(yil)

    def test_yillikta_dosya_siniri_ay_basina(self):
        for ay in range(1, 13):
            for gun in (5, 15):
                self.ndvi(date(2024, ay, gun), 0.5)
        with mock.patch.object(hesap, "EN_COK_BELLEK", 2 * 100 * 4), \
                mock.patch.object(hesap.tempfile, "TemporaryFile",
                                  side_effect=tempfile.TemporaryFile) as dosya:
            self.assertEqual(len(self.hesapla(YIL).tarihler), 24)
            self.assertEqual(dosya.call_count, 0)
            self.hesapla(Istek("NDVI", YIL.baslangic, YIL.bitis))
            self.assertEqual(dosya.call_count, 1)

    def test_yillikta_bellekte_tek_ay_durur(self):
        n = 200
        for ay in range(1, 13):
            for gun in range(1, 9):
                self.ndvi(date(2024, ay, gun), 0.5, n=n)
        alan = kutu(SOL + 1, UST - 1999, SOL + 1999, UST - 1)
        tepe = {}
        for mod in (YILLIK, ARALIK):
            tracemalloc.start()
            self.hesapla(Istek("NDVI", YIL.baslangic, YIL.bitis, mod), alan)
            tepe[mod] = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
        # Süren okumalar ikisinde de aynı; fark 96 yerine 8 günlük yığından gelir.
        self.assertGreater(tepe[ARALIK] - tepe[YILLIK], 64 * 4 * n * n, tepe)

    # --- iptal

    def test_iptal_her_asamada(self):
        for i in range(4):
            self.ndvi(date(2024, 7, 5 + i), 0.5)
        for asama in ("aranıyor", "Bulutlar", "Görüntüler okunuyor", "Ortanca", "yazılıyor"):
            with self.subTest(asama=asama):
                durum = {"dur": False}

                def ilerleme(yuzde, mesaj):
                    durum["dur"] |= asama in mesaj

                with self.assertRaises(hesap.IptalEdildi):
                    self.hesapla(ilerleme=ilerleme, iptal=lambda: durum["dur"])
                self.kalinti_yok()

    def test_iptal_mevsimlikte(self):
        for ay in (6, 7, 8):
            self.ndvi(date(2024, ay, 5), 0.5)
        for asama in ("Bulutlar", "okunuyor: 1 / 3", "okunuyor: 3 / 3",
                      "ortalaması", "yazılıyor"):
            with self.subTest(asama=asama):
                gorulen = []
                with self.assertRaises(hesap.IptalEdildi):
                    self.hesapla(YAZ, ilerleme=lambda y, m: gorulen.append(m),
                                 iptal=lambda: any(asama in m for m in gorulen))
                self.kalinti_yok()

    def test_iptal_suren_okumayi_bekler(self):
        """Okuma sürerken dönülürse QGIS kapanışta çöküyor."""
        self.ndvi(date(2024, 7, 5), 0.5)
        dur, bitti = threading.Event(), []

        def yavas(*_):
            dur.set()
            time.sleep(0.5)
            bitti.append(1)
            raise RuntimeError("koptu")

        with mock.patch.object(hesap, "_oturt", yavas):
            with self.assertRaises(hesap.IptalEdildi):
                self.hesapla(iptal=dur.is_set)
        self.assertEqual(bitti, [1])  # bitti ve yeniden denenmedi
        self.assertEqual([t.name for t in threading.enumerate() if t.name.startswith("indeks")], [])

    def test_yanitsiz_sunucuda_iptal_sinirli(self):
        """Dosya başına tek yoklama yapılır; iptal bir zaman aşımından uzun sürmez."""
        sunucu = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(sunucu.close)
        s = self.ndvi(date(2024, 7, 5), 0.5)
        s.varliklar["scl"] = "http://127.0.0.1:{}/a.tif".format(sunucu.getsockname()[1])
        basla = time.monotonic()
        uzak = hesap._UZAK.replace("low_speed_time=10", "low_speed_time=2")
        with mock.patch.object(hesap, "_UZAK", uzak), self.assertRaises(hesap.IptalEdildi):
            self.hesapla(iptal=lambda: time.monotonic() - basla > 0.5)
        self.assertLess(time.monotonic() - basla, 5)

    def test_iptal_bloklar_arasinda(self):
        yol = self.tif(np.arange(60, dtype=np.uint16).reshape(30, 2), 10)
        bant = (veri := gdal.Open(yol)).GetRasterBand(1)
        np.testing.assert_array_equal(hesap._pencere(bant, 0, 3, 2, 29, hesap._Ag()),
                                      veri.ReadAsArray()[3:29])
        ag = hesap._Ag()
        ag.dur.set()
        with self.assertRaises(hesap.IptalEdildi):
            hesap._pencere(bant, 0, 0, 2, 30, ag)

    def test_gec_iptal_sonucu_bozmaz(self):
        self.ndvi(date(2024, 7, 5), 0.5)
        durum, tasi = {"dur": False}, os.replace

        def tasi_ve_iptal(*yollar):
            tasi(*yollar)
            durum["dur"] = True

        with mock.patch.object(hesap.os, "replace", tasi_ve_iptal):
            sonuc = self.hesapla(iptal=lambda: durum["dur"])
        self.assertEqual(sonuc.gecerli_yuzde, 100.0)
        self.assertTrue(os.path.exists(self.cikti))

    def test_tek_gun_bandi_okunamazsa_sonraki(self):
        os.remove(self.ndvi(date(2024, 7, 15), 0.1).varliklar["red"])
        for i in range(5):
            self.ndvi(date(2024, 7, 20 + i), 0.2, scl=4 if i == 4 else 9)
        yuzdeler = []
        sonuc = self.hesapla(tek("NDVI", date(2024, 7, 15)),
                             ilerleme=lambda y, m: yuzdeler.append(y))
        self.assertEqual((sonuc.tarihler, sonuc.okunamayan),
                         ([date(2024, 7, 24)], [date(2024, 7, 15)]))
        self.assertEqual(yuzdeler, sorted(yuzdeler))

    def test_ilerleme_geri_gitmez(self):
        for i in range(4):
            self.ndvi(date(2024, 7, 5 + i), 0.5)
            self.ndvi(date(2024, 8, 5 + i), 0.5)
        for istek in (TEMMUZ, tek("NDVI", date(2024, 7, 6)), YAZ,
                      Istek("NDVI", YAZ.baslangic, YAZ.bitis)):
            yuzdeler = []
            self.hesapla(istek, ilerleme=lambda y, m: yuzdeler.append(y))
            self.assertEqual(yuzdeler, sorted(yuzdeler))
            self.assertEqual((yuzdeler[0], yuzdeler[-1]), (0, 100))

    # --- hatalar

    def test_alan_hatalari(self):
        self.ndvi(date(2024, 7, 5), 0.5)
        halka = ALAN["coordinates"][0]
        durumlar = [
            ({}, "geçersiz"), (None, "geçersiz"),
            ({"type": "Point", "coordinates": [27, 38]}, "geçersiz"),
            ({"type": "Polygon", "coordinates": []}, "geçersiz"),
            ({"type": "Polygon", "coordinates": [["a"]]}, "geçersiz"),
            ({"type": "Polygon", "coordinates": [[halka[0], halka[2], halka[1], halka[3],
                                                  halka[0]]]}, "geçersiz"),
            ({"type": "Polygon", "coordinates": [[[200, 38], [201, 38], [201, 39], [200, 38]]]},
             "sınırlarının dışında"),
            (kutu(SOL, UST - 16000, SOL + 16000, UST), "256 km².*250 km²"),
            ({"type": "Polygon", "coordinates": [[[0, 0], [90, 0], [90, 60], [0, 0]]]},
             "çok büyük"),
            (kutu(SOL + 41, UST - 49, SOL + 49, UST - 41), "çok küçük"),
            (kutu(SOL + 46, UST - 200, SOL + 49, UST - 41), "çok küçük"),
            (kutu(SOL + 40, UST - 49, SOL + 50, UST - 40), "çok küçük"),
            (poligon([(SOL, UST), (SOL + 60000, UST - 60000), (SOL + 60000, UST - 60500)]),
             "derli toplu"),
        ]
        for sinir, mesaj in durumlar:
            with self.subTest(mesaj=mesaj, sinir=str(sinir)[:60]):
                with self.assertRaisesRegex(hesap.HesapHatasi, mesaj):
                    self.hesapla(sinir=sinir)
                self.kalinti_yok()

    def test_tam_bir_piksellik_alan(self):
        self.ndvi(date(2024, 7, 5), 0.5)
        self.hesapla(sinir=kutu(SOL + 100, UST - 110, SOL + 110, UST - 100))
        self.assertEqual(np.isfinite(self.oku()).sum(), 1)

    def test_istek_hatalari(self):
        for istek in (Istek("EVI", TEMMUZ.baslangic, TEMMUZ.bitis),
                      Istek("NDVI", date(2021, 12, 31), date(2022, 1, 31)),
                      Istek("NDVI", date(2024, 7, 2), date(2024, 7, 1)),
                      Istek("NDVI", TEMMUZ.baslangic, TEMMUZ.bitis, "haftalik"),
                      tek("NDVI", date(2027, 1, 1))):
            with self.assertRaises(hesap.HesapHatasi):
                self.hesapla(istek)

    def test_hicbiri_okunamaz(self):
        for i in range(2):
            for yol in self.ndvi(date(2024, 7, 5 + i), 0.5).varliklar.values():
                os.remove(yol)
        for istek in (TEMMUZ, tek("NDVI", date(2024, 7, 5))):
            with self.assertRaisesRegex(hesap.HesapHatasi, "okunamadı"):
                self.hesapla(istek)
        self.kalinti_yok()

    def test_gecici_okuma_hatasi_atlatilir(self):
        self.ndvi(date(2024, 7, 5), 0.5)
        asil, sayac = hesap._oturt, {}

        def aksak(yol, *girdi):
            sayac[yol] = sayac.get(yol, 0) + 1
            if sayac[yol] < 3:
                raise RuntimeError("koptu")
            return asil(yol, *girdi)

        with mock.patch.object(hesap, "_oturt", aksak):
            self.assertEqual(self.hesapla().okunamayan, [])
        self.assertEqual(set(sayac.values()), {3})

    # --- ağ: yerel sunucudan okunan dosyalar

    def sunucudan(self, bozuk=lambda ad: None, gecikme=lambda ad: 0):
        """Sahneleri HTTP'den sunar. bozuk(ad): None, "kapat", "sus" veya HTTP kodu."""
        klasor, istekler = self.klasor, []
        gdal.VSICurlClearCache()  # aynı kapı numarası yeniden gelirse önceki testin dosyası okunmasın

        class Yanit(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                ad = self.path.strip("/")
                istekler.append(ad)
                hal = bozuk(ad)
                if hal == "kapat":
                    return
                if hal == "sus":
                    time.sleep(8)
                    return
                if hal:
                    self.send_response(hal)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                time.sleep(gecikme(ad))
                veri = (klasor / ad).read_bytes()
                ilk, son = 0, len(veri) - 1
                if aralik := self.headers.get("Range"):
                    ilk, son = (int(v) for v in aralik.split("=")[1].split("-"))
                    son = min(son, len(veri) - 1)
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {ilk}-{son}/{len(veri)}")
                else:
                    self.send_response(200)
                self.send_header("Content-Length", str(son - ilk + 1))
                self.end_headers()
                try:
                    if self.command == "GET":
                        self.wfile.write(veri[ilk:son + 1])
                except OSError:  # okuyan vazgeçti
                    pass

            do_HEAD = do_GET

        class Sunucu(ThreadingHTTPServer):
            request_queue_size = 256  # varsayılan 5; yük altında bağlantı reddedip sahte ağ hatası üretiyordu

        sunucu = Sunucu(("127.0.0.1", 0), Yanit)
        sunucu.daemon_threads = True
        sunucu.handle_error = lambda *_: None  # okuyanın vazgeçmesi beklenen bir şey
        threading.Thread(target=sunucu.serve_forever, daemon=True).start()
        self.addCleanup(sunucu.server_close)
        self.addCleanup(sunucu.shutdown)
        for s in self.sahneler:
            for b, yol in s.varliklar.items():
                s.varliklar[b] = f"http://127.0.0.1:{sunucu.server_port}/{os.path.basename(yol)}"
        return istekler

    def bant_dosyalari(self, sahneler, bant="nir"):
        return {os.path.basename(s.varliklar[bant]) for s in sahneler}

    def test_ag_kopunca_kalan_gunler_denenmez(self):
        for i in range(40):
            self.ndvi(date(2024, 1 + i // 8, 1 + 3 * (i % 8)), 0.5)
        for bant, istek in (("nir", YIL), ("scl", YIL), ("nir", Istek("NDVI", *YIL_SINIRI))):
            with self.subTest(bant=bant, mod=istek.mod):
                yerel = [dict(s.varliklar) for s in self.sahneler]
                kopan = self.bant_dosyalari(self.sahneler[10:], bant)
                istekler = self.sunucudan(lambda ad: "kapat" if ad in kopan else None)
                with self.assertRaisesRegex(hesap.HesapHatasi, "İnternet bağlantısı koptu"):
                    self.hesapla(istek)
                self.assertLessEqual(len(kopan & set(istekler)),
                                     hesap.KOPUK_GUN + hesap._ETKIN_GUN)
                self.kalinti_yok()
                for s, v in zip(self.sahneler, yerel):
                    s.varliklar.update(v)

    def test_susan_sunucuda_bekleme_sinirli(self):
        for i in range(30):
            self.ndvi(date(2024, 7, 1 + i), 0.5)
        self.sunucudan(lambda ad: "sus")
        uzak = hesap._UZAK.replace("low_speed_time=10", "low_speed_time=1")
        basla = time.monotonic()
        with mock.patch.object(hesap, "_UZAK", uzak), mock.patch.object(hesap, "_KOPUK_SURE", 2):
            with self.assertRaisesRegex(hesap.HesapHatasi, "İnternet bağlantısı koptu"):
                self.hesapla()
        self.assertLess(time.monotonic() - basla, 9)

    def test_ayi_agdan_okunamayan_yil_basarili_sayilmaz(self):
        for ay in (6, 7, 8):
            for gun in (5, 15):
                self.ndvi(date(2024, ay, gun), 0.5)
        yerel = [dict(s.varliklar) for s in self.sahneler]
        for bant in ("nir", "scl"):
            for s, v in zip(self.sahneler, yerel):
                s.varliklar.update(v)
            kopan = self.bant_dosyalari(self.sahneler[2:4], bant)
            self.sunucudan(lambda ad: 503 if ad in kopan else None)
            with self.subTest(bant=bant):
                with self.assertRaisesRegex(hesap.HesapHatasi, "^Temmuz 2024 görüntüleri bağlantı"):
                    self.hesapla(YAZ)
                # Aralıkta harita çıkar ama ay "görüntüsü yok" diye gösterilmez.
                sonuc = self.hesapla(Istek("NDVI", YAZ.baslangic, YAZ.bitis))
                self.assertEqual((len(sonuc.okunamayan), sonuc.eksik_aylar, len(sonuc.aylar)),
                                 (2, [], 2))

    def test_sunucuda_olmayan_dosya_kopma_sayilmaz(self):
        for i in range(20):
            self.ndvi(date(2024, 6 + i // 10, 1 + i % 10), 0.5)
        self.ndvi(date(2024, 8, 5), 0.5)
        yok = self.bant_dosyalari(self.sahneler[10:20])
        istekler = self.sunucudan(lambda ad: 404 if ad in yok else None)
        sonuc = self.hesapla(YAZ)
        self.assertEqual((len(sonuc.okunamayan), sonuc.eksik_aylar), (10, [date(2024, 7, 1)]))
        for ad in yok:  # yanıtı belli olan dosya yeniden denenmez
            self.assertLessEqual(istekler.count(ad), 2)

    def test_konumu_belirsiz_dosya_okunamaz_sayilir(self):
        self.ndvi(date(2024, 7, 5), 0.5)
        yol = str(self.klasor / "srssiz.tif")
        gdal.GetDriverByName("GTiff").Create(yol, 40, 40, 1, gdal.GDT_UInt16)
        self.ndvi(date(2024, 7, 6), 0.5).varliklar["nir"] = yol
        self.assertEqual(self.hesapla().okunamayan, [date(2024, 7, 6)])

    def test_inen_ama_bozuk_dosya_ag_hatasi_sayilmaz(self):
        def html(yol):
            Path(yol).write_bytes(b"<html>bakim</html>" * 50)

        def bozuk_sikistirma(yol):
            veri = gdal.GetDriverByName("GTiff").CreateCopy(
                yol, gdal.Open(yol).GetDriver().CreateCopy(yol + ".kopya", gdal.Open(yol)),
                options=["COMPRESS=DEFLATE"])
            bant = veri.GetRasterBand(1)
            yerler = [int(bant.GetMetadataItem(f"BLOCK_{ad}_0_0", "TIFF"))
                      for ad in ("OFFSET", "SIZE")]
            bant = veri = None
            with open(yol, "r+b") as dosya:
                dosya.seek(yerler[0])
                dosya.write(b"\x55" * yerler[1])

        for boz in (html, bozuk_sikistirma):
            with self.subTest(boz=boz.__name__):
                self.sahneler = []
                for ay, sayi in ((6, 1), (7, 10), (8, 1)):
                    for i in range(sayi):
                        s = self.ndvi(date(2024, ay, 1 + i), 0.5)
                        if ay == 7:
                            boz(s.varliklar["nir"])
                self.sunucudan()
                sonuc = self.hesapla(YAZ)
                self.assertEqual((len(sonuc.okunamayan), sonuc.eksik_aylar),
                                 (10, [date(2024, 7, 1)]))

    def test_seyrek_ag_hatasi_isi_durdurmaz(self):
        for i in range(30):
            self.ndvi(date(2024, 7, 1 + i), 0.5)
        kopan = self.bant_dosyalari(self.sahneler[::4])
        self.sunucudan(lambda ad: 503 if ad in kopan else None)
        with mock.patch.object(hesap, "_ETKIN_GUN", 1):  # sıra belli olsun
            self.assertEqual(len(self.hesapla().okunamayan), 8)

    def test_hatada_esanli_okuma_azalir_sonra_artar(self):
        ag = hesap._Ag()
        ag.basarisiz()
        self.assertEqual(ag.sinir, 4)
        for _ in range(5):
            ag.basarisiz()
        self.assertEqual(ag.sinir, 2)
        girdi = []

        def oku():
            with ag.sira():
                girdi.append(ag.suren)
                time.sleep(0.02)

        isler = [threading.Thread(target=oku) for _ in range(8)]
        for i in isler:
            i.start()
        for i in isler:
            i.join()
        self.assertEqual((len(girdi), max(girdi), ag.suren), (8, 2, 0))
        for _ in range(100):
            ag.basarili()
        self.assertEqual(ag.sinir, hesap._IS_PARCACIGI)

    def test_yavas_agda_blok_blok_okunur(self):
        dizi = np.random.default_rng(1).integers(1, 9000, (1500, 2500), np.uint16)
        yol = str(self.klasor / "bloklu.tif")
        veri = gdal.GetDriverByName("GTiff").Create(
            yol, 2500, 1500, 1, gdal.GDT_UInt16,
            ["TILED=YES", "BLOCKXSIZE=1024", "BLOCKYSIZE=1024"])
        veri.GetRasterBand(1).WriteArray(dizi)
        veri = None
        bant = (veri := gdal.Open(yol)).GetRasterBand(1)
        cagri = []

        class Bant:
            GetBlockSize = staticmethod(bant.GetBlockSize)

            @staticmethod
            def ReadAsArray(*p):
                cagri.append(p)
                return bant.ReadAsArray(*p)

        for esik, beklenen in ((5, 2), (-1, 1 + 3)):  # ilk istek yavaş çıkınca gerisi bölünür
            cagri.clear()
            with mock.patch.object(hesap, "_YAVAS_ADIM", esik):
                okunan = hesap._pencere(Bant, 10, 20, 2490, 1480, hesap._Ag())
            np.testing.assert_array_equal(okunan, dizi[20:1480, 10:2490])
            self.assertEqual(len(cagri), beklenen)

    def test_kalan_sure_yazisi(self):
        self.assertEqual(hesap._kalan_yaz(3, 500), "")
        self.assertEqual(hesap._kalan_yaz(80, 30), "")
        self.assertEqual(hesap._kalan_yaz(80, 31), ", yaklaşık 1 dk kaldı")
        self.assertEqual(hesap._kalan_yaz(80, 200), ", yaklaşık 3 dk kaldı")
        for i in range(6):
            self.ndvi(date(2024, 7, 5 + i), 0.5)
        yazilar = []
        saat = itertools.count(0, 40)
        with mock.patch.object(hesap, "_IS_PARCACIGI", 1), \
                mock.patch.object(hesap, "_YAVAS_ADIM", 1e9), \
                mock.patch.object(hesap.time, "monotonic", lambda: next(saat)):
            self.hesapla(ilerleme=lambda y, m: yazilar.append(m))
        okuma = [y for y in yazilar if "okunuyor" in y]
        self.assertEqual(okuma[0], "Görüntüler okunuyor: 1 / 6")
        self.assertRegex(okuma[4], r"^Görüntüler okunuyor: 5 / 6, yaklaşık \d+ dk kaldı$")
        self.assertEqual(okuma[5], "Görüntüler okunuyor: 6 / 6")
        self.assertFalse(any("Bant" in y for y in yazilar))

    def test_kaynak_hatasi_iletilir(self):
        with mock.patch.object(stac, "ara", side_effect=stac.KaynakHatasi("ulaşılamadı")):
            with self.assertRaisesRegex(hesap.HesapHatasi, "ulaşılamadı"):
                self.hesapla()

    def test_yazilamayan_yer(self):
        self.ndvi(date(2024, 7, 5), 0.5)
        with self.assertRaisesRegex(hesap.HesapHatasi, "klasör"):
            hesap.hesapla(TEMMUZ, ALAN, str(self.klasor / "yok" / "a.tif"))
        kilitli = self.klasor / "kilitli"
        kilitli.mkdir()
        kilitli.chmod(0o500)
        self.addCleanup(kilitli.chmod, 0o700)
        with self.assertRaisesRegex(hesap.HesapHatasi, "yazılamadı"):
            hesap.hesapla(TEMMUZ, ALAN, str(kilitli / "a.tif"))

    def test_gdal_durumu_sizmaz(self):
        self.ndvi(date(2024, 7, 5), 0.5)
        istisna = gdal.GetUseExceptions(), ogr.GetUseExceptions(), osr.GetUseExceptions()
        ayar = gdal.GetConfigOptions()
        gorulen = []
        gdal.PushErrorHandler(lambda *hata: gorulen.append(hata))
        try:
            self.hesapla()
            gdal.Error(gdal.CE_Warning, 1, "deneme")
        finally:
            gdal.PopErrorHandler()
        self.assertEqual(len(gorulen), 1)  # hata işleyicisi yerinde duruyor
        self.assertEqual(gdal.GetConfigOptions(), ayar)
        self.assertEqual(
            (gdal.GetUseExceptions(), ogr.GetUseExceptions(), osr.GetUseExceptions()), istisna)

    def test_girdi_degismez(self):
        self.ndvi(date(2024, 7, 5), 0.5)
        once = json.dumps(ALAN)
        self.hesapla()
        self.assertEqual(json.dumps(ALAN), once)


class IstisnaKipiTesti(HesapTesti):
    """Aynı testler, GDAL istisnaları açıkken (QGIS'te başka eklenti açmış olabilir)."""

    def setUp(self):
        moduller = [m for m in (gdal, ogr, osr) if not m.GetUseExceptions()]
        for m in moduller:
            m.UseExceptions()
            self.addCleanup(m.DontUseExceptions)
        super().setUp()


if __name__ == "__main__":
    unittest.main()
