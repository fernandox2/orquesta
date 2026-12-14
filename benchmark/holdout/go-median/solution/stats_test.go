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

func TestMedianOddAndEven(t *testing.T) {
	if got := Median([]float64{5, 1, 3}); got != 3 {
		t.Fatalf("unexpected odd median %v", got)
	}
	if got := Median([]float64{4, 1, 3, 2}); got != 2.5 {
		t.Fatalf("unexpected even median %v", got)
	}
	if got := Median(nil); got != 0 {
		t.Fatalf("unexpected empty median %v", got)
	}
}

func TestMedianKeepsInputOrder(t *testing.T) {
	input := []float64{9, 1, 5}
	Median(input)
	if input[0] != 9 || input[1] != 1 || input[2] != 5 {
		t.Fatalf("input was reordered: %v", input)
	}
}
