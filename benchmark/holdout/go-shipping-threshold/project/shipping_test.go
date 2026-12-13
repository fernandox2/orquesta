package shipping

import "testing"

func TestSmallOrderPaysFlatRate(t *testing.T) {
	if got := Cost(1000); got != FlatRate {
		t.Fatalf("expected flat rate, got %d", got)
	}
}

func TestLargeOrderShipsFree(t *testing.T) {
	if got := Cost(100000); got != 0 {
		t.Fatalf("expected free shipping, got %d", got)
	}
}
