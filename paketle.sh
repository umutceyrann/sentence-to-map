#!/bin/sh
# Kurulabilir sentence_to_map.zip dosyasını üretir.
cd "$(dirname "$0")" && rm -f sentence_to_map.zip && zip -qr sentence_to_map.zip sentence_to_map -x '*__pycache__*' '*.pyc' '*.DS_Store' && unzip -l sentence_to_map.zip
