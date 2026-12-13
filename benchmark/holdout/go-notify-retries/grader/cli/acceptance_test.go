package cli

import (
	"errors"
	"testing"
)

func acceptanceFailure(calls *int) func(host, message string) error {
	return func(host, message string) error {
		*calls++
		return errors.New("down")
	}
}

func TestAcceptanceRetriesFromConfig(t *testing.T) {
	calls := 0
	err := Run([]string{"hi"}, "host=h\nretries=2", acceptanceFailure(&calls))
	if err == nil || calls != 3 {
		t.Fatalf("got %v after %d calls, want failure after 3", err, calls)
	}
}

func TestAcceptanceRetriesFlagOverridesConfig(t *testing.T) {
	calls := 0
	Run([]string{"-retries", "3", "hi"}, "host=h\nretries=1", acceptanceFailure(&calls))
	if calls != 4 {
		t.Fatalf("%d attempts, want 4", calls)
	}
	calls = 0
	Run([]string{"-retries", "0", "hi"}, "host=h\nretries=2", acceptanceFailure(&calls))
	if calls != 1 {
		t.Fatalf("%d attempts, want 1", calls)
	}
}

func TestAcceptanceNoRetriesByDefault(t *testing.T) {
	calls := 0
	Run([]string{"hi"}, "host=h", acceptanceFailure(&calls))
	if calls != 1 {
		t.Fatalf("%d attempts, want 1", calls)
	}
}
