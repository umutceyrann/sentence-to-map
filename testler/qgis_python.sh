#!/bin/sh
# QGIS uygulamasının kendi Python'unu çalıştırır: testler/qgis_python.sh betik.py
Q="${QGIS_UYG:-/Applications/QGIS-final-4_4_1.app}/Contents"
export PYTHONHOME="$Q/Frameworks" PYTHONPATH="$Q/Resources/python3.12/site-packages:$Q/Resources/python3.12"
export PROJ_DATA="$Q/Resources/qgis/proj" GDAL_DATA="$Q/Resources/qgis/gdal"
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-offscreen}" PYTHONDONTWRITEBYTECODE=1
exec "$Q/MacOS/python3.12" "$@"
