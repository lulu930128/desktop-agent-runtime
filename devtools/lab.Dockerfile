FROM node:22-alpine@sha256:968df39aedcea65eeb078fb336ed7191baf48f972b4479711397108be0966920 AS js
FROM python:3.12-alpine@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc
COPY --from=js /usr/local/bin/node /usr/local/bin/node
COPY --from=js /usr/lib/libstdc++.so.6* /usr/lib/
COPY --from=js /usr/lib/libgcc_s.so.1 /usr/lib/
RUN node -v && python -V
USER 65534:65534
