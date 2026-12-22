# Exposure, Stage 2

Run these commands from the directory containing this Dockerfile.

```sh
docker build -t exposure-s2 .
docker run -d --name exposure-s2 -e PORT=8080 -p 127.0.0.1:8080:8080 exposure-s2
curl --fail --retry 10 --retry-connrefused --retry-delay 1 http://127.0.0.1:8080/health
```

Wait for HTTP 200 from the health check before sending requests. The image uses
Python 3.12 and its standard library. It runs as UID 10001 and needs no outbound
network. To use a different internal port, change both PORT and the last port in
the mapping.

Initialize a fleet with `POST /_test/reset`. The test endpoints are unauthenticated
and exports contain credentials, so keep the service on a trusted network.
Send a bearer token for regular calls and an Idempotency-Key for every regular
POST. Reuse that key only to repeat the same call.

Open [the dashboard](http://127.0.0.1:8080/dashboard) and enter the operations
token from the reset. Refresh reloads the fleet totals and the first 50 open
exposures in the selected ecosystem. The filter applies only to the list.
The page uses local assets and keeps the token only in page memory.

## Recovery and state transfer

The service serializes requests against one fleet. It commits each accepted
operation and keyed refusal to SQLite in WAL mode with full synchronization
before replying. A restart replays the recorded results, including the original
plans. The database in `/data` survives `docker kill exposure-s2` followed by
`docker start exposure-s2` on the same container. Removing the container
discards that database.

To move state, send the entire JSON returned by `GET /_test/export` to
`POST /_test/import`. The document contains a compressed journal and a checksum
for corruption detection. Import builds a replacement fleet before swapping
the journal in one transaction. Only import trusted exports.
Stage 1 exports are supported. Imported packages default to the plain ecosystem,
and retries of earlier calls still return the original Stage 1 replies.
