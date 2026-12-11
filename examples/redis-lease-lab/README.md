# Redis lease failure model (Go)

A **deterministic teaching model**, not a Redis implementation and not a proof about distributed consensus.

`go test -race -count=1 -v ./...`

The logical clock reproduces an expired lease, a new owner, and the old owner's delayed action without `time.Sleep`. Each test states an observable condition: unsafe deletion, owner-checked release, renew, reentry, stale business write, fence ordering, and the gap before a new epoch has reached the business store.

The model deliberately excludes actual Redis Lua execution, network failures, replication/failover and performance. To validate a production implementation, add integration tests against pinned Redis versions and fault injection.

Safety notes: `Resource.FencedWrite` accepts equal epochs and does not implement exactly-once commits. The `Service` increments epochs from local memory and is not a safe token issuer under restarts or failover. There is no attempt to implement Redlock.