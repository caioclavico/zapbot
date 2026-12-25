#!/bin/sh
set -eu
umask 077
cd /opt/datomic
[ "$#" = 1 ] || exit 2
case "$1" in replay|verify) ;; *) exit 2;; esac
exec java -server -Xms128m -Xmx1536m -XX:+UseG1GC --enable-native-access=ALL-UNNAMED \
  -Dlogback.configurationFile=/proof-code/logback.xml \
  -cp "$(bin/classpath)" clojure.main /proof-code/main.clj "$1"
