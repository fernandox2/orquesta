package cli

import (
	"errors"
	"testing"
)

func TestRunSendsMessage(t *testing.T) {
	var host, message string
	err := Run([]string{"-host", "other", "hello"}, "host=configured", func(h, m string) error {
		host, message = h, m
		return nil
	})
	if err != nil || host != "other" || message != "hello" {
		t.Fatalf("unexpected result %v %q %q", err, host, message)
	}
}

func TestRunNeedsOneMessage(t *testing.T) {
	if err := Run(nil, "host=h", nil); err == nil {
		t.Fatal("expected a usage error")
	}
}

func TestRunRetriesFlagOverridesConfig(t *testing.T) {
	calls := 0
	failing := func(h, m string) error {
		calls++
		return errors.New("down")
	}
	if err := Run([]string{"-retries", "3", "hi"}, "host=h\nretries=1", failing); err == nil || calls != 4 {
		t.Fatalf("unexpected result %v after %d calls", err, calls)
	}
}
