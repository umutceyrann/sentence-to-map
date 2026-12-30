"""Bir analizin haritasını ve CSV tablosunu Earth Engine'den gün gün indirilen veriyle yeniden hesaplar.

  ../.venv/bin/python -W ignore testler/gee_dogrula.py harita.tif tablo.csv NDVI gunluk|aylik|aralik|mevsimlik|yillik ['{"type":"Polygon",...}']

Eklentinin kodundan hiçbir şey kullanmaz. Tarihler CSV'deki "gun" satırlarıdır. Küçük alanlar içindir (en çok 1024 x 1024 piksel).
"""
import csv, json, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import ee
import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.warp import transform_geom
from datetime import timedelta

from gee_karsilastir import BANT, baglan

SAYILAR = ("ortanca", "ortalama", "std", "p10", "p90")


def gun_indir(gun, bant, izgara, sinir, kusak, maske):
    """O günün temiz pikselleri. Bir uydunun üst üste binen karolarından biri bulut diyorsa piksel kirlidir;
    aynı gün iki uydu geçtiyse daha çok temiz piksel veren önce gelir, kalanı öteki doldurur."""
    a, b = bant
    k = ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED").filterBounds(sinir).filterDate(
        gun.isoformat(), (gun + timedelta(days=1)).isoformat())
    kayit = k.aggregate_array("system:index").getInfo()
    if not kayit:
        return gun, None, False
    gecisler = {}  # "20250616T083559": o geçişin karoları
    for x in sorted(kayit, key=lambda x: (x.split("_")[-1][1:3] != kusak, x.split("_")[-1], x), reverse=True):
        gecisler.setdefault(x.split("_")[0], []).append(ee.Image("COPERNICUS/S2_SR_HARMONIZED/" + x))

    def deger(i):
        temiz = i.select("SCL").remap([0, 1, 3, 8, 9, 10, 11], [0] * 7, 1)
        x, y = i.select(a).toFloat(), i.select(b).toFloat()
        return x.subtract(y).divide(x.add(y)).rename("d").updateMask(temiz).updateMask(x.add(y).gt(0)).toFloat()

    def bulut(i):
        s = i.select("SCL")
        return s.remap([3, 8, 9, 10, 11], [1] * 5, 0).rename("b").updateMask(s.gt(1)).toFloat()

    katmanlar = []
    for ii in gecisler.values():
        kirli = ee.ImageCollection([bulut(i) for i in ii]).max().unmask(0)
        v = ee.data.computePixels({
            "expression": ee.ImageCollection([deger(i) for i in ii]).mosaic().updateMask(kirli.eq(0)).unmask(-9999).toFloat(),
            "fileFormat": "NUMPY_NDARRAY", "grid": izgara})
        v = v[v.dtype.names[0]].astype("f8")
        katmanlar.append(np.where(v == -9999, np.nan, v))
    katmanlar.sort(key=lambda v: -np.isfinite(np.where(maske, v, np.nan)).sum())
    ilk = katmanlar[0]
    for v in katmanlar[1:]:
        ilk = np.where(np.isfinite(ilk), ilk, v)
    return gun, ilk, len(gecisler) > 1


def ozetle(v):
    v = v[np.isfinite(v)]
    return dict(zip(SAYILAR, (np.median(v), v.mean(), v.std(), *np.percentile(v, (10, 90)))))


def main(tif, tablo, indeks, mod, poligon=None):
    baglan()
    with rasterio.open(tif) as d:
        biz, t = d.read(1).astype("f8"), d.transform
        kusak = d.crs.to_string()[-2:]
        sinir = ee.Geometry.Rectangle(list(d.bounds), d.crs.to_string(), False)
        izgara = {"dimensions": {"width": d.width, "height": d.height}, "crsCode": d.crs.to_string(),
                  "affineTransform": {"scaleX": t.a, "shearX": 0, "translateX": t.c, "shearY": 0, "scaleY": t.e, "translateY": t.f}}
    alan = biz != -9999
    icinde = alan  # poligon verilirse boş kalan pikseller de karşılaştırılır
    if poligon:
        icinde = geometry_mask([transform_geom("EPSG:4326", d.crs, json.loads(poligon))], biz.shape, t, invert=True)
    satirlar = list(csv.DictReader(open(tablo, encoding="utf-8-sig"), delimiter=";"))
    for s in satirlar:
        for k in (*SAYILAR, "gecerli_yuzde"):
            s[k] = float(s[k].replace(",", ".")) if s[k] else None
    gunler = [date.fromisoformat(s["baslangic"]) for s in satirlar if s["tur"] == "gun"]
    with ThreadPoolExecutor(8) as havuz:
        indirilen = list(havuz.map(lambda g: gun_indir(g, BANT[indeks], izgara, sinir, kusak, icinde), gunler))
    veri = {g: v for g, v, _ in indirilen if v is not None}
    np.seterr(all="ignore")
    aylar = {}
    for g in veri:
        aylar.setdefault(g.replace(day=1), []).append(veri[g])
    bilesik = {a: np.nanmedian(np.stack(v), 0) for a, v in aylar.items()}
    if mod in ("mevsimlik", "yillik"):
        donem = next(s for s in satirlar if s["tur"] == "harita")
        a, son = date.fromisoformat(donem["baslangic"]).replace(day=1), date.fromisoformat(donem["bitis"])
        toplam = (son.year - a.year) * 12 + son.month - a.month + 1
        yigin = np.stack(list(bilesik.values()))
        gee = np.nanmean(yigin, 0)
        gee[np.isfinite(yigin).sum(0) < (toplam + 1) // 2] = np.nan
    else:
        gee = np.nanmedian(np.stack(list(veri.values())), 0)
    ortak = alan & np.isfinite(gee)
    fark = abs(biz - gee)[ortak]
    sonuc = {"mod": mod, "indeks": indeks, "gun": len(gunler), "gee_gun": len(veri),
             "cift_urunlu_gun": [str(g) for g, _, c in indirilen if c], "piksel": int(alan.sum()), "yalniz_biz": int((alan & ~np.isfinite(gee)).sum()),
             "yalniz_gee": int((icinde & ~alan & np.isfinite(gee)).sum()), "ortak": int(ortak.sum()),
             "biz": round(float(np.median(biz[ortak])), 4), "gee": round(float(np.median(gee[ortak])), 4),
             "0.02den_yakin_%": round(float((fark < .02).mean() * 100), 2), "en_buyuk_fark": round(float(fark.max()), 4)}

    def tablo_farki(tur, kaynak):
        farklar = []
        for s in satirlar:
            g = date.fromisoformat(s["baslangic"]).replace(day=1) if tur == "ay" else date.fromisoformat(s["baslangic"])
            if s["tur"] == tur and g in kaynak:
                o = ozetle(np.where(icinde, kaynak[g], np.nan))
                farklar.append((max(abs(s[k] - o[k]) for k in SAYILAR if s[k] is not None), str(g)))
        return {"satir": len(farklar), "en_buyuk_fark": round(max(farklar)[0], 4), "gun": max(farklar)[1]} if farklar else None

    sonuc["gun_satirlari"] = tablo_farki("gun", veri)
    sonuc["ay_satirlari"] = tablo_farki("ay", bilesik)
    harita = next(s for s in satirlar if s["tur"] == "harita")
    o = ozetle(np.where(alan, gee, np.nan))
    sonuc["harita_satiri_farki"] = round(max(abs(harita[k] - o[k]) for k in SAYILAR), 4)
    print(json.dumps(sonuc, ensure_ascii=False))


if __name__ == "__main__":
    main(*sys.argv[1:])
