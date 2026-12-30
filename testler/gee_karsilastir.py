"""Eklentinin ürettiği haritayı Google Earth Engine ile piksel piksel karşılaştırır.

Kullanım (port-proje klasöründeki Python ile):
  ../.venv/bin/python testler/gee_karsilastir.py harita.tif NDVI 2024-07-14[,2024-07-19,...]
Tarihler eklentinin gerçekten kullandığı günlerdir. Kaynak: COPERNICUS/S2_SR_HARMONIZED
(ofset Google tarafından düzeltilir, eklentinin kodundan ve arşivinden bağımsızdır).
"""
import os, sys
from datetime import date, timedelta
from pathlib import Path

import ee
import numpy as np
import rasterio

BANT = {"NDVI": ("B8", "B4"), "NDWI": ("B3", "B8"), "NBR": ("B8A", "B12")}


def baglan():
    for s in (Path(__file__).resolve().parents[2] / ".env").read_text().splitlines():
        if s.startswith("EE_PROJECT="):
            os.environ["EE_PROJECT"] = s.split("=", 1)[1].strip().strip("'\"")
    ee.Initialize(project=os.environ["EE_PROJECT"])


def gee_harita(yol, indeks, gunler):
    with rasterio.open(yol) as d:
        t, crs, en, boy, biz = d.transform, d.crs.to_string(), d.width, d.height, d.read(1)
        sinir = ee.Geometry.Rectangle(list(d.bounds), crs, False)
    a, b = BANT[indeks]

    karolar = ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED").filterBounds(sinir).filterDate(
        min(gunler).isoformat(), (max(gunler) + timedelta(days=1)).isoformat()).aggregate_array("MGRS_TILE").distinct().getInfo()

    def gun_goruntu(g):
        k = ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED").filterBounds(sinir).filterDate(
            g.isoformat(), (g + timedelta(days=1)).isoformat())

        def tek(i):
            s = i.select("SCL")
            temiz = s.remap([0, 1, 3, 8, 9, 10, 11], [0] * 7, 1)
            x, y = i.select(a).toFloat(), i.select(b).toFloat()
            return x.subtract(y).divide(x.add(y)).rename("d").updateMask(temiz).updateMask(x.gt(0).Or(y.gt(0))).toFloat()
        # Üst üste binen karolarda eklentiyle aynı sıra: önce haritanın kuşağı, sonra karo adı.
        # Earth Engine'de aynı karonun iki ürünü varsa sonraki alınır. mosaic() sonuncuyu üste koyar.
        sira = sorted(karolar, key=lambda z: (z[:2] != crs[-2:], z), reverse=True)
        hepsi = ee.ImageCollection([])
        for z in sira:
            hepsi = hepsi.merge(k.filter(ee.Filter.eq("MGRS_TILE", z)).sort("system:index").map(tek))
        return hepsi.mosaic(), k.size()

    ciftler = [gun_goruntu(g) for g in gunler]
    adet = ee.List([n for _, n in ciftler]).getInfo()
    seri = ee.ImageCollection([g for (g, _), n in zip(ciftler, adet) if n])
    img = seri.reduce(ee.Reducer.median()).unmask(-9999).toFloat()
    parca, cikti = 1024, np.empty((boy, en), "f4")
    for r in range(0, boy, parca):
        for c in range(0, en, parca):
            h, w = min(parca, boy - r), min(parca, en - c)
            v = ee.data.computePixels({"expression": img, "fileFormat": "NUMPY_NDARRAY", "grid": {
                "dimensions": {"width": w, "height": h}, "crsCode": crs,
                "affineTransform": {"scaleX": t.a, "shearX": 0, "translateX": t.c + c * t.a,
                                    "shearY": 0, "scaleY": t.e, "translateY": t.f + r * t.e}}})
            cikti[r:r + h, c:c + w] = v[v.dtype.names[0]]
    return biz, cikti, adet


def karsilastir(yol, indeks, gunler):
    biz, gee, adet = gee_harita(yol, indeks, gunler)
    ic, dis = biz != -9999, gee != -9999
    o = ic & dis; f = (biz - gee)[o]
    return {"indeks": indeks, "gun": len(gunler), "gee_goruntu": adet, "bizim_piksel": int(ic.sum()), "ortak": int(o.sum()),
            "yalniz_bizde": int((ic & ~dis).sum()), "ortanca_biz": round(float(np.median(biz[o])), 4),
            "ortanca_gee": round(float(np.median(gee[o])), 4), "ortanca_mutlak_fark": round(float(np.median(abs(f))), 5),
            "%95_mutlak_fark": round(float(np.percentile(abs(f), 95)), 5), "0.02'den_yakin_%": round(float((abs(f) < .02).mean() * 100), 2),
            "korelasyon": round(float(np.corrcoef(biz[o], gee[o])[0, 1]), 5)}


if __name__ == "__main__":
    baglan()
    print(karsilastir(sys.argv[1], sys.argv[2], [date.fromisoformat(x) for x in sys.argv[3].split(",")]))
