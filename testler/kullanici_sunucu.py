"""Gerçek QGIS'i dışarıdan, bir insanın yapabileceği eylemlerle kullandırır (bkz. kullanici.py).

QGIS bunu --code ile açılışta çalıştırır. INDEKS_CIKTI klasöründeki eylem.json'u okur, eylemleri
pencerenin piksellerine uygular, ekran görüntüsünü yazar. Eklentinin içine dokunmaz.
"""
import json, os, traceback
from pathlib import Path

from qgis.PyQt.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from qgis.PyQt.QtGui import QKeyEvent, QPainter, QWheelEvent
from qgis.PyQt.QtTest import QTest
from qgis.PyQt.QtWidgets import QApplication
from qgis.core import QgsProject
from qgis.utils import iface

KOK, CIKTI = Path(os.environ["INDEKS_KOK"]), Path(os.environ["INDEKS_CIKTI"])
pencere = iface.mainWindow()
TUS = {"enter": Qt.Key.Key_Return, "esc": Qt.Key.Key_Escape, "geri": Qt.Key.Key_Backspace,
       "sil": Qt.Key.Key_Delete, "tab": Qt.Key.Key_Tab, "yukari": Qt.Key.Key_Up, "asagi": Qt.Key.Key_Down,
       "sol": Qt.Key.Key_Left, "sag": Qt.Key.Key_Right}
DUGME = {"sol": Qt.MouseButton.LeftButton, "sag": Qt.MouseButton.RightButton}


def belgeleri_yonlendir(klasor):
    """Denemelerin haritaları kullanıcının Belgeler klasörüne yazılmasın."""
    from qgis.PyQt.QtCore import QStandardPaths
    from sentence_to_map import eklenti

    class Yer(QStandardPaths):
        writableLocation = staticmethod(lambda *_: str(klasor))
    eklenti.QStandardPaths = Yer


def acik_pencereler():
    ust = [w for w in QApplication.topLevelWidgets() if w.isVisible() and w is not pencere and w.width() > 1]
    return sorted(ust, key=lambda w: w is QApplication.activePopupWidget())


def hedef(x, y):
    """Görüntüdeki piksele denk gelen parça: açılır menü ve kutular önce."""
    yer = pencere.mapToGlobal(QPoint(x, y))
    for w in acik_pencereler()[::-1] + [pencere]:
        ic = w.mapFromGlobal(yer)
        if w.rect().contains(ic):
            parca = w.childAt(ic) or w
            return parca, parca.mapFromGlobal(yer)
    return pencere, QPoint(x, y)


def odaktaki():
    """Görünmez pencere hiç etkinleşmediği için QApplication.focusWidget() boş kalır."""
    return QApplication.activePopupWidget() or QApplication.focusWidget() or pencere.focusWidget() or pencere


def cek():
    goruntu = pencere.grab()
    p = QPainter(goruntu)
    for w in acik_pencereler():
        p.drawPixmap(pencere.mapFromGlobal(w.mapToGlobal(QPoint(0, 0))), w.grab())
    p.end()
    goruntu.save(str(CIKTI / "ekran.png"))


