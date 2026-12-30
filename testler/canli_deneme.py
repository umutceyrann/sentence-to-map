"""Gerçek veriyle küçük denemeler (ağa çıkar).

testler/qgis_python.sh testler/canli_deneme.py CIKTI_KLASORU [deneme adları]
"""

import os
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np
from osgeo import gdal, osr

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sentence_to_map"))
from cekirdek import hesap
from cekirdek.komut import Istek


def kutu(boylam, enlem, yari=0.005):
    b0, b1, e0, e1 = boylam - yari, boylam + yari, enlem - yari, enlem + yari
    return {"type": "Polygon",
            "coordinates": [[[b0, e0], [b1, e0], [b1, e1], [b0, e1], [b0, e0]]]}


def ay(indeks, yil, sira, son):
    return Istek(indeks, date(yil, sira, 1), date(yil, sira, son), "aylik")


# ad: (istek, alan, {nokta adı: (boylam, enlem)})
DENEMELER = {
    "konya_ndvi": (ay("NDVI", 2024, 7, 31), kutu(32.75, 37.60), {}),
    "egirdir_ndwi": (
        ay("NDWI", 2024, 7, 31), kutu(30.855, 38.03, 0.03),
        {"su": (30.875, 38.03), "kara": (30.829, 38.056)}),
    "marmaris_nbr": (ay("NBR", 2022, 7, 31), kutu(28.33, 36.88, 0.01), {}),
    "konya_tek_gun": (
        Istek("NDVI", date(2024, 7, 14), date(2024, 7, 14), "gunluk"), kutu(32.75, 37.60), {}),
    "konya_yil": (
        Istek("NDVI", date(2023, 1, 1), date(2023, 12, 31), "yillik"), kutu(32.75, 37.60), {}),
    "izmir_yil": (  # iki karonun örtüştüğü yer, yılın kayıtları çoğunlukla l2a
        Istek("NDVI", date(2022, 4, 1), date(2023, 3, 31), "aralik"), kutu(27.1, 38.2), {}),
    "kusak_siniri": (ay("NDVI", 2024, 7, 31), kutu(30.0, 37.75), {}),
}


def noktada(yol, boylam, enlem):
    """Noktanın çevresindeki 5 x 5 pikselin en küçük ve en büyük değeri."""
    veri = gdal.Open(yol)
    wgs = osr.SpatialReference()
    wgs.ImportFromEPSG(4326)
    wgs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    x, y, _ = osr.CoordinateTransformation(wgs, veri.GetSpatialRef()).TransformPoint(boylam, enlem)
    x0, dx, _, y0, _, dy = veri.GetGeoTransform()
    parca = veri.GetRasterBand(1).ReadAsArray(
        int((x - x0) / dx) - 2, int((y - y0) / dy) - 2, 5, 5)
    return float(parca.min()), float(parca.max())


def dene(ad, klasor):
    istek, alan, noktalar = DENEMELER[ad]
    asamalar = {}
    basla = time.monotonic()

    def ilerleme(_, mesaj):
        asamalar.setdefault(mesaj.split(" (")[0], round(time.monotonic() - basla, 1))

    sonuc = hesap.hesapla(istek, alan, os.path.join(klasor, f"{ad}.tif"), ilerleme)
    sure = time.monotonic() - basla
    veri = gdal.Open(sonuc.yol)
    dizi = veri.ReadAsArray()
    gecerli = dizi[dizi != -9999]
    print(f"{ad}: {istek.indeks} {istek.baslangic} - {istek.bitis}, {sure:.1f} s")
    print(f"  {dizi.shape[1]} x {dizi.shape[0]} piksel, {veri.GetGeoTransform()[1]:.0f} m, "
          f"EPSG:{veri.GetSpatialRef().GetAuthorityCode(None)}, geçerli %{sonuc.gecerli_yuzde:.1f}")
    print(f"  min {gecerli.min():.3f}  ortanca {np.median(gecerli):.3f}  maks {gecerli.max():.3f}")
    print(f"  {len(sonuc.tarihler)} tarih: {', '.join(map(str, sonuc.tarihler))}")
    if sonuc.neden:
        print(f"  istenen gün kullanılmadı: {sonuc.neden}")
    if sonuc.okunamayan:
        print(f"  okunamayan: {', '.join(map(str, sonuc.okunamayan))}")
    for nokta, yer in noktalar.items():
        print("  {} noktası (5 x 5): {:.3f} .. {:.3f}".format(nokta, *noktada(sonuc.yol, *yer)))
    print(f"  aşamaların başlangıcı (s): {asamalar}", flush=True)


if __name__ == "__main__":
    gdal.UseExceptions()
    osr.UseExceptions()
    for ad in sys.argv[2:] or DENEMELER:
        dene(ad, sys.argv[1])
