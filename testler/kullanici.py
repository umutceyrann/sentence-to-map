"""Eklentiyi bir insan gibi kullan: ekrana bak, tıkla, yaz.

  kullanici.py KLASOR ac                     QGIS'i görünmez pencerede açar
  kullanici.py KLASOR '[{"yap": ...}, ...]'  eylemleri sırayla yapar, yeni ekran görüntüsünü KLASOR/ekran.png'ye yazar
Eylemler: tikla/cift_tikla/uzerine_gel {x,y,dugme:sol|sag}, surukle {x,y,x2,y2}, teker {x,y,adim},
yaz {metin}, tus {tus:enter|esc|geri|sil|tab|yukari|asagi|sol|sag, kez}, hepsini_sec, bekle {sn}, kapat
"""
import json, os, shutil, subprocess, sys, time
from pathlib import Path

KOK = Path(__file__).resolve().parents[1]
UYG = os.environ.get("QGIS_UYG", "/Applications/QGIS-final-4_4_1.app")
klasor = Path(sys.argv[1]).resolve()


def bekle(yol, sn):
    son = time.time() + sn
    while not yol.exists():
        if time.time() > son:
            sys.exit("QGIS yanıt vermedi.")
        time.sleep(0.1)


if sys.argv[2] == "ac":
    klasor.mkdir(parents=True, exist_ok=True)
    ortam = dict(os.environ, INDEKS_KOK=str(KOK), INDEKS_CIKTI=str(klasor), QT_QPA_PLATFORM=f"offscreen:configfile={KOK}/testler/ekran.json",
                 PYTHONDONTWRITEBYTECODE="1")
    ayar = klasor / "profil/profiles/default/qgis.org"
    ayar.mkdir(parents=True, exist_ok=True)
    for ad in ("QGIS3.ini", "QGIS4.ini"):
        shutil.copy(KOK / "testler/profil.ini", ayar / ad)
    subprocess.Popen(
        ["/usr/bin/sandbox-exec", "-f", str(KOK / "testler/anahtarsiz.sb"),
         next((Path(UYG) / "Contents/MacOS").glob("QGIS*")), "--nologo", "--noversioncheck",
         "--profiles-path", str(klasor / "profil"), "--code", str(KOK / "testler/kullanici_sunucu.py")],
        env=ortam, stdout=open(klasor / "qgis.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
    bekle(klasor / "hazir", 60)
    print((klasor / "hazir").read_text())
else:
    no = time.time_ns()
    (klasor / "yanit.json").unlink(missing_ok=True)
    (klasor / "eylem.json.t").write_text(json.dumps({"no": no, "eylemler": json.loads(sys.argv[2])}))
    os.replace(klasor / "eylem.json.t", klasor / "eylem.json")
    if "kapat" in sys.argv[2]:
        sys.exit("kapatıldı")
    bekle(klasor / "yanit.json", 100)
    print((klasor / "yanit.json").read_text())
print("ekran:", klasor / "ekran.png", "(1440 x 900)")