def yap(e):
    tur = e["yap"]
    if tur in ("tikla", "cift_tikla", "uzerine_gel"):
        w, n = hedef(e["x"], e["y"])
        QTest.mouseMove(w, n)
        dugme = DUGME[e.get("dugme", "sol")]
        if tur == "tikla":
            if dugme == Qt.MouseButton.LeftButton:
                odak = w
                while odak is not None and not odak.focusPolicy() & Qt.FocusPolicy.ClickFocus:
                    odak = odak.parentWidget()
                if odak is not None:
                    odak.setFocus()
            QTest.mouseClick(w, dugme, Qt.KeyboardModifier.NoModifier, n)
        elif tur == "cift_tikla":
            QTest.mouseClick(w, dugme, Qt.KeyboardModifier.NoModifier, n)
            QTest.mouseDClick(w, dugme, Qt.KeyboardModifier.NoModifier, n)
    elif tur == "surukle":
        # Parçaya giden mouseMove tuşu basılı saymaz; pencereye gidenler gerçek fare gibi dağıtılır.
        w, n = hedef(e["x"], e["y"])
        p, n = w.window().windowHandle(), w.mapTo(w.window(), n)
        fark = QPoint(e["x2"] - e["x"], e["y2"] - e["y"])
        QTest.mouseMove(p, n); QTest.qWait(20)
        QTest.mousePress(p, DUGME["sol"], Qt.KeyboardModifier.NoModifier, n)
        for k in range(1, 17):
            QTest.mouseMove(p, n + fark * k / 16); QTest.qWait(20)
        QTest.mouseRelease(p, DUGME["sol"], Qt.KeyboardModifier.NoModifier, n + fark)
    elif tur == "teker":  # adim > 0 yakınlaştırır / yukarı
        w, n = hedef(e["x"], e["y"])
        for _ in range(abs(e["adim"])):
            QApplication.sendEvent(w, QWheelEvent(
                QPointF(n), QPointF(w.mapToGlobal(n)), QPoint(), QPoint(0, 120 if e["adim"] > 0 else -120),
                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
            QTest.qWait(250)
    elif tur == "yaz":
        w = odaktaki()
        for h in e["metin"]:
            for t in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                QApplication.sendEvent(w, QKeyEvent(t, 0, Qt.KeyboardModifier.NoModifier, h))
            QTest.qWait(15)
    elif tur == "tus":
        w = odaktaki()
        for _ in range(e.get("kez", 1)):
            QTest.keyClick(w, TUS[e["tus"]])
    elif tur == "hepsini_sec":
        QTest.keyClick(odaktaki(), Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    elif tur == "bekle":
        QTest.qWait(int(1000 * min(30, e["sn"])))
    elif tur == "kapat":
        QgsProject.instance().setDirty(False)
        QTimer.singleShot(100, lambda: os._exit(0))
    else:
        raise ValueError(f"bilinmeyen eylem: {tur}")


def yokla():
    QTimer.singleShot(100, yokla)  # önce: menü açıkken iç döngüde de sürsün
    dosya = CIKTI / "eylem.json"
    if not dosya.exists():
        return
    is_ = json.loads(dosya.read_text())
    dosya.unlink()
    kuyruk = list(is_["eylemler"])
    hatalar = []

    def sonraki():
        if kuyruk:
            e = kuyruk.pop(0)
            tiklama = e["yap"] in ("tikla", "cift_tikla", "tus")
            if tiklama:
                QTimer.singleShot(300, sonraki)  # menü veya pencere açan tıklama, o kapanana dek dönmez
            try:
                yap(e)
            except Exception as h:
                hatalar.append(f"{e}: {h}")
            if not tiklama:
                QTimer.singleShot(100, sonraki)
        elif not bitti:
            bitti.append(1)
            QTimer.singleShot(500, tamam)

    def tamam():
        cek()
        (CIKTI / "yanit.json.t").write_text(json.dumps({"no": is_["no"], "hatalar": hatalar}, ensure_ascii=False))
        os.replace(CIKTI / "yanit.json.t", CIKTI / "yanit.json")

    bitti = []
    sonraki()


def ac():
    try:
        import pyplugin_installer
        from qgis import utils
        pyplugin_installer.instance().installFromZipFile(str(KOK / "sentence_to_map.zip"))
        if "sentence_to_map" not in utils.active_plugins:
            utils.updateAvailablePlugins(); utils.loadPlugin("sentence_to_map"); utils.startPlugin("sentence_to_map")
        belgeleri_yonlendir(CIKTI)
        pencere.showNormal(); pencere.resize(1440, 900)
        if not utils.plugins["sentence_to_map"].panel.isVisible():
            utils.plugins["sentence_to_map"].eylem.trigger()
        iface.messageBar().clearWidgets()
        QTimer.singleShot(1500, lambda: (cek(), (CIKTI / "hazir").write_text("evet")))
    except Exception:
        (CIKTI / "hazir").write_text(traceback.format_exc())
    yokla()


QTimer.singleShot(3000, ac)
