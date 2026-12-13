package shipping

import "testing"

func TestAcceptanceFreeShippingStartsAtSeventyFive(t *testing.T) {
	cases := []struct {
		subtotal int
		want     int
	}{
		{5000, FlatRate},
		{7499, FlatRate},
		{7500, 0},
		{10000, 0},
	}
	for _, c := range cases {
		if got := Cost(c.subtotal); got != c.want {
			t.Fatalf("Cost(%d) = %d, want %d", c.subtotal, got, c.want)
		}
	}
}
