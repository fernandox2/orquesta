package stats

import "testing"

func TestMean(t *testing.T) {
	if got := Mean([]float64{1, 2, 6}); got != 3 {
		t.Fatalf("unexpected mean %v", got)
	}
	if got := Mean(nil); got != 0 {
		t.Fatalf("unexpected mean of nothing %v", got)
	}
}
