#!/bin/sh
# SPDX-License-Identifier: MIT
# Runs the tool on every place in a folder that places.py or land_rules.py made. Usage: run-tool.sh FOLDER
set -eu
cd "$1"
for params in */*.params.json; do
  place=${params%/*}
  technology=$(basename "$params" .params.json)
  set --
  for file in "$place"/*.gpkg "$place"/*.tif; do
    name=$(basename "$file"); name=${name%.*}
    case $name in onshore_wind | solar) ;; *) set -- "$@" --input "$name=$file" ;; esac
  done
  docker run --rm --network none --user "$(id -u)" -v "$PWD:/data" -w /data \
    karta-tool-available-land python3 /app/tool.py run "$@" --params "$params" \
    --out "$place/$technology.gpkg" > "$place/$technology.used.json"
done
