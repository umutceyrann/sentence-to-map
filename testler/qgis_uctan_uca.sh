#!/bin/sh
# Gerçek QGIS'i ayrı, boş bir profille açıp uçtan uca denemeyi çalıştırır. Kullanım: qgis_uctan_uca.sh CIKTI_KLASORU '[["ad","komut",[[b,e],...]]]'
D="$(cd "$(dirname "$0")/.." && pwd)"; P="$1/profil/profiles/default/qgis.org"; mkdir -p "$P"; for s in 3 4; do cp "$D/testler/profil.ini" "$P/QGIS$s.ini"; done
# Pencere görünmezdir; izlemek için QT_QPA_PLATFORM=cocoa ile çalıştırın.
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-offscreen:configfile=$D/testler/ekran.json}"
export INDEKS_KOK="$D" INDEKS_CIKTI="$1" INDEKS_DENEMELER="$2" PYTHONDONTWRITEBYTECODE=1
set -- "$1" "${QGIS_UYG:-/Applications/QGIS-final-4_4_1.app}"/Contents/MacOS/QGIS*
exec /usr/bin/sandbox-exec -f "$D/testler/anahtarsiz.sb" "$2" --nologo --noversioncheck --profiles-path "$1/profil" --code "$D/testler/qgis_uctan_uca.py"
