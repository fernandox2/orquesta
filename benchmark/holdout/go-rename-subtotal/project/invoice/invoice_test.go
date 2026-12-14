package invoice

import "testing"

func TestTotal(t *testing.T) {
	items := []Item{{"pen", 150, 2}, {"book", 1200, 1}}
	if got := Total(items); got != 1500 {
		t.Fatalf("unexpected total %d", got)
	}
}
