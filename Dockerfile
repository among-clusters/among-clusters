FROM --platform=$BUILDPLATFORM golang:1.25-alpine AS build
ARG TARGETOS
ARG TARGETARCH
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN go run ./scripts/license-notices.go --output /out/licenses --target-os "$TARGETOS" --target-arch "$TARGETARCH" && export CGO_ENABLED=0 GOOS="$TARGETOS" GOARCH="$TARGETARCH" && go build -trimpath -ldflags='-s -w' -o /out/hub ./cmd/hub && go build -trimpath -ldflags='-s -w' -o /out/agent ./cmd/agent && go build -trimpath -ldflags='-s -w' -o /out/gateway ./cmd/gateway && go build -trimpath -ldflags='-s -w' -o /out/broker ./cmd/broker && go build -trimpath -ldflags='-s -w' -o /out/migrate ./cmd/migrate
FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=build /out/hub /hub
COPY --from=build /out/agent /agent
COPY --from=build /out/gateway /gateway
COPY --from=build /out/broker /broker
COPY --from=build /out/migrate /migrate
COPY LICENSE /usr/share/licenses/among-clusters/LICENSE
COPY NOTICE /usr/share/licenses/among-clusters/NOTICE
COPY --from=build /out/licenses/ /usr/share/licenses/among-clusters/third-party/
LABEL org.opencontainers.image.licenses="Apache-2.0"
USER 65532:65532
ENTRYPOINT ["/hub"]
