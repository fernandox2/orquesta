package invoice

import "testing"

func TestSubtotal(t *testing.T) {
	items := []Item{{"pen", 150, 2}, {"book", 1200, 1}}
	if got := Subtotal(items); got != 1500 {
		t.Fatalf("unexpected total %d", got)
	}
}
