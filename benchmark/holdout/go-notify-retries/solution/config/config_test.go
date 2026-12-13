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

func TestParseRetries(t *testing.T) {
	cfg, err := Parse("retries=3")
	if err != nil || cfg.Retries != 3 {
		t.Fatalf("unexpected config %+v %v", cfg, err)
	}
	if cfg, _ := Parse(""); cfg.Retries != 0 {
		t.Fatalf("unexpected default %d", cfg.Retries)
	}
	for _, bad := range []string{"retries=-1", "retries=many"} {
		if _, err := Parse(bad); err == nil {
			t.Fatalf("expected an error for %q", bad)
		}
	}
}
