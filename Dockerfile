FROM --platform=$BUILDPLATFORM golang:1.25-alpine@sha256:1ae0735f00daffa3aaf1363a5184c0d2dc55c78e3db4ec70241cdac97bf84b59 AS build
ARG TARGETOS
ARG TARGETARCH
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN export CGO_ENABLED=0 GOOS="$TARGETOS" GOARCH="$TARGETARCH" && go build -trimpath -ldflags='-s -w' -o /out/hub ./cmd/hub && go build -trimpath -ldflags='-s -w' -o /out/agent ./cmd/agent && go build -trimpath -ldflags='-s -w' -o /out/gateway ./cmd/gateway && go build -trimpath -ldflags='-s -w' -o /out/broker ./cmd/broker && go build -trimpath -ldflags='-s -w' -o /out/migrate ./cmd/migrate
FROM gcr.io/distroless/static-debian12:nonroot@sha256:afa5c872c891853ca7fcf1f12c3edb23f7eeef36189728842dd51042ff57f7ab
COPY --from=build /out/hub /hub
COPY --from=build /out/agent /agent
COPY --from=build /out/gateway /gateway
COPY --from=build /out/broker /broker
COPY --from=build /out/migrate /migrate
ARG REVISION=unknown
LABEL org.opencontainers.image.source="https://github.com/pillars-infra/among-clusters" org.opencontainers.image.licenses="Apache-2.0" org.opencontainers.image.revision="${REVISION}"
USER 65532:65532
ENTRYPOINT ["/hub"]
