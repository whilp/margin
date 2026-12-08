#!/bin/bash
export DISPLAY=:99
pid=$(pgrep -x herdr-app | head -1); tck=$(getconf CLK_TCK)
cpu() { awk '{print $14+$15}' /proc/$pid/stat; }
n=$(wc -l < /tmp/herdr-app.log)
id=$(herdr-app do tab.new "{\"mod\":\"bench\",\"props\":{\"file\":\"${3:-/tmp/big/doc.md}\",\"mode\":\"$1\",\"change\":\"$2\"}}" | python3 -c 'import json,sys;print(json.load(sys.stdin)["tab"])')
until tail -n +$((n+1)) /tmp/herdr-app.log | grep -q "BENCH START"; do sleep 0.05; done; c0=$(cpu); s0=$(date +%s.%N)
until tail -n +$((n+1)) /tmp/herdr-app.log | grep -q "RESULT"; do sleep 0.05; done; c1=$(cpu); s1=$(date +%s.%N)
r=$(tail -n +$((n+1)) /tmp/herdr-app.log | grep "RESULT" | sed 's/.*RESULT/RESULT/; s/docRenders.*//')
echo "$r cpu/frame_ms $(python3 -c "print(round(($c1-$c0)/$tck*1000/200,1))") wall/frame_ms $(python3 -c "print(round(($s1-$s0)*1000/200,1))")"
herdr-app do tab.close "{\"id\":\"$id\",\"confirmed\":true}" >/dev/null
