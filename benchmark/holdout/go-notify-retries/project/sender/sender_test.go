package sender

import (
	"errors"
	"testing"

	"example.invalid/notify/config"
)

func TestSendUsesConfiguredHost(t *testing.T) {
	var host string
	s := New(config.Config{Host: "h"}, func(h, m string) error {
		host = h
		return nil
	})
	if err := s.Send("hi"); err != nil || host != "h" {
		t.Fatalf("unexpected result %v %q", err, host)
	}
}

func TestSendRequiresHost(t *testing.T) {
	s := New(config.Config{}, func(h, m string) error { return errors.New("unreachable") })
	if err := s.Send("hi"); err == nil {
		t.Fatal("expected an error")
	}
}
