package unique

import "testing"

func TestNoDuplicates(t *testing.T) {
	got := Unique([]string{"blue", "red", "blue"})
	if len(got) != 2 {
		t.Fatalf("expected two values, got %v", got)
	}
}
