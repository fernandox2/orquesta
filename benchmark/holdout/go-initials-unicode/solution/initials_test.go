package names

import "testing"

func TestInitials(t *testing.T) {
	if got := Initials("ada lovelace"); got != "AL" {
		t.Fatalf("unexpected initials %q", got)
	}
}

func TestInitialsAccentedAndSpaced(t *testing.T) {
	if got := Initials("élodie  de la fontaine"); got != "ÉDLF" {
		t.Fatalf("unexpected initials %q", got)
	}
	if got := Initials("\t ada\tlovelace \n"); got != "AL" {
		t.Fatalf("unexpected initials %q", got)
	}
}

func TestInitialsBlank(t *testing.T) {
	for _, input := range []string{"", "   "} {
		if got := Initials(input); got != "" {
			t.Fatalf("Initials(%q) = %q", input, got)
		}
	}
}
