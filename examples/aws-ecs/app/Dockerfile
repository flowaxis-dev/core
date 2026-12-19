FROM --platform=$BUILDPLATFORM golang:1.27.5-bookworm@sha256:d1bc0f00c05a24cd683dedbfc646002be4721ad993f09ea3f3188e55c2bfe319 AS build
ARG TARGETARCH
WORKDIR /src
COPY go.mod main.go ./
RUN CGO_ENABLED=0 GOOS=linux GOARCH=$TARGETARCH go build -trimpath -o /api .

FROM scratch
COPY --from=build /api /api
USER 65532
ENTRYPOINT ["/api"]
