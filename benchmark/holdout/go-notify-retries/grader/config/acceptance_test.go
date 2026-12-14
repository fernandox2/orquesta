package config

import "testing"

func TestAcceptanceRetriesOption(t *testing.T) {
	cfg, err := Parse("host=h\nretries=3\n")
	if err != nil || cfg.Retries != 3 {
		t.Fatalf("unexpected config %+v %v", cfg, err)
	}
	cfg, err = Parse("host=h")
	if err != nil || cfg.Retries != 0 {
		t.Fatalf("expected default of zero retries, got %+v %v", cfg, err)
	}
	cfg, err = Parse("retries = 0")
	if err != nil || cfg.Retries != 0 {
		t.Fatalf("unexpected config %+v %v", cfg, err)
	}
}

func TestAcceptanceInvalidRetriesAreErrors(t *testing.T) {
	for _, text := range []string{"retries=-1", "retries=many", "retries="} {
		if _, err := Parse(text); err == nil {
			t.Fatalf("expected an error for %q", text)
		}
	}
}
