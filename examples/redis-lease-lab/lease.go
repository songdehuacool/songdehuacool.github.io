// Package lease models a Redis-like lease protocol with a logical clock.
// This is NOT a Redis client or a distributed consensus algorithm.
package lease

import "sync"

// Service serializes commands as a single Redis primary would, while the
// logical clock lets tests reproduce pauses without sleeping.
type Service struct {
	mu     sync.Mutex
	now    int64
	holder string
	until  int64
	epoch  uint64
	depth  int
}

func (s *Service) Advance(milliseconds int64) {
	if milliseconds < 0 {
		panic("clock cannot move backward")
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	s.now += milliseconds
}

// Acquire returns a monotonically increasing model epoch for each new lease.
// Real Redlock does NOT generate such fencing epochs automatically.
func (s *Service) Acquire(owner string, ttlMilliseconds int64) (uint64, bool) {
	if owner == "" || ttlMilliseconds <= 0 {
		return 0, false
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.holder != "" && s.now >= s.until {
		s.holder, s.depth = "", 0
	}
	if s.holder != "" && s.holder != owner {
		return 0, false
	}
	if s.holder == owner {
		s.depth++
		return s.epoch, true
	}
	s.epoch++
	s.holder, s.depth = owner, 1
	s.until = s.now + ttlMilliseconds
	return s.epoch, true
}

func (s *Service) IsOwner(owner string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return owner != "" && owner == s.holder && s.now < s.until
}

// UnsafeDelete deliberately models DEL without checking the lease owner.
func (s *Service) UnsafeDelete() {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.holder, s.depth = "", 0
}

// Release models an atomic owner comparison and release/decrement.
func (s *Service) Release(owner string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.holder != owner || s.now >= s.until || owner == "" {
		return false
	}
	s.depth--
	if s.depth == 0 {
		s.holder = ""
	}
	return true
}

// Renew models a compare-owner-and-extend operation.
func (s *Service) Renew(owner string, ttlMilliseconds int64) bool {
	if ttlMilliseconds <= 0 {
		return false
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.holder != owner || s.now >= s.until || owner == "" {
		return false
	}
	s.until = s.now + ttlMilliseconds
	return true
}

// Resource is an independent destination: lease expiry does not interrupt
// a client that has already started a business-side operation.
type Resource struct {
	mu    sync.Mutex
	last  uint64
	value string
}

func (r *Resource) UncheckedWrite(value string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.value = value
}

// FencedWrite refuses epochs older than the maximum epoch it has SEEN.
// Equal epochs are allowed: this variant is NOT exactly-once execution.
func (r *Resource) FencedWrite(epoch uint64, value string) bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	if epoch == 0 || epoch < r.last {
		return false
	}
	r.last, r.value = epoch, value
	return true
}

func (r *Resource) Snapshot() (uint64, string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.last, r.value
}