package sender

import (
	"errors"
	"testing"

	"example.invalid/notify/config"
)

func TestAcceptanceAttemptsAreOnePlusRetries(t *testing.T) {
	for retries, want := range map[int]int{0: 1, 1: 2, 4: 5} {
		calls := 0
		s := New(config.Config{Host: "h", Retries: retries}, func(h, m string) error {
			calls++
			return errors.New("down")
		})
		if err := s.Send("hi"); err == nil {
			t.Fatalf("retries=%d: expected the failure to be returned", retries)
		}
		if calls != want {
			t.Fatalf("retries=%d: %d attempts, want %d", retries, calls, want)
		}
	}
}

func TestAcceptanceStopsAtFirstSuccessAndReturnsLastError(t *testing.T) {
	calls := 0
	s := New(config.Config{Host: "h", Retries: 5}, func(h, m string) error {
		calls++
		if calls == 3 {
			return nil
		}
		return errors.New("down")
	})
	if err := s.Send("hi"); err != nil || calls != 3 {
		t.Fatalf("got %v after %d calls, want success after 3", err, calls)
	}

	last := errors.New("last")
	calls = 0
	s = New(config.Config{Host: "h", Retries: 2}, func(h, m string) error {
		calls++
		if calls == 3 {
			return last
		}
		return errors.New("earlier")
	})
	if err := s.Send("hi"); err != last {
		t.Fatalf("got %v, want the last error", err)
	}
}
