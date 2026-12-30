"""Görüntü aramasının ağa çıkmayan testleri.

testler/qgis_python.sh -m unittest discover -s testler -p "test_stac.py"
"""

import gzip
import json
import random
import sys
import threading
import time
import unittest
import urllib.error
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sentence_to_map"))
from cekirdek import stac

SINIR = {"type": "Polygon", "coordinates": [[[27, 38], [27.1, 38], [27.1, 38.1], [27, 38]]]}
ILK, SON = date(2022, 1, 1), date(2024, 12, 31)


def kayit(kimlik, gun, koleksiyon=stac.L2A, surum="05.11", bayrak=None, karo="MGRS-35SMC",
          kok="https://ornek/", **ek):
    ozellik = {"datetime": f"{gun}T09:00:00.000Z", "eo:cloud_cover": 5.5, "grid:code": karo,
               "proj:epsg": 32635, "s2:processing_baseline": surum, **ek}
    if bayrak is not None:
        ozellik["earthsearch:boa_offset_applied"] = bayrak
    return {
        "id": kimlik, "collection": koleksiyon, "properties": ozellik,
        "assets": {b: {"href": f"{kok}{kimlik}/{b}.tif",
                       "raster:bands": [{"scale": 0.0001, "offset": -0.1}]} for b in stac.BANTLAR},
    }


def http_hatasi(kod):
    return urllib.error.HTTPError(stac.ADRES, kod, "hata", {}, None)


class Kaynak:
    """Sıradaki yanıtları koleksiyona göre veren sahte ağ."""

    def __init__(self, c1=(), l2a=()):
        self.yanitlar = {stac.C1: list(c1), stac.L2A: list(l2a)}
        self.istekler = []

    def __call__(self, adres, govde):
        self.istekler.append((adres, govde))
        sira = self.yanitlar[govde["collections"][0]]
        yanit = sira.pop(0) if sira else []
        if isinstance(yanit, Exception):
            raise yanit
        return {"features": yanit, "links": []} if isinstance(yanit, list) else yanit


