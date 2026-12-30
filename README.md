# Sentence to Map

[Türkçe](README.tr.md)

QGIS plugin. Draw an area, type a sentence, and get an NDVI, NBR or NDWI map from Sentinel-2 with a true-colour satellite image, a day-by-day chart and a report.

> July 2025 greenness

![Greenness map of a field near Konya](ornekler/qgis.webp)

Illustrated guide: [umutceyran.com/indeks-haritasi](https://umutceyran.com/indeks-haritasi/?lang=en#kilavuz)

## Use
1. Click the **Sentence to Map** button in the toolbar. The panel is in Turkish; sentences can be in English or Turkish.
2. Type one topic and one period: `July 2025 greenness`, `water in summer 2024`, `August 2022 burned area`.
3. Click **Alan çiz** (draw area). Left-click adds corners, right-click finishes.
4. Click **Analizi başlat** (start). **Dışa aktar** exports PDF, PNG and CSV.

No account, API key or extra Python package is needed. The sentence is read by fixed rules, not by AI.

| Index | Shows | Formula | Resolution |
|---|---|---|---|
| NDVI | Greenness | (B08-B04)/(B08+B04) | 10 m |
| NBR | Burned or bare ground | (B8A-B12)/(B8A+B12) | 20 m |
| NDWI | Water surface | (B03-B08)/(B03+B08) | 10 m |

## Limits
- Images from 1 January 2022 onwards. Most images from 25 January to 12 March 2022 are skipped because the source records are inconsistent.
- Up to 250 km² and one year.
- The cloud mask (SCL) is not perfect; thin cloud and shadow can remain.
- NDVI does not separate trees, crops and grass. NDVI and NBR are not reliable over water.
- Tested on macOS with QGIS 4.4.1 and 3.44.16. Not tested on Windows or Linux.
- Five maps were recomputed in Google Earth Engine with separate code and compared pixel by pixel; the largest difference was 0.022. Nothing has been validated in the field.

## Development
`testler/` holds the tests; `paketle.sh` builds the installable ZIP.

Data: Copernicus Sentinel-2 L2A via [Element 84 Earth Search](https://earth-search.aws.element84.com/v1). Basemap: © OpenStreetMap contributors. Licence: GPL-2.0-or-later.
