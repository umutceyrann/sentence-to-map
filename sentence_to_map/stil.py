"""Haritalar arasında değişmeyen değerler ve lejantlar."""

from qgis.PyQt.QtGui import QColor
from qgis.core import (
    QgsColorRampLegendNodeSettings,
    QgsColorRampShader,
    QgsMultiBandColorRenderer,
    QgsRasterShader,
    QgsSingleBandPseudoColorRenderer,
)


_DURAKLAR = {
    "NDVI": [
        (-0.2, "#854518", "Çok düşük"),
        (0.0, "#d8a560", "Düşük"),
        (0.2, "#fff2b0", "Seyrek bitki"),
        (0.5, "#84bf68", "Orta"),
        (0.9, "#00552e", "Yoğun bitki"),
    ],
    "NBR": [
        (-0.5, "#643866", "Çok düşük"),
        (-0.2, "#ab7054", "Çıplak/yanmış olabilir"),
        (0.0, "#f6efd6", "Sıfıra yakın"),
        (0.4, "#92bd79", "Orta"),
        (0.9, "#185635", "Yüksek"),
    ],
    "NDWI": [
        (-0.6, "#b99b72", "Düşük"),
        (-0.2, "#d9d4c6", "Negatif"),
        (0.0, "#efefef", "Sıfıra yakın"),
        (0.03, "#c4e0f3", "Su olabilir"),  # 0'ın üstü su sayılır; haritada da mavi görünsün
        (0.2, "#73b9e4", "Su olabilir"),
        (0.6, "#104788", "Yüksek"),
    ],
}


def gercek_renk(katman):
    """Dosya zaten 1-255 parlaklıkta; QGIS ayrıca germesin."""
    katman.setRenderer(QgsMultiBandColorRenderer(katman.dataProvider(), 1, 2, 3))


def uygula(katman, indeks):
    duraklar = _DURAKLAR[indeks]
    alt, ust = duraklar[0][0], duraklar[-1][0]
    rampa = QgsColorRampShader(alt, ust)
    rampa.setColorRampType(QgsColorRampShader.Interpolated)
    rampa.setClip(False)
    rampa.setColorRampItemList([
        QgsColorRampShader.ColorRampItem(
            deger, QColor(renk), str(deger).replace(".", ",") + "  " + etiket
        )
        for deger, renk, etiket in duraklar
    ])
    lejant = QgsColorRampLegendNodeSettings()
    lejant.setUseContinuousLegend(False)
    rampa.setLegendSettings(lejant)
    shader = QgsRasterShader(alt, ust)
    shader.setRasterShaderFunction(rampa)
    renderer = QgsSingleBandPseudoColorRenderer(katman.dataProvider(), 1, shader)
    renderer.setClassificationMin(alt)
    renderer.setClassificationMax(ust)
    renderer.setNodataColor(QColor(0, 0, 0, 0))
    katman.setRenderer(renderer)
