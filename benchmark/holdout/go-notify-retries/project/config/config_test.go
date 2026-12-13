package config

import "testing"

func TestParseDefaultsAndValues(t *testing.T) {
	cfg, err := Parse("# mail\nhost = mail.example.invalid\n\ntimeout=5\n")
	if err != nil {
		t.Fatal(err)
	}
	if cfg.Host != "mail.example.invalid" || cfg.Timeout != 5 {
		t.Fatalf("unexpected config %+v", cfg)
	}
	cfg, err = Parse("")
	if err != nil || cfg.Timeout != 30 {
		t.Fatalf("unexpected defaults %+v %v", cfg, err)
	}
}

func TestParseRejectsUnknownKey(t *testing.T) {
	if _, err := Parse("colour=red"); err == nil {
		t.Fatal("expected an error")
	}
}
