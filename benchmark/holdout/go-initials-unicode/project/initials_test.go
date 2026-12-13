package names

import "testing"

func TestInitials(t *testing.T) {
	if got := Initials("ada lovelace"); got != "AL" {
		t.Fatalf("unexpected initials %q", got)
	}
}