class StacTesti(unittest.TestCase):
    def setUp(self):
        yama = mock.patch.object(stac, "_BEKLEMELER", (0, 0, 0))
        yama.start()
        self.addCleanup(yama.stop)

    def ara(self, c1=(), l2a=(), **ek):
        self.kaynak = Kaynak([list(c1)], [list(l2a)])
        return stac.ara(SINIR, ILK, SON, getir=self.kaynak, **ek)

    def test_c1_ofseti(self):
        sahne, = self.ara(c1=[kayit("a", "2024-07-30", stac.C1)])
        self.assertEqual((sahne.kimlik, sahne.tarih, sahne.bulut), ("a", date(2024, 7, 30), 5.5))
        self.assertEqual((sahne.karo, sahne.epsg), ("35SMC", 32635))
        self.assertEqual(sahne.ofset["nir"], -0.1)
        self.assertEqual(sahne.olcek["nir"], 0.0001)
        self.assertEqual(sahne.varliklar["scl"], "https://ornek/a/scl.tif")

    def test_l2a_kurali(self):
        durumlar = [
            # sürüm, bayrak, gün, kullanılır mı
            ("05.11", True, "2024-07-30", True),
            ("04.00", True, "2022-02-10", True),
            ("03.01", False, "2022-01-10", True),
            ("03.01", False, "2022-02-10", True),
            ("04.00", False, "2022-01-24", True),
            ("04.00", False, "2022-01-25", False),
            ("04.00", None, "2022-02-10", False),
            ("05.10", False, "2022-03-12", False),
            ("04.00", False, "2022-03-13", True),
            ("05.11", None, "2024-07-30", True),
            (None, True, "2024-07-30", True),
            (None, None, "2024-07-30", False),
        ]
        for surum, bayrak, gun, beklenen in durumlar:
            with self.subTest(surum=surum, bayrak=bayrak, gun=gun):
                sonuc = self.ara(l2a=[kayit("x", gun, surum=surum, bayrak=bayrak)])
                self.assertEqual(len(sonuc), beklenen)
                if beklenen:  # metaveri -0.1 dese de uygulanmaz
                    self.assertEqual(set(sonuc[0].ofset.values()), {0.0})

    def test_tekillestirme(self):
        sonuc = self.ara(
            c1=[kayit("c1", "2024-07-30", stac.C1, "05.00")],
            l2a=[
                kayit("l2a", "2024-07-30", surum="05.11", bayrak=True),
                kayit("baska-karo", "2024-07-30", bayrak=True, karo="MGRS-35SNC"),
                kayit("eski", "2024-07-25", surum="05.09", bayrak=True),
                kayit("yeni", "2024-07-25", surum="05.10", bayrak=True),
                kayit("eski2", "2024-07-25", surum="04.00", bayrak=True),
            ],
        )
        self.assertEqual([s.kimlik for s in sonuc], ["yeni", "c1", "baska-karo"])

    def test_ayni_gun_iki_uydu(self):
        def cift(kimlik, uydu, saat, surum="05.11", **ek):
            return kayit(kimlik, "2025-06-16", surum=surum, platform=uydu,
                         **{"s2:datatake_id": f"G{uydu}_20250616T{saat}_052142_N{surum}"}, **ek)

        sonuc = self.ara(
            c1=[cift("a", "S2A", "083741", koleksiyon=stac.C1)],
            l2a=[cift("a-l2a", "S2A", "083741", bayrak=True),
                 cift("b-eski", "S2B", "082559", "05.10", bayrak=True),
                 cift("b", "S2B", "082559", bayrak=True),
                 cift("b-sonraki-gecis", "S2B", "100559", bayrak=True)])
        self.assertEqual({s.kimlik for s in sonuc}, {"a", "b", "b-sonraki-gecis"})
        self.assertEqual(len({s.gecis for s in sonuc}), 3)
        # Çekim kimliği yoksa uydu adı ayırır.
        sonuc = self.ara(l2a=[kayit("a", "2025-06-16", platform="sentinel-2a"),
                              kayit("b", "2025-06-16", platform="sentinel-2b")])
        self.assertEqual([s.gecis for s in sonuc], ["sentinel-2a", "sentinel-2b"])

    def serit(self, kimlik, saat, surum="05.11", gun="2024-07-18", **ek):
        g = gun.replace("-", "")
        return kayit(kimlik, gun, surum=surum, **{
            "s2:datatake_id": f"GS2B_{g}T081609_038471_N{surum}",
            "s2:datastrip_id": f"S2B_OPER_MSI_L2A_DS_2BPS_{g}T103602_S{g}T{saat}_N{surum}", **ek})

    def test_ayni_gecisin_iki_seridi(self):
        sonuc = self.ara(
            c1=[self.serit("c1-a", "082953", koleksiyon=stac.C1)],
            l2a=[self.serit("S2B_35SMC_20240718_0_L2A", "082953", bayrak=True),
                 self.serit("S2B_35SMC_20240718_1_L2A", "081716", bayrak=True),
                 self.serit("eski-surum", "081716", "05.10", bayrak=True)])
        # _0 ile _1 iki ayrı şerit; aynı şeridin koleksiyonu ve sürümü ise tekilleşir.
        self.assertEqual([s.kimlik for s in sonuc], ["S2B_35SMC_20240718_1_L2A", "c1-a"])
        self.assertEqual({s.gecis for s in sonuc}, {"GS2B_20240718T081609_038471"})
        # Aynı şeridin yeniden yayımı (_0 ve _1) tek sahnedir.
        sonuc = self.ara(l2a=[self.serit("x_0_L2A", "081716", "05.10", bayrak=True),
                              self.serit("x_1_L2A", "081716", bayrak=True)])
        self.assertEqual([s.kimlik for s in sonuc], ["x_1_L2A"])
        # Şerit kimliği yoksa geçiş ayırır.
        for yok in (None, "", "bozuk"):
            sonuc = self.ara(l2a=[self.serit("a", "081716", bayrak=True, **{"s2:datastrip_id": yok}),
                                  self.serit("b", "082953", bayrak=True, **{"s2:datastrip_id": yok})])
            self.assertEqual(len(sonuc), 1)

    def test_atilan_serit(self):
        ek = {"surum": "04.00", "gun": "2022-02-10"}
        sonuc = self.ara(l2a=[self.serit("a", "081716", bayrak=False, **ek),
                              self.serit("b", "082953", bayrak=True, **ek)])
        self.assertEqual(([s.kimlik for s in sonuc], sonuc.atilan), (["b"], {date(2022, 2, 10)}))
        sonuc = self.ara(c1=[self.serit("c", "081716", koleksiyon=stac.C1, **ek)],
                         l2a=[self.serit("a", "081716", bayrak=False, **ek)])
        self.assertEqual(sonuc.atilan, frozenset())

    def test_atilan_gunler(self):
        sonuc = self.ara(
            c1=[kayit("c1", "2022-02-15", stac.C1)],
            l2a=[kayit("x", "2022-02-10", surum="04.00", bayrak=False),
                 kayit("y", "2022-02-15", surum="04.00", bayrak=False),  # c1'de sağlamı var
                 kayit("z", "2022-02-20", surum="04.00", bayrak=True),
                 kayit("s", "2022-02-25", surum=None),  # başka nedenle elendi
                 kayit("t", "2022-03-20", surum="04.00", bayrak=False)])
        self.assertEqual([s.kimlik for s in sonuc], ["c1", "z", "t"])
        self.assertEqual(sonuc.atilan, {date(2022, 2, 10)})
        self.assertEqual(self.ara().atilan, frozenset())

    def test_https_olmayan_c1_yerine_l2a(self):
        sonuc = self.ara(
            c1=[kayit("c1", "2024-07-30", stac.C1, kok="s3://ornek/")],
            l2a=[kayit("l2a", "2024-07-30", bayrak=True)],
        )
        self.assertEqual([s.kimlik for s in sonuc], ["l2a"])

    def test_eksik_bant_ve_bulut(self):
        eksik = kayit("eksik", "2024-07-30", stac.C1)
        del eksik["assets"]["swir22"]
        bulutsuz = kayit("bilinmiyor", "2024-07-25", stac.C1)
        del bulutsuz["properties"]["eo:cloud_cover"]
        sonuc = self.ara(c1=[eksik, bulutsuz])
        self.assertEqual([(s.kimlik, s.bulut) for s in sonuc], [("bilinmiyor", 100.0)])

    def test_bozuk_kayit_sessizce_gecilmez(self):
        bozuk = kayit("a", "2024-07-30", stac.C1)
        del bozuk["properties"]["grid:code"]
        with self.assertRaisesRegex(stac.KaynakHatasi, "beklenen biçimde"):
            self.ara(c1=[bozuk])

    def test_sayfalama(self):
        def sayfa(kimlik, gun, govde=None, **ek):
            bag = [{"rel": "next", "href": stac.ADRES, "body": govde, **ek}] if govde else []
            return {"features": [kayit(kimlik, gun, stac.C1)], "links": bag}

        tam = {"collections": [stac.C1], "next": "2"}
        kaynak = Kaynak([sayfa("a", "2024-07-01", tam),
                         sayfa("b", "2024-07-06", {"next": "3"}, merge=True),
                         sayfa("c", "2024-07-11")])
        sonuc = stac.ara(SINIR, ILK, SON, getir=kaynak)
        self.assertEqual([s.kimlik for s in sonuc], ["a", "b", "c"])
        govdeler = [g for _, g in kaynak.istekler if g["collections"] == [stac.C1]]
        self.assertEqual(govdeler[0]["datetime"], "2022-01-01T00:00:00Z/2024-12-31T23:59:59Z")
        self.assertEqual(govdeler[1], tam)
        self.assertEqual(govdeler[2], {**tam, "next": "3"})

    def test_guvensiz_sonraki_adres(self):
        kotu = {"features": [kayit("a", "2024-07-01", stac.C1)],
                "links": [{"rel": "next", "href": "file:///etc/hosts"}]}
        with self.assertRaises(stac.KaynakHatasi):
            stac.ara(SINIR, ILK, SON, getir=Kaynak([kotu]))

    def test_yeniden_deneme(self):
        for hata in (http_hatasi(429), http_hatasi(503), urllib.error.URLError("koptu"),
                     TimeoutError(), ConnectionResetError(), ValueError("bozuk json"), {"hata": 1}):
            with self.subTest(hata=hata):
                kaynak = Kaynak([hata, hata, [kayit("a", "2024-07-01", stac.C1)]])
                self.assertEqual(len(stac.ara(SINIR, ILK, SON, getir=kaynak)), 1)

    def test_vazgecme(self):
        kaynak = Kaynak([http_hatasi(503)] * 10)
        with self.assertRaisesRegex(stac.KaynakHatasi, "HTTP 503"):
            stac.ara(SINIR, ILK, SON, getir=kaynak)
        self.assertEqual(sum(g["collections"] == [stac.C1] for _, g in kaynak.istekler), 4)
        with self.assertRaisesRegex(stac.KaynakHatasi, "ulaşılamadı"):
            stac.ara(SINIR, ILK, SON, getir=Kaynak([OSError()] * 10))

    def test_kalici_hata_yeniden_denenmez(self):
        kaynak = Kaynak([http_hatasi(400)] * 10)
        with self.assertRaisesRegex(stac.KaynakHatasi, "HTTP 400"):
            stac.ara(SINIR, ILK, SON, getir=kaynak)
        self.assertEqual(sum(g["collections"] == [stac.C1] for _, g in kaynak.istekler), 1)

    def test_biri_dusunce_oteki_beklemez(self):
        def kaynak(adres, govde):
            raise http_hatasi(400) if govde["collections"] == [stac.L2A] else OSError()

        basla = time.monotonic()
        with mock.patch.object(stac, "_BEKLEMELER", (30,)):
            with self.assertRaisesRegex(stac.KaynakHatasi, "HTTP 400"):
                stac.ara(SINIR, ILK, SON, getir=kaynak)
        self.assertLess(time.monotonic() - basla, 3)

    def test_yinelenen_koseler_gonderilmez(self):
        a, b, c = [27, 38], [27.1, 38], [27.1, 38.1]
        halka, temiz = [a, a, b, b, b, c, a, a], [a, b, c, a]
        for sinir, beklenen in (
            ({"type": "Polygon", "coordinates": [halka, temiz]}, [temiz, temiz]),
            ({"type": "MultiPolygon", "coordinates": [[halka], [temiz]]}, [[temiz], [temiz]]),
            ({"type": "Polygon", "coordinates": [[(*n, 5.0) for n in halka]]},
             [[(*n, 5.0) for n in temiz]]),
        ):
            once = repr(sinir)
            kaynak = Kaynak()
            stac.ara(sinir, ILK, SON, getir=kaynak)
            for _, govde in kaynak.istekler:
                self.assertEqual(govde["intersects"], {**sinir, "coordinates": beklenen})
            self.assertEqual(repr(sinir), once)

    # --- gerçek HTTP okuması, yerel sunucuyla

    def sunucu(self, govde, bekle=0.0, parca=1 << 20, uzunluk=None):
        class Yanit(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(uzunluk or len(govde)))
                self.end_headers()
                try:
                    for i in range(0, len(govde), parca):
                        self.wfile.write(govde[i:i + parca])
                        time.sleep(bekle)
                except OSError:
                    pass

        s = ThreadingHTTPServer(("127.0.0.1", 0), Yanit)
        s.daemon_threads = True
        s.handle_error = lambda *_: None  # okuyanın vazgeçmesi beklenen bir şey
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        return f"http://127.0.0.1:{s.server_port}/"

    def test_parcali_okuma(self):
        sayfa = {"features": [{"id": random.Random(i).random()} for i in range(30000)]}
        govde = gzip.compress(json.dumps(sayfa).encode())
        self.assertGreater(len(govde), 3 * 65536)
        adres = self.sunucu(govde, parca=50000)
        self.assertEqual(stac._getir(adres, {}, lambda: False), sayfa)
        # Yarıda kesilen yanıt eksik sonuç değil, yeniden denenecek bir hatadır.
        with self.assertRaises(stac._AG_HATALARI):
            stac._getir(self.sunucu(govde[:-1000], uzunluk=len(govde)), {}, lambda: False)

    def test_damlayan_yanitta_iptal_ve_sure_siniri(self):
        adres = self.sunucu(bytes(10000), bekle=0.05, parca=10)
        basla = time.monotonic()
        with self.assertRaises(stac.IptalEdildi):
            stac._getir(adres, {}, lambda: time.monotonic() - basla > 0.5)
        self.assertLess(time.monotonic() - basla, 2)
        basla = time.monotonic()
        with mock.patch.object(stac, "_TOPLAM_SURE", 0.5), self.assertRaises(TimeoutError):
            stac._getir(adres, {}, lambda: False)
        self.assertLess(time.monotonic() - basla, 2)

    def test_iptal(self):
        with self.assertRaises(stac.IptalEdildi):
            self.ara(iptal=lambda: True)
        # Uzun bekleme sırasında da durur.
        cagrilar = iter([False] * 6)
        with mock.patch.object(stac, "_BEKLEMELER", (60,)), self.assertRaises(stac.IptalEdildi):
            stac.ara(SINIR, ILK, SON, getir=Kaynak([OSError()], [OSError()]),
                     iptal=lambda: next(cagrilar, True))


if __name__ == "__main__":
    unittest.main()
