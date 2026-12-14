package text

import "testing"

func TestCountWords(t *testing.T) {
	if got := CountWords("  one two\tthree\n"); got != 3 {
		t.Fatalf("unexpected count %d", got)
	}
	if got := CountWords(""); got != 0 {
		t.Fatalf("unexpected count %d", got)
	}
}
