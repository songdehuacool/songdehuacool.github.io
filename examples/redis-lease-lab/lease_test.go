package lease

import (
	"sync"
	"sync/atomic"
	"testing"
)

func TestUnsafeDeleteRemovesNewOwnersLock(t *testing.T) {
	var s Service
	_, ok := s.Acquire("A", 10)
	if !ok {
		t.Fatal("A failed to acquire")
	}
	s.Advance(11)
	_, ok = s.Acquire("B", 10)
	if !ok {
		t.Fatal("B failed to acquire")
	}
	s.UnsafeDelete() // A wakes up and runs plain DEL.
	if s.IsOwner("B") {
		t.Fatal("unsafe DEL unexpectedly kept B's lock")
	}
}

func TestConditionalReleasePreservesNewOwner(t *testing.T) {
	var s Service
	s.Acquire("A", 10)
	s.Advance(11)
	s.Acquire("B", 10)
	if s.Release("A") {
		t.Fatal("expired A must not release B")
	}
	if !s.IsOwner("B") {
		t.Fatal("B lost the lease")
	}
}

func TestGetThenDeleteHasAWindow(t *testing.T) {
	var s Service
	s.Acquire("A", 10)
	if !s.IsOwner("A") {
		t.Fatal("expected an owner on GET")
	}
	// A pauses between checking and deleting.
	s.Advance(11)
	s.Acquire("B", 10)
	s.UnsafeDelete() // Simulates an unsafe separated DEL.
	if s.IsOwner("B") {
		t.Fatal("old read allowed unsafe deletion")
	}
}

func TestOldOwnerCannotRenewNewLease(t *testing.T) {
	var s Service
	s.Acquire("A", 10)
	s.Advance(11)
	s.Acquire("B", 10)
	if s.Renew("A", 30) {
		t.Fatal("old owner renewed B's lease")
	}
	if !s.IsOwner("B") {
		t.Fatal("new owner lost lease")
	}
}

func TestLeaseAloneCannotStopStaleBusinessWrite(t *testing.T) {
	var s Service
	var r Resource
	s.Acquire("A", 10)
	s.Advance(11)
	s.Acquire("B", 10)
	r.UncheckedWrite("B")
	r.UncheckedWrite("A-stale")
	_, got := r.Snapshot()
	if got != "A-stale" {
		t.Fatalf("wanted stale write to demonstrate risk, got %q", got)
	}
}

func TestFencingRejectsOldEpochAfterNewWrite(t *testing.T) {
	var s Service
	var r Resource
	a, _ := s.Acquire("A", 10)
	s.Advance(11)
	b, _ := s.Acquire("B", 10)
	if b <= a {
		t.Fatalf("epochs not ordered: A=%d B=%d", a, b)
	}
	if !r.FencedWrite(b, "B") {
		t.Fatal("B write failed")
	}
	if r.FencedWrite(a, "A-stale") {
		t.Fatal("old epoch accepted")
	}
	_, got := r.Snapshot()
	if got != "B" {
		t.Fatalf("unexpected resource: %s", got)
	}
}

func TestFencingCannotRejectUnseenNewEpoch(t *testing.T) {
	var s Service
	var r Resource
	a, _ := s.Acquire("A", 10)
	s.Advance(11)
	s.Acquire("B", 10) // B hasn't written to the resource yet.
	if !r.FencedWrite(a, "A-stale") {
		t.Fatal("resource has not learned B epoch, so this succeeds")
	}
}

func TestReentrantLeaseRequiresFinalRelease(t *testing.T) {
	var s Service
	a, ok := s.Acquire("A", 10)
	if !ok {
		t.Fatal("first acquire")
	}
	a2, ok := s.Acquire("A", 10)
	if !ok || a != a2 {
		t.Fatal("second acquire was not reentrant")
	}
	if !s.Release("A") {
		t.Fatal("nested release")
	}
	if _, ok := s.Acquire("B", 10); ok {
		t.Fatal("B acquired before final release")
	}
	if !s.Release("A") {
		t.Fatal("final release")
	}
	if _, ok := s.Acquire("B", 10); !ok {
		t.Fatal("B did not acquire after release")
	}
}

func TestSharedOwnerMakesConcurrentCallsReentrant(t *testing.T) {
	var s Service
	var ready sync.WaitGroup
	var wins atomic.Int32
	for i := 0; i < 20; i++ {
		ready.Add(1)
		go func() {
			defer ready.Done()
			if _, ok := s.Acquire("unique-owner", 10); ok {
				wins.Add(1)
			}
		}()
	}
	ready.Wait()
	// This naive use of a shared owner token makes all calls reentrant.
	// That outcome is useful to catch: owner tokens MUST be unique by contender.
	if wins.Load() != 20 {
		t.Fatalf("same-owner calls should be reentrant, got %d", wins.Load())
	}
}

func TestDistinctConcurrentOwnersHaveOneWinner(t *testing.T) {
	var s Service
	var ready sync.WaitGroup
	var wins atomic.Int32
	for i := 0; i < 20; i++ {
		ready.Add(1)
		go func(i int) {
			defer ready.Done()
			owner := string(rune('a' + i))
			if _, ok := s.Acquire(owner, 10); ok {
				wins.Add(1)
			}
		}(i)
	}
	ready.Wait()
	if wins.Load() != 1 {
		t.Fatalf("expected one winner, got %d", wins.Load())
	}
}