ARG JAVA_IMAGE
FROM ${JAVA_IMAGE}
WORKDIR /opt/datomic
COPY --chown=10001:10001 .build/datomic-pro-1.0.7745/ ./
COPY --chown=10001:10001 runtime/ /opt/staging/
USER 10001:10001
ENTRYPOINT ["/opt/staging/start.sh"]
